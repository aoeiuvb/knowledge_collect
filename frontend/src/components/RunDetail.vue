<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NButton, NDrawer, NDrawerContent, NIcon, NSkeleton, NSpace, NStep, NSteps, NTag } from 'naive-ui'
import { FileText, PlayerStop } from '@vicons/tabler'
import { api } from '@/api'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunsStore } from '@/stores/runs'
import type { Run, RunEvent } from '@/types'
import { toastError, ui } from '@/ui'
import { STAGE_LABELS, duration, fmtNumber, fmtTime } from '@/utils'

const show = defineModel<boolean>('show', { default: false })
const props = defineProps<{ runId: number | null }>()
const router = useRouter()
const runs = useRunsStore()
const run = ref<Run | null>(null)
const events = ref<RunEvent[]>([])
const logBox = ref<HTMLElement>()
const showDebug = ref(false)
let unsubscribe: (() => void) | null = null

const STAGES: Record<string, string[]> = {
  task: ['research', 'assets', 'synthesize', 'classify', 'save'],
  prompt: ['research', 'assets', 'synthesize', 'classify', 'save'],
  source: ['fetch', 'extract', 'assets', 'classify', 'summarize', 'save'],
}

const live = computed(() => (props.runId ? runs.live[props.runId] : undefined))
const status = computed(() => live.value?.status || run.value?.status)
const stage = computed(() => live.value?.stage || run.value?.stage || 'queued')
const stages = computed(() => STAGES[run.value?.target_type || 'task'] || STAGES.task)
const stepCurrent = computed(() => {
  if (status.value === 'success' || status.value === 'unchanged') return stages.value.length + 1
  const i = stages.value.indexOf(stage.value)
  return i === -1 ? (stage.value === 'done' ? stages.value.length + 1 : 1) : i + 1
})
const stepStatus = computed(() => (status.value === 'failed' ? 'error' : status.value === 'running' ? 'process' : 'finish'))
const visibleEvents = computed(() => (showDebug.value ? events.value : events.value.filter((e) => e.level !== 'debug')))
const pendingVerify = computed(() => runs.verificationForRun(props.runId))

function eventKey(e: RunEvent): string {
  return e.seq !== undefined ? `seq:${e.seq}` : `${e.ts}|${e.stage}|${e.level}|${e.message}`
}

function mergeEvents(base: RunEvent[], incoming: RunEvent[]): RunEvent[] {
  const seen = new Set<string>()
  const merged: RunEvent[] = []
  for (const e of [...base, ...incoming]) {
    const key = eventKey(e)
    if (seen.has(key)) continue
    seen.add(key)
    merged.push(e)
  }
  if (merged.length > 1 && merged.every((e) => typeof e.seq === 'number')) {
    merged.sort((a, b) => (a.seq as number) - (b.seq as number))
  }
  return merged
}

async function load() {
  const reqId = props.runId
  if (!reqId) return
  try {
    const fetched = await api.runs.get(reqId)
    if (props.runId !== reqId) return
    run.value = fetched
    events.value = mergeEvents(fetched.events || [], events.value)
    scrollBottom()
  } catch (e) {
    toastError(e)
  }
}

function scrollBottom() {
  nextTick(() => {
    if (logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight
  })
}

async function cancel() {
  if (!props.runId) return
  await api.runs.cancel(props.runId)
  ui.message?.info('已请求取消')
}

async function openDocument() {
  const docId = run.value?.document_id
  if (!docId) return
  await router.push({ path: '/library', query: { doc: String(docId) } })
  show.value = false
}

watch(
  () => [show.value, props.runId],
  () => {
    unsubscribe?.()
    unsubscribe = null
    if (show.value && props.runId) {
      run.value = null
      events.value = []
      load()
      unsubscribe = runs.onLog(props.runId, (e) => {
        events.value = mergeEvents(events.value, [e])
        scrollBottom()
      })
    }
  },
  { immediate: true },
)
watch(() => runs.tick, () => { if (show.value) load() })
onBeforeUnmount(() => unsubscribe?.())
</script>

<template>
  <n-drawer v-model:show="show" :width="640" placement="right">
    <n-drawer-content closable :native-scrollbar="false">
      <template #header>
        <div class="d-head">
          <span class="kc-ellipsis">{{ run?.target_label || `任务 #${runId}` }}</span>
          <status-badge v-if="status" :status="status" :stage-label="live?.stage_label" :progress="live?.progress" />
        </div>
      </template>
      <n-skeleton v-if="!run" text :repeat="8" />
      <div v-else class="detail">
        <div class="facts">
          <div><span class="kc-muted">类型</span>智能采集</div>
          <div><span class="kc-muted">触发</span>{{ run.trigger === 'schedule' ? '定时调度' : '手动' }}{{ run.force ? ' · 强制' : '' }}</div>
          <div><span class="kc-muted">开始</span>{{ fmtTime(run.started_at, 'MM-DD HH:mm:ss') }}</div>
          <div><span class="kc-muted">耗时</span>{{ duration(run.started_at, run.ended_at) }}</div>
          <div><span class="kc-muted">Tokens</span>{{ fmtNumber(live?.tokens ?? run.tokens) }}</div>
        </div>

        <n-steps :current="stepCurrent" :status="stepStatus" size="small" class="steps">
          <n-step v-for="s in stages" :key="s" :title="STAGE_LABELS[s]" />
        </n-steps>

        <div v-if="pendingVerify" class="verify-box">
          <div class="verify-box-title">等待人工完成人机验证</div>
          <div class="verify-box-url kc-mono">{{ pendingVerify.url }}</div>
          <div class="verify-box-hint">{{ pendingVerify.hint || '已弹出可见浏览器窗口，请在窗口中完成验证后点击「继续抓取」。' }}</div>
          <n-space style="margin-top: 10px">
            <n-button size="small" type="primary" :loading="runs.busyVerify[pendingVerify.id]" @click="runs.confirmVerification(pendingVerify.id)">已完成验证，继续抓取</n-button>
            <n-button size="small" quaternary :disabled="runs.busyVerify[pendingVerify.id]" @click="runs.cancelVerification(pendingVerify.id)">放弃</n-button>
          </n-space>
        </div>

        <div v-if="run.error" class="error-box">{{ run.error }}</div>

        <div class="log-head">
          <span class="kc-section-title" style="margin: 0">执行日志 ({{ visibleEvents.length }})</span>
          <n-button size="tiny" quaternary @click="showDebug = !showDebug">{{ showDebug ? '隐藏' : '显示' }}调试信息</n-button>
        </div>
        <div ref="logBox" class="logs">
          <div v-for="(e, i) in visibleEvents" :key="e.seq ?? `${e.ts}-${i}`" class="log" :class="e.level">
            <span class="ts">{{ e.ts.slice(11, 19) }}</span>
            <n-tag size="tiny" :bordered="false" class="stage">{{ STAGE_LABELS[e.stage] || e.stage }}</n-tag>
            <span class="msg">{{ e.message }}</span>
          </div>
          <div v-if="status === 'running' || status === 'queued'" class="log waiting"><span class="pulse-dot" /> 等待中…</div>
        </div>
      </div>
      <template #footer>
        <n-space>
          <n-button v-if="status === 'running' || status === 'queued'" type="error" secondary @click="cancel">
            <template #icon><n-icon :component="PlayerStop" /></template>取消任务
          </n-button>
          <n-button v-if="run?.document_id" type="primary" @click="openDocument">
            <template #icon><n-icon :component="FileText" /></template>查看文档
          </n-button>
        </n-space>
      </template>
    </n-drawer-content>
  </n-drawer>
</template>

<style scoped>
.d-head { display: flex; align-items: center; gap: 12px; min-width: 0; }
.detail { display: flex; flex-direction: column; gap: 18px; }
.facts { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px 16px; font-size: 13px; }
.facts > div { display: flex; flex-direction: column; gap: 2px; }
.facts .kc-muted { font-size: 11.5px; }
.steps { padding: 4px 0; }
.verify-box { padding: 12px 14px; border-radius: 10px; background: rgba(245, 158, 11, 0.1); border: 1px solid rgba(245, 158, 11, 0.3); font-size: 13px; }
.verify-box-title { font-weight: 600; color: #b45309; margin-bottom: 4px; }
.verify-box-url { font-size: 12px; color: var(--kc-text-2); word-break: break-all; margin-bottom: 4px; }
.verify-box-hint { font-size: 12.5px; color: var(--kc-text-2); }
.error-box { padding: 10px 14px; border-radius: 10px; background: rgba(220, 38, 38, 0.08); color: #dc2626; font-size: 13px; white-space: pre-wrap; word-break: break-all; }
.log-head { display: flex; justify-content: space-between; align-items: center; }
.logs { max-height: 52vh; overflow: auto; padding: 10px 12px; border-radius: 12px; background: var(--kc-surface-2); border: 1px solid var(--kc-border); font-family: var(--kc-mono); font-size: 12px; }
.log { display: flex; gap: 8px; align-items: baseline; padding: 3px 0; line-height: 1.6; }
.log .ts { color: var(--kc-text-3); flex: none; }
.log .stage { flex: none; font-family: inherit; }
.log .msg { white-space: pre-wrap; word-break: break-word; }
.log.error .msg { color: #dc2626; }
.log.warn .msg { color: #d97706; }
.log.debug .msg { color: var(--kc-text-3); }
.log.waiting { color: var(--kc-primary); align-items: center; }
</style>
