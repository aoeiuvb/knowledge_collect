<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NButton, NCheckbox, NCollapseTransition, NEmpty, NForm, NFormItem, NIcon, NInput, NInputNumber, NPopconfirm,
  NRadioButton, NRadioGroup, NSkeleton, NSpace, NSwitch, NTag,
} from 'naive-ui'
import { Bolt, Check, DeviceFloppy, FileText, Link as LinkIcon, Plus, Search, Stars, Trash, Wand, X } from '@vicons/tabler'
import { api, streamSSE } from '@/api'
import CategorySelect from '@/components/CategorySelect.vue'
import MarkdownView from '@/components/MarkdownView.vue'
import SchedulePicker from '@/components/SchedulePicker.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunsStore } from '@/stores/runs'
import type { CollectTask, FetchMode, ProxyMode, Schedule } from '@/types'
import { confirm, toastError, ui } from '@/ui'
import { detectInput, fmtTime, fromNow } from '@/utils'

const route = useRoute()
const router = useRouter()
const runs = useRunsStore()
const tasks = ref<CollectTask[]>([])
const loading = ref(true)
const keyword = ref('')
const checkedIds = ref<number[]>([])
const currentId = ref<number | null>(null)
const saving = ref(false)
const batchBusy = ref(false)

interface Form {
  name: string
  prompt: string
  optimized_prompt: string | null
  use_optimized: boolean
  max_sources: number
  max_steps: number
  fetch_mode: FetchMode
  proxy_mode: ProxyMode
  category_path: string | null
  schedule: Schedule | null
  enabled: boolean
}

const agentDefaults = ref({ max_sources: 20, max_steps: 30 })

const blank = (): Form => ({
  name: '',
  prompt: '',
  optimized_prompt: null,
  use_optimized: false,
  max_sources: agentDefaults.value.max_sources,
  max_steps: agentDefaults.value.max_steps,
  fetch_mode: 'auto',
  proxy_mode: 'auto',
  category_path: null,
  schedule: null,
  enabled: true,
})

const form = ref<Form>(blank())
const filtered = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return q ? tasks.value.filter((t) => `${t.name} ${t.prompt} ${t.category_path || ''}`.toLowerCase().includes(q)) : tasks.value
})
const current = computed(() => tasks.value.find((t) => t.id === currentId.value) || null)
const liveRun = computed(() => (currentId.value ? (runs.byTarget('task', currentId.value) || runs.byTarget('prompt', currentId.value)) : undefined))
const detected = computed(() => detectInput(form.value.prompt))
const isMultiUrlDraft = computed(() => !currentId.value && detected.value.kind === 'link' && detected.value.urls.length > 1)

// AI 优化
const optimizing = ref(false)
const optText = ref('')
const optNotes = ref('')
const optOpen = ref(false)
let abort: AbortController | null = null

async function load() {
  try {
    tasks.value = await api.tasks.list()
    const valid = new Set(tasks.value.map((t) => t.id))
    checkedIds.value = checkedIds.value.filter((id) => valid.has(id))
  } catch (e) {
    toastError(e, '加载失败')
  } finally {
    loading.value = false
  }
}

function select(t: CollectTask | null, syncUrl = true) {
  currentId.value = t?.id ?? null
  form.value = t
    ? {
        name: t.name,
        prompt: t.prompt,
        optimized_prompt: t.optimized_prompt,
        use_optimized: t.use_optimized,
        max_sources: t.max_sources,
        max_steps: t.max_steps,
        fetch_mode: t.fetch_mode || 'auto',
        proxy_mode: t.proxy_mode || 'auto',
        category_path: t.category_path,
        schedule: t.schedule,
        enabled: t.enabled,
      }
    : blank()
  optOpen.value = false
  if (syncUrl && route.path === '/tasks') {
    router.replace({ query: t ? { id: String(t.id) } : {} })
  }
}

function openDocument(docId: number | null | undefined) {
  if (!docId) return
  router.push({ path: '/library', query: { doc: String(docId) } })
}

function toggleChecked(id: number, checked: boolean) {
  if (checked) {
    if (!checkedIds.value.includes(id)) checkedIds.value.push(id)
  } else {
    checkedIds.value = checkedIds.value.filter((x) => x !== id)
  }
}

async function save(runAfter = false) {
  if (!form.value.prompt.trim()) return ui.message?.warning('请先粘贴链接或填写采集需求')
  saving.value = true
  try {
    if (isMultiUrlDraft.value) {
      const created = await api.tasks.createBatch({
        input: form.value.prompt,
        max_sources: form.value.max_sources,
        max_steps: form.value.max_steps,
        fetch_mode: form.value.fetch_mode,
        proxy_mode: form.value.proxy_mode,
        category_path: form.value.category_path,
        schedule: form.value.schedule,
        enabled: form.value.enabled,
        run_now: runAfter,
      })
      ui.message?.success(runAfter ? `已拆分为 ${created.length} 个采集任务并开始执行` : `已拆分为 ${created.length} 个采集任务`)
      await load()
      if (created[0]) select(tasks.value.find((t) => t.id === created[0].id) || created[0])
      return
    }

    let task: CollectTask
    if (currentId.value) {
      task = await api.tasks.update(currentId.value, { ...form.value })
      if (runAfter) await api.tasks.run(task.id)
    } else {
      task = await api.tasks.create({ ...form.value, run_now: runAfter })
    }
    ui.message?.success(runAfter ? '已保存并开始执行' : '已保存')
    await load()
    select(tasks.value.find((t) => t.id === task.id) || task)
  } catch (e) {
    toastError(e, '保存失败')
  } finally {
    saving.value = false
  }
}

async function runForce() {
  if (!currentId.value) return
  try {
    await api.tasks.run(currentId.value, true)
    ui.message?.success('已触发强制重新生成')
  } catch (e) {
    toastError(e)
  }
}

async function remove() {
  if (!currentId.value) return
  try {
    await api.tasks.remove(currentId.value)
    ui.message?.success('已删除（知识文档保留）')
    await load()
    select(null)
  } catch (e) {
    toastError(e)
  }
}

async function batchAction(action: 'run' | 'enable' | 'disable' | 'delete') {
  const ids = [...checkedIds.value]
  if (!ids.length) return
  if (action === 'delete' && !(await confirm('批量删除', `确定删除选中的 ${ids.length} 个采集任务吗？已生成的知识文档会保留。`, '删除', 'error'))) {
    return
  }
  batchBusy.value = true
  try {
    for (const id of ids) {
      if (action === 'run') await api.tasks.run(id)
      else if (action === 'delete') await api.tasks.remove(id)
      else await api.tasks.update(id, { enabled: action === 'enable' })
    }
    ui.message?.success('批量操作完成')
    checkedIds.value = []
    if (action === 'delete' && currentId.value && ids.includes(currentId.value)) select(null)
    await load()
  } catch (e) {
    toastError(e)
  } finally {
    batchBusy.value = false
  }
}

async function optimize() {
  if (!form.value.prompt.trim()) return ui.message?.warning('请先填写采集内容')
  abort?.abort()
  abort = new AbortController()
  optimizing.value = true
  optOpen.value = true
  optText.value = ''
  optNotes.value = ''
  try {
    await streamSSE('/prompt-optimize', { prompt: form.value.prompt }, (event, data) => {
      if (event === 'delta') optText.value += data.text
      else if (event === 'done') {
        optText.value = data.optimized
        optNotes.value = data.notes
      } else if (event === 'error') throw new Error(data.error)
    }, abort.signal)
  } catch (e) {
    if ((e as Error).name !== 'AbortError') toastError(e, 'AI 优化失败')
  } finally {
    optimizing.value = false
  }
}

const streamingBody = computed(() => optText.value.split('<!-- 改动说明 -->')[0])

function acceptOptimized() {
  form.value.optimized_prompt = streamingBody.value.trim()
  form.value.use_optimized = true
  optOpen.value = false
  ui.message?.success('已采纳优化版，保存后生效')
}

function replaceOriginal() {
  form.value.prompt = streamingBody.value.trim()
  form.value.optimized_prompt = null
  form.value.use_optimized = false
  optOpen.value = false
}

onMounted(async () => {
  api.settings.get().then((s) => {
    agentDefaults.value = { max_sources: s.agent.max_sources, max_steps: s.agent.max_steps }
    if (!currentId.value) {
      form.value.max_sources = s.agent.max_sources
      form.value.max_steps = s.agent.max_steps
    }
  }).catch(() => {})
  await load()
  if (route.path !== '/tasks') return
  const id = Number(route.query.id || route.query.focus)
  if (id) select(tasks.value.find((t) => t.id === id) || null)
  else if (typeof route.query.draft === 'string') {
    select(null)
    form.value.prompt = route.query.draft
  } else if (tasks.value.length) select(tasks.value[0])
})
watch(() => runs.tick, load)
watch(
  () => route.query.id,
  (v) => {
    if (route.path !== '/tasks') return
    const id = Number(Array.isArray(v) ? v[0] : v)
    if (Number.isFinite(id) && id > 0 && id !== currentId.value) {
      const target = tasks.value.find((t) => t.id === id)
      if (target) select(target, false)
    }
  },
)
</script>

<template>
  <div class="kc-page tasks-page">
    <aside class="task-list kc-card">
      <div class="list-head">
        <span class="kc-section-title" style="margin: 0">采集任务 ({{ tasks.length }})</span>
        <n-button size="small" type="primary" secondary @click="select(null)">
          <template #icon><n-icon :component="Plus" /></template>新建
        </n-button>
      </div>

      <div class="list-tools">
        <n-input v-model:value="keyword" placeholder="搜索任务名称、链接或分类…" clearable size="small">
          <template #prefix><n-icon :component="Search" /></template>
        </n-input>
        <div v-if="checkedIds.length" class="batch-bar">
          <span class="kc-muted small">已选 {{ checkedIds.length }}</span>
          <n-space size="small">
            <n-button size="tiny" secondary type="primary" :loading="batchBusy" @click="batchAction('run')">运行</n-button>
            <n-button size="tiny" quaternary :loading="batchBusy" @click="batchAction('enable')">启用</n-button>
            <n-button size="tiny" quaternary :loading="batchBusy" @click="batchAction('disable')">停用</n-button>
            <n-button size="tiny" quaternary type="error" :loading="batchBusy" @click="batchAction('delete')">删除</n-button>
          </n-space>
        </div>
      </div>

      <div class="list-body">
        <n-skeleton v-if="loading" text :repeat="5" />
        <transition-group v-else name="list" tag="div" class="items">
          <div
            v-for="t in filtered"
            :key="t.id"
            class="task-item"
            :class="{ active: t.id === currentId }"
            @click="select(t)"
          >
            <div class="task-row-top">
              <n-checkbox
                :checked="checkedIds.includes(t.id)"
                @click.stop
                @update:checked="(v: boolean) => toggleChecked(t.id, v)"
              />
              <div class="task-name kc-ellipsis">{{ t.name }}</div>
            </div>
            <div class="task-meta">
              <status-badge
                :status="(runs.byTarget('task', t.id) || runs.byTarget('prompt', t.id))?.status || t.last_status"
                :stage-label="(runs.byTarget('task', t.id) || runs.byTarget('prompt', t.id))?.stage_label"
                :progress="(runs.byTarget('task', t.id) || runs.byTarget('prompt', t.id))?.progress"
                :error="t.last_error"
              />
              <n-tag v-if="t.schedule" size="tiny" round :bordered="false" type="info">{{ t.schedule_text }}</n-tag>
              <n-tag v-if="t.use_optimized" size="tiny" round :bordered="false" type="primary">已优化</n-tag>
              <n-tag v-if="!t.enabled" size="tiny" round :bordered="false">已停用</n-tag>
            </div>
          </div>
        </transition-group>
        <n-empty v-if="!loading && !filtered.length" :description="keyword ? '没有匹配的任务' : '还没有采集任务'" size="small" style="padding: 40px 0" />
      </div>
    </aside>

    <section class="editor kc-card">
      <div class="editor-head">
        <n-input
          v-model:value="form.name"
          :placeholder="isMultiUrlDraft ? '批量链接拆分时将自动以各自标题命名' : '任务名称（留空则自动取链接/提示词或生成标题）'"
          :disabled="isMultiUrlDraft"
          class="name-input"
          :bordered="false"
        />
        <n-space align="center" :wrap="false" class="editor-head-actions">
          <template v-if="current">
            <span class="kc-muted small">上次运行 {{ fromNow(current.last_run_at) }}</span>
            <n-button v-if="current.document_id" size="small" secondary type="primary" @click="openDocument(current.document_id)">
              <template #icon><n-icon :component="FileText" /></template>查看文档
            </n-button>
            <n-popconfirm @positive-click="remove">
              <template #trigger><n-button quaternary circle type="error"><template #icon><n-icon :component="Trash" /></template></n-button></template>
              删除该任务？已生成的知识文档会保留。
            </n-popconfirm>
          </template>
        </n-space>
      </div>

      <transition name="slide-up">
        <div v-if="liveRun" class="live-banner">
          <span class="pulse-dot" />
          <span>{{ liveRun.status === 'queued' ? '排队中' : liveRun.stage_label }}</span>
          <div class="kc-progress" style="flex: 1"><i :style="{ width: `${Math.max(liveRun.progress, 4)}%` }" /></div>
          <n-button size="tiny" quaternary @click="router.push({ path: '/runs', query: { run: liveRun.run_id } })">查看日志</n-button>
        </div>
      </transition>

      <div class="prompt-box">
        <div class="box-head">
          <n-space align="center" size="small">
            <span class="label">链接或采集需求</span>
            <n-tag v-if="isMultiUrlDraft" size="small" round :bordered="false" type="info">
              <template #icon><n-icon :component="LinkIcon" /></template>
              将按行拆分为 {{ detected.urls.length }} 个独立采集任务
            </n-tag>
            <n-tag v-else-if="detected.kind === 'link'" size="small" round :bordered="false" type="info">
              <template #icon><n-icon :component="LinkIcon" /></template>
              智能体将直抓该链接并自动跟进分页
            </n-tag>
          </n-space>
          <n-button size="small" :loading="optimizing" :disabled="isMultiUrlDraft" class="ai-btn" @click="optimize">
            <template #icon><n-icon :component="Wand" /></template>
            AI 优化
          </n-button>
        </div>
        <n-input
          v-model:value="form.prompt"
          type="textarea"
          :autosize="{ minRows: 6, maxRows: 18 }"
          placeholder="可以直接粘贴单个或多个链接（每行一条），或描述采集与研究要求，例如：&#10;https://example.com/article&#10;或：抓全这个帖子所有分页并重点整理其中的实操方案&#10;或：对比 2026 年主流 AI Agent 开发框架"
        />
      </div>

      <n-collapse-transition :show="optOpen">
        <div class="opt-panel">
          <div class="opt-grid">
            <div class="opt-col">
              <div class="opt-title kc-muted">原始内容</div>
              <div class="opt-content plain">{{ form.prompt }}</div>
            </div>
            <div class="opt-col optimized">
              <div class="opt-title"><n-icon :component="Stars" /> 优化版本 <span v-if="optimizing" class="typing">生成中</span></div>
              <div class="opt-content">
                <markdown-view :content="streamingBody || '…'" />
                <span v-if="optimizing" class="caret" />
              </div>
            </div>
          </div>
          <transition name="fade">
            <div v-if="optNotes" class="opt-notes">
              <div class="opt-title kc-muted">改动说明</div>
              <markdown-view :content="optNotes" />
            </div>
          </transition>
          <div class="opt-actions">
            <n-button size="small" quaternary @click="optOpen = false; abort?.abort()"><template #icon><n-icon :component="X" /></template>放弃</n-button>
            <n-button size="small" :disabled="optimizing || !streamingBody" @click="replaceOriginal">替换原文</n-button>
            <n-button size="small" type="primary" :disabled="optimizing || !streamingBody" @click="acceptOptimized"><template #icon><n-icon :component="Check" /></template>采纳为优化版</n-button>
          </div>
        </div>
      </n-collapse-transition>

      <transition name="slide-up">
        <div v-if="form.optimized_prompt && !optOpen" class="optimized-saved">
          <div class="box-head">
            <span class="label"><n-icon :component="Stars" /> 已保存的优化版</span>
            <n-space align="center" size="small">
              <span class="kc-muted small">执行时使用优化版</span>
              <n-switch v-model:value="form.use_optimized" size="small" />
            </n-space>
          </div>
          <n-input v-model:value="form.optimized_prompt" type="textarea" :autosize="{ minRows: 3, maxRows: 12 }" :disabled="!form.use_optimized" />
        </div>
      </transition>

      <n-form label-placement="left" label-width="104" :show-feedback="false" class="params">
        <n-form-item label="来源/分页上限"><n-input-number v-model:value="form.max_sources" :min="1" :max="500" style="width: 140px" /></n-form-item>
        <n-form-item label="步数上限"><n-input-number v-model:value="form.max_steps" :min="3" :max="500" style="width: 140px" /></n-form-item>
        <n-form-item label="抓取模式">
          <n-radio-group v-model:value="form.fetch_mode" size="small">
            <n-radio-button value="auto">自动</n-radio-button>
            <n-radio-button value="http">HTTP 指纹</n-radio-button>
            <n-radio-button value="browser">Camoufox</n-radio-button>
          </n-radio-group>
        </n-form-item>
        <n-form-item label="代理模式">
          <n-radio-group v-model:value="form.proxy_mode" size="small">
            <n-radio-button value="auto">自动</n-radio-button>
            <n-radio-button value="proxy">走代理</n-radio-button>
            <n-radio-button value="direct">直连</n-radio-button>
          </n-radio-group>
        </n-form-item>
        <n-form-item label="存放分类" class="full"><category-select v-model="form.category_path" /></n-form-item>
        <n-form-item label="更新周期" class="full"><schedule-picker v-model="form.schedule" /></n-form-item>
        <n-form-item v-if="current" label="启用调度"><n-switch v-model:value="form.enabled" /></n-form-item>
        <n-form-item v-if="current?.next_run_at" label="下次执行"><span>{{ fmtTime(current.next_run_at, 'YYYY-MM-DD HH:mm') }}</span></n-form-item>
      </n-form>

      <div class="editor-foot">
        <n-button v-if="current?.document_id" quaternary @click="runForce">强制重新生成</n-button>
        <n-button :loading="saving" @click="save(false)"><template #icon><n-icon :component="DeviceFloppy" /></template>{{ isMultiUrlDraft ? `批量创建 (${detected.urls.length})` : '保存' }}</n-button>
        <n-button type="primary" :loading="saving" :disabled="!!liveRun" @click="save(true)"><template #icon><n-icon :component="Bolt" /></template>{{ isMultiUrlDraft ? `批量创建并运行 (${detected.urls.length})` : '保存并运行' }}</n-button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.tasks-page { display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: 10px; align-items: stretch; min-height: calc(100vh - 54px); }
.task-list { position: sticky; top: 10px; max-height: calc(100vh - 78px); display: flex; flex-direction: column; overflow: hidden; }
.list-head { display: flex; justify-content: space-between; align-items: center; padding: 12px 12px 8px; }
.list-tools { display: flex; flex-direction: column; gap: 6px; padding: 0 10px 8px; border-bottom: 1px solid var(--kc-border); }
.batch-bar { display: flex; align-items: center; justify-content: space-between; padding: 4px 6px; border-radius: 8px; background: var(--kc-surface-2); }
.list-body { overflow: auto; padding: 6px; }
.items { position: relative; display: flex; flex-direction: column; gap: 4px; }
.task-item { padding: 9px 10px; border-radius: 8px; cursor: pointer; border: 1px solid transparent; transition: all 0.2s var(--kc-ease); }
.task-item:hover { background: var(--kc-surface-2); }
.task-item.active { background: var(--kc-primary-soft); border-color: color-mix(in srgb, var(--kc-primary) 30%, transparent); }
.task-row-top { display: flex; align-items: center; gap: 8px; margin-bottom: 5px; }
.task-name { font-weight: 550; font-size: 13.5px; flex: 1; min-width: 0; }
.task-meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; padding-left: 24px; }
.editor { padding: 16px 20px; display: flex; flex-direction: column; gap: 12px; }
.editor-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.editor-head-actions { flex: none; white-space: nowrap; }
.name-input { flex: 1; min-width: 0; font-size: 18px; font-weight: 650; }
.name-input :deep(.n-input__input-el) { font-size: 18px; font-weight: 650; }
.small { font-size: 12px; }
.live-banner { display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-radius: 10px; background: var(--kc-primary-soft); color: var(--kc-primary); font-size: 13px; }
.box-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.label { font-weight: 600; font-size: 13.5px; display: inline-flex; align-items: center; gap: 6px; }
.ai-btn { background: linear-gradient(120deg, var(--kc-primary-soft), rgba(6, 182, 212, 0.12)); }
.opt-panel { border: 1.5px dashed var(--kc-primary); border-radius: 14px; padding: 16px; background: var(--kc-surface-2); }
.opt-grid { display: grid; grid-template-columns: 1fr 1.3fr; gap: 14px; }
.opt-col { min-width: 0; }
.opt-title { font-size: 12.5px; font-weight: 600; margin-bottom: 8px; display: flex; align-items: center; gap: 6px; }
.optimized .opt-title { color: var(--kc-primary); }
.opt-content { max-height: 380px; overflow: auto; padding: 12px 14px; border-radius: 10px; background: var(--kc-surface); border: 1px solid var(--kc-border); font-size: 13.5px; }
.opt-content.plain { white-space: pre-wrap; line-height: 1.7; color: var(--kc-text-2); }
.opt-content :deep(.markdown-body) { font-size: 13.5px; }
.typing { font-weight: 400; font-size: 11px; padding: 1px 8px; border-radius: 10px; background: var(--kc-primary-soft); animation: kc-blink 1.2s infinite; }
.caret { display: inline-block; width: 8px; height: 16px; background: var(--kc-primary); vertical-align: text-bottom; animation: kc-blink 0.9s steps(1) infinite; }
@keyframes kc-blink { 50% { opacity: 0; } }
.opt-notes { margin-top: 12px; padding: 10px 14px; border-radius: 10px; background: var(--kc-surface); border: 1px solid var(--kc-border); }
.opt-notes :deep(.markdown-body) { font-size: 13px; }
.opt-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 12px; }
.optimized-saved { padding: 14px; border-radius: 12px; background: var(--kc-surface-2); border: 1px solid var(--kc-border); }
.params { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 20px; border-top: 1px solid var(--kc-border); padding-top: 12px; }
.params .full { grid-column: 1 / -1; }
.editor-foot { display: flex; justify-content: flex-end; gap: 10px; padding-top: 8px; }
@media (max-width: 1000px) { .tasks-page { grid-template-columns: 1fr; } .task-list { position: static; max-height: 320px; } .opt-grid { grid-template-columns: 1fr; } .params { grid-template-columns: 1fr; } }
</style>
