import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { h } from 'vue'
import { NButton, NSpace } from 'naive-ui'
import { api } from '@/api'
import router from '@/router'
import { toastError, ui } from '@/ui'
import type { PendingVerification, Run, RunEvent, RunStatus } from '@/types'
import { STAGE_LABELS } from '@/utils'

export interface LiveRun {
  run_id: number
  target_type: 'task' | 'source' | 'prompt'
  target_id: number
  status: RunStatus
  stage: string
  stage_label: string
  progress: number
  tokens: number
  label?: string | null
}

const TERMINAL: RunStatus[] = ['success', 'unchanged', 'failed', 'cancelled']

/** 实时任务状态：订阅后端 SSE 事件流，维护进行中任务，任务结束时广播刷新信号。 */
export const useRunsStore = defineStore('runs', () => {
  const live = ref<Record<number, LiveRun>>({})
  const verifications = ref<PendingVerification[]>([])
  const busyVerify = ref<Record<string, boolean>>({})
  const tick = ref(0) // 任一任务结束时自增，页面监听以刷新数据
  const connected = ref(false)
  const logListeners = new Map<number, Set<(e: RunEvent) => void>>()
  const verifyNotices = new Map<string, { destroy: () => void }>()
  let es: EventSource | null = null
  let retry = 0

  const activeList = computed(() => Object.values(live.value).sort((a, b) => a.run_id - b.run_id))
  const activeCount = computed(() => activeList.value.length)

  function byTarget(type: string, id: number): LiveRun | undefined {
    return activeList.value.find((r) => r.target_type === type && r.target_id === id)
  }

  function upsertFromRun(run: Run) {
    live.value[run.id] = {
      run_id: run.id,
      target_type: run.target_type,
      target_id: run.target_id,
      status: run.status,
      stage: run.stage || 'queued',
      stage_label: STAGE_LABELS[run.stage || 'queued'] || run.stage || '',
      progress: run.progress,
      tokens: run.tokens,
      label: run.target_label,
    }
  }

  async function loadActive() {
    try {
      const { items } = await api.runs.list({ status: 'queued,running', limit: 100 })
      const next: Record<number, LiveRun> = {}
      live.value = next
      items.forEach(upsertFromRun)
    } catch {
      /* 后端未就绪时忽略 */
    }
  }

  async function loadVerifications() {
    try {
      const list = await api.verifications.list()
      verifications.value = list
      const activeIds = new Set(list.map((v) => v.id))
      for (const [id, notice] of Array.from(verifyNotices.entries())) {
        if (!activeIds.has(id)) {
          notice.destroy()
          verifyNotices.delete(id)
        }
      }
    } catch {
      /* 后端未就绪时忽略 */
    }
  }

  function verificationForRun(runId: number | null | undefined): PendingVerification | undefined {
    if (!runId) return undefined
    return verifications.value.find((v) => v.run_id === runId)
  }

  async function confirmVerification(id: string) {
    busyVerify.value[id] = true
    try {
      const res = await api.verifications.confirm(id)
      if (!res.ok) {
        verifications.value = verifications.value.filter((v) => v.id !== id)
        ui.message?.warning('该验证请求已结束或已超时')
      }
    } catch (e) {
      toastError(e)
    } finally {
      delete busyVerify.value[id]
    }
  }

  async function cancelVerification(id: string) {
    busyVerify.value[id] = true
    try {
      const res = await api.verifications.cancel(id)
      if (!res.ok) {
        handleVerifyResolved({ id })
      }
    } catch (e) {
      toastError(e)
    } finally {
      delete busyVerify.value[id]
    }
  }

  function handleVerifyRequired(item: PendingVerification) {
    const idx = verifications.value.findIndex((v) => v.id === item.id)
    if (idx === -1) verifications.value.push(item)
    else verifications.value[idx] = item

    verifyNotices.get(item.id)?.destroy()
    const notice = ui.notification?.warning({
      title: '需要人工完成验证',
      content: item.domain || item.url,
      description: item.hint || '已弹出可见浏览器窗口，请完成验证后点击「继续抓取」。',
      duration: 0,
      action: () =>
        h(NSpace, { size: 8 }, {
          default: () => [
            h(
              NButton,
              { size: 'small', type: 'primary', onClick: () => confirmVerification(item.id) },
              { default: () => '继续抓取' },
            ),
            h(
              NButton,
              { size: 'small', quaternary: true, onClick: () => cancelVerification(item.id) },
              { default: () => '放弃' },
            ),
          ],
        }),
    })
    if (notice) verifyNotices.set(item.id, notice)
  }

  function handleVerifyResolved(ev: { id: string }) {
    verifications.value = verifications.value.filter((v) => v.id !== ev.id)
    delete busyVerify.value[ev.id]
    verifyNotices.get(ev.id)?.destroy()
    verifyNotices.delete(ev.id)
  }

  function notifyFinished(ev: any, label?: string | null) {
    const name = label || `任务 #${ev.run_id}`
    if (ev.status === 'success') {
      const n = ui.notification?.success({
        title: '采集完成',
        content: name,
        description: ev.message || undefined,
        duration: 6000,
        action: ev.document_id
          ? () =>
              h(NButton, { text: true, type: 'primary', onClick: () => { router.push({ path: '/library', query: { doc: String(ev.document_id) } }); n?.destroy() } }, { default: () => '查看文档' })
          : undefined,
      })
    } else if (ev.status === 'unchanged') {
      ui.message?.info(`${name}：内容无变化`)
    } else if (ev.status === 'failed') {
      ui.notification?.error({ title: '采集失败', content: name, description: ev.error || '', duration: 8000 })
    }
  }

  function handleUpdate(ev: any) {
    const existing = live.value[ev.run_id]
    if (TERMINAL.includes(ev.status)) {
      const label = existing?.label
      delete live.value[ev.run_id]
      tick.value++
      notifyFinished(ev, label)
      return
    }
    live.value[ev.run_id] = {
      run_id: ev.run_id,
      target_type: ev.target_type,
      target_id: ev.target_id,
      status: ev.status,
      stage: ev.stage || existing?.stage || 'queued',
      stage_label: ev.stage_label || STAGE_LABELS[ev.stage] || existing?.stage_label || '排队中',
      progress: ev.progress ?? existing?.progress ?? 0,
      tokens: ev.tokens ?? existing?.tokens ?? 0,
      label: existing?.label,
    }
    if (!existing) {
      tick.value++
      api.runs.get(ev.run_id).then((r) => {
        if (live.value[ev.run_id]) live.value[ev.run_id].label = r.target_label
      }).catch(() => {})
    }
  }

  function connect() {
    if (es) return
    es = new EventSource('/api/events')
    es.addEventListener('hello', () => {
      connected.value = true
      retry = 0
      loadActive()
      loadVerifications()
    })
    es.addEventListener('run_update', (e) => handleUpdate(JSON.parse((e as MessageEvent).data)))
    es.addEventListener('run_log', (e) => {
      const data = JSON.parse((e as MessageEvent).data)
      logListeners.get(data.run_id)?.forEach((fn) => fn(data.event))
    })
    es.addEventListener('verify_required', (e) => handleVerifyRequired(JSON.parse((e as MessageEvent).data)))
    es.addEventListener('verify_resolved', (e) => handleVerifyResolved(JSON.parse((e as MessageEvent).data)))
    es.onerror = () => {
      connected.value = false
      es?.close()
      es = null
      retry = Math.min(retry + 1, 6)
      setTimeout(connect, 1000 * retry)
    }
  }

  function onLog(runId: number, fn: (e: RunEvent) => void) {
    if (!logListeners.has(runId)) logListeners.set(runId, new Set())
    logListeners.get(runId)!.add(fn)
    return () => logListeners.get(runId)?.delete(fn)
  }

  return {
    live,
    verifications,
    busyVerify,
    activeList,
    activeCount,
    tick,
    connected,
    byTarget,
    verificationForRun,
    confirmVerification,
    cancelVerification,
    connect,
    loadActive,
    loadVerifications,
    onLog,
  }
})
