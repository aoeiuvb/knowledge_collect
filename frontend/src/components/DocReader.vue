<script setup lang="ts">
import { computed, h, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useClipboard } from '@vueuse/core'
import {
  NButton, NCheckbox, NDynamicTags, NEmpty, NIcon, NInput, NModal, NSkeleton, NSpace, NTabPane, NTabs, NTag, NTooltip,
} from 'naive-ui'
import { AppWindow, Copy, ExternalLink, Folders, Maximize, Minimize, Refresh, Trash, World } from '@vicons/tabler'
import { api, fileUrl } from '@/api'
import CategorySelect from '@/components/CategorySelect.vue'
import MarkdownView from '@/components/MarkdownView.vue'
import VersionPanel from '@/components/VersionPanel.vue'
import { useRunsStore } from '@/stores/runs'
import type { DocDetail } from '@/types'
import { toastError, ui } from '@/ui'
import { fmtTime, hostOf } from '@/utils'

const props = withDefaults(
  defineProps<{
    docId: number
    fullscreen?: boolean
    standalone?: boolean
    initialTab?: string
  }>(),
  { fullscreen: false, standalone: false, initialTab: '' },
)
const emit = defineEmits<{
  changed: [kind: 'moved' | 'deleted' | 'updated']
  toggleFullscreen: []
  loaded: [doc: DocDetail]
}>()

const router = useRouter()
const runs = useRunsStore()
const { copy } = useClipboard()
const doc = ref<DocDetail | null>(null)
const loading = ref(false)
const tab = ref('summary')
const rawText = ref<string | null>(null)
const sourceDir = ref<string | null>(null)
const sourceText = ref<string | null>(null)
const headings = ref<{ id: string; text: string; level: number }[]>([])
const moveOpen = ref(false)
const moveCategory = ref<string | null>(null)
const moveTitle = ref('')

const liveRun = computed(() => {
  if (!doc.value?.task_id) return undefined
  return runs.byTarget('task', doc.value.task_id) || runs.byTarget('prompt', doc.value.task_id)
})

function resolveInitialTab(d: DocDetail): string {
  const target = props.initialTab
  if (target === 'raw' && d.has_raw) return 'raw'
  if (target === 'sources' && d.sources.length) return 'sources'
  if (target === 'html' && d.has_html) return 'html'
  if (target === 'versions') return 'versions'
  return 'summary'
}

async function load(keepTab = false) {
  loading.value = !doc.value || doc.value.id !== props.docId
  try {
    doc.value = await api.documents.get(props.docId)
    rawText.value = null
    sourceText.value = null
    if (!keepTab) {
      sourceDir.value = doc.value.sources[0]?.dir ?? null
      tab.value = resolveInitialTab(doc.value)
    }
    emit('loaded', doc.value)
    if (keepTab || tab.value !== 'summary') await onTab(tab.value)
  } catch (e) {
    toastError(e, '加载文档失败')
    doc.value = null
  } finally {
    loading.value = false
  }
}

async function onTab(name: string) {
  tab.value = name
  if (!doc.value) return
  if (name === 'raw' && rawText.value === null) {
    rawText.value = await api.documents.text(doc.value.id, '原文.md').catch(() => '（原文加载失败）')
  }
  if (name === 'sources' && sourceDir.value && sourceText.value === null) loadSource(sourceDir.value)
}

async function loadSource(dir: string) {
  sourceDir.value = dir
  sourceText.value = null
  sourceText.value = await api.documents.text(props.docId, `${dir}/原文.md`).catch(() => '（原文加载失败）')
}

function onNavigate(path: string) {
  if (path === '原文.md') onTab('raw')
  else if (path.startsWith('sources/')) {
    const dir = path.split('/').slice(0, 2).join('/')
    tab.value = 'sources'
    loadSource(dir)
  } else if (doc.value) window.open(fileUrl(doc.value.id, path), '_blank')
}

function openInNewWindow() {
  if (!doc.value) return
  const resolved = router.resolve({
    name: 'document',
    params: { id: String(doc.value.id) },
    query: tab.value && tab.value !== 'summary' ? { tab: tab.value } : undefined,
  })
  window.open(resolved.href, '_blank', 'noopener')
}

async function recollect(force = false) {
  if (!doc.value?.task_id) return
  try {
    await api.tasks.run(doc.value.task_id, force)
    ui.message?.success('已触发重新采集')
  } catch (e) {
    toastError(e)
  }
}

async function saveTags(tags: string[]) {
  if (!doc.value) return
  try {
    const updated = await api.documents.tags(doc.value.id, tags)
    doc.value.tags = updated.tags
  } catch (e) {
    toastError(e)
  }
}

function openMove() {
  if (!doc.value) return
  moveCategory.value = doc.value.category_path
  moveTitle.value = doc.value.title
  moveOpen.value = true
}

async function doMove() {
  if (!doc.value || !moveCategory.value) return
  try {
    await api.documents.move(doc.value.id, moveCategory.value, moveTitle.value)
    ui.message?.success('已移动')
    moveOpen.value = false
    await load(true)
    emit('changed', 'moved')
  } catch (e) {
    toastError(e, '移动失败')
  }
}

const deleteFiles = ref(true)
function remove() {
  if (!doc.value || !ui.dialog) return
  const target = doc.value
  deleteFiles.value = true
  ui.dialog.error({
    title: '删除文档',
    content: () =>
      h('div', { style: 'display:flex;flex-direction:column;gap:12px' }, [
        h('div', `确定删除「${target.title}」吗？数据库记录与版本历史将被清除。`),
        h(NCheckbox, { checked: deleteFiles.value, 'onUpdate:checked': (v: boolean) => (deleteFiles.value = v) }, { default: () => '同时删除知识库中的文件夹' }),
      ]),
    positiveText: '删除',
    negativeText: '取消',
    onPositiveClick: async () => {
      try {
        await api.documents.remove(target.id, deleteFiles.value)
        ui.message?.success('已删除')
        emit('changed', 'deleted')
      } catch (e) {
        toastError(e)
      }
    },
  })
}

function copyPath() {
  if (!doc.value) return
  copy(doc.value.abs_dir)
  ui.message?.success('已复制文件夹路径')
}

function scrollTo(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

watch(() => props.docId, () => load(), { immediate: true })
watch(() => runs.tick, () => { if (doc.value) load(true) })
</script>

<template>
  <div class="reader" :class="{ 'is-wide': fullscreen || standalone }">
    <div v-if="loading" class="reader-skeleton">
      <n-skeleton height="32px" width="60%" />
      <n-skeleton text :repeat="10" style="margin-top: 20px" />
    </div>
    <n-empty v-else-if="!doc" description="文档不存在或已删除" style="padding: 80px 0" />
    <template v-else>
      <header class="reader-head">
        <div class="crumbs kc-muted">
          <span v-for="(part, i) in doc.category_path.split('/')" :key="i">
            <span v-if="i" class="sep">/</span>{{ part }}
          </span>
        </div>
        <h1 class="title">{{ doc.title }}</h1>
        <div class="meta">
          <n-tag size="small" round :bordered="false" type="primary">智能采集</n-tag>
          <n-tag size="small" round :bordered="false">v{{ doc.version }}</n-tag>
          <n-tag v-if="doc.engine" size="small" round :bordered="false">{{ doc.engine === 'browser' ? 'Camoufox 渲染' : 'HTTP 指纹' }}</n-tag>
          <span class="kc-muted">更新于 {{ fmtTime(doc.updated_at, 'YYYY-MM-DD HH:mm') }}</span>
          <a v-if="doc.source_url" :href="doc.source_url" target="_blank" class="src-link"><n-icon :component="World" /> {{ hostOf(doc.source_url) }}</a>
        </div>
        <div class="tags-row">
          <n-dynamic-tags :value="doc.tags" size="small" round @update:value="saveTags" />
        </div>
        <div class="actions">
          <transition name="fade" mode="out-in">
            <div v-if="liveRun" class="live-chip" key="live">
              <span class="pulse-dot" /> {{ liveRun.status === 'queued' ? '排队中' : liveRun.stage_label }}
            </div>
            <n-space v-else key="btns" size="small">
              <n-button v-if="doc.task_id" size="small" secondary type="primary" @click="recollect(false)">
                <template #icon><n-icon :component="Refresh" /></template>检查更新
              </n-button>
              <n-button v-if="doc.task_id" size="small" quaternary @click="recollect(true)">强制重新生成</n-button>
            </n-space>
          </transition>
          <n-space size="small" align="center">
            <template v-if="!standalone">
              <n-tooltip>
                <template #trigger>
                  <n-button
                    size="small"
                    :type="fullscreen ? 'primary' : 'default'"
                    :secondary="fullscreen"
                    :quaternary="!fullscreen"
                    circle
                    :aria-label="fullscreen ? '退出全屏' : '全屏'"
                    @click="emit('toggleFullscreen')"
                  >
                    <template #icon><n-icon :component="fullscreen ? Minimize : Maximize" /></template>
                  </n-button>
                </template>
                {{ fullscreen ? '退出全屏（Esc）' : '内容区全屏' }}
              </n-tooltip>
              <n-tooltip>
                <template #trigger>
                  <n-button size="small" quaternary circle aria-label="在新窗口打开" @click="openInNewWindow">
                    <template #icon><n-icon :component="AppWindow" /></template>
                  </n-button>
                </template>
                在新窗口打开
              </n-tooltip>
            </template>
            <n-tooltip><template #trigger><n-button size="small" quaternary circle @click="openMove"><template #icon><n-icon :component="Folders" /></template></n-button></template>移动 / 重命名</n-tooltip>
            <n-tooltip><template #trigger><n-button size="small" quaternary circle @click="copyPath"><template #icon><n-icon :component="Copy" /></template></n-button></template>复制文件夹路径</n-tooltip>
            <n-tooltip v-if="doc.task_id"><template #trigger><n-button size="small" quaternary circle @click="router.push({ path: '/tasks', query: { id: String(doc.task_id) } })"><template #icon><n-icon :component="ExternalLink" /></template></n-button></template>查看采集任务</n-tooltip>
            <n-tooltip><template #trigger><n-button size="small" quaternary circle type="error" @click="remove"><template #icon><n-icon :component="Trash" /></template></n-button></template>删除</n-tooltip>
          </n-space>
        </div>
      </header>

      <n-tabs :value="tab" type="line" animated class="tabs" @update:value="onTab">
        <n-tab-pane name="summary" tab="总结">
          <div class="summary-wrap">
            <markdown-view :content="doc.summary" :doc-id="doc.id" @navigate="onNavigate" @headings="headings = $event" />
            <nav v-if="headings.length > 2" class="outline">
              <div class="outline-title kc-muted">目录</div>
              <a v-for="h in headings" :key="h.id" :class="`lv${h.level}`" @click.prevent="scrollTo(h.id)">{{ h.text }}</a>
            </nav>
          </div>
        </n-tab-pane>
        <n-tab-pane v-if="doc.has_raw" name="raw" tab="原文">
          <n-skeleton v-if="rawText === null" text :repeat="8" />
          <markdown-view v-else :content="rawText" :doc-id="doc.id" @navigate="onNavigate" />
        </n-tab-pane>
        <n-tab-pane v-if="doc.sources.length" name="sources" :tab="`来源 (${doc.sources.length})`">
          <div class="sources">
            <div class="source-chips">
              <button v-for="s in doc.sources" :key="s.dir" class="source-chip" :class="{ active: s.dir === sourceDir }" @click="loadSource(s.dir)">
                <span class="kc-ellipsis">{{ s.name }}</span>
                <span class="kc-muted host">{{ hostOf(s.url) }}</span>
              </button>
            </div>
            <div v-if="sourceDir" class="source-body">
              <div class="source-links">
                <a v-if="doc.sources.find((s) => s.dir === sourceDir)?.url" :href="doc.sources.find((s) => s.dir === sourceDir)!.url!" target="_blank"><n-icon :component="World" /> 打开原网页</a>
                <a :href="fileUrl(doc.id, `${sourceDir}/原文.html`)" target="_blank">查看 HTML 快照</a>
              </div>
              <n-skeleton v-if="sourceText === null" text :repeat="8" />
              <markdown-view v-else :content="sourceText" :doc-id="doc.id" :base-dir="sourceDir" @navigate="onNavigate" />
            </div>
          </div>
        </n-tab-pane>
        <n-tab-pane v-if="doc.has_html" name="html" tab="网页快照">
          <div class="snapshot-tip kc-muted">已禁用脚本的静态快照。<a :href="fileUrl(doc.id, '原文.html')" target="_blank">新窗口打开</a></div>
          <iframe class="snapshot" :src="fileUrl(doc.id, '原文.html')" sandbox="" referrerpolicy="no-referrer" />
        </n-tab-pane>
        <n-tab-pane name="versions" :tab="`版本历史 (${doc.versions.length})`">
          <version-panel :doc-id="doc.id" :versions="doc.versions" :current="doc.version" @rolled="load(true); emit('changed', 'updated')" />
        </n-tab-pane>
      </n-tabs>
    </template>

    <n-modal v-model:show="moveOpen" preset="card" title="移动 / 重命名" style="width: 480px" :bordered="false">
      <n-space vertical size="large">
        <div>
          <div class="field-label">目标分类</div>
          <category-select v-model="moveCategory" placeholder="例如：技术/大数据/Flink（不存在会自动创建）" />
        </div>
        <div>
          <div class="field-label">标题（同时作为文件夹名与文件名）</div>
          <n-input v-model:value="moveTitle" />
        </div>
      </n-space>
      <template #footer>
        <n-space justify="end">
          <n-button @click="moveOpen = false">取消</n-button>
          <n-button type="primary" :disabled="!moveCategory" @click="doMove">确定</n-button>
        </n-space>
      </template>
    </n-modal>
  </div>
</template>

<style scoped>
.reader { width: 100%; padding: 26px 34px 40px; container-type: inline-size; }
.reader.is-wide { width: 100%; max-width: 1360px; margin: 0 auto; padding: 28px 44px 56px; }
.reader-head { margin-bottom: 8px; }
.crumbs { font-size: 12.5px; }
.sep { margin: 0 6px; opacity: 0.6; }
.title { font-size: 26px; font-weight: 750; letter-spacing: -0.02em; line-height: 1.35; margin: 6px 0 12px; }
.meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 12.5px; }
.src-link { display: inline-flex; align-items: center; gap: 4px; }
.tags-row { margin: 12px 0; }
.actions { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; padding-bottom: 6px; }
.live-chip { display: inline-flex; align-items: center; gap: 8px; padding: 4px 12px; border-radius: 20px; background: var(--kc-primary-soft); color: var(--kc-primary); font-size: 12.5px; }
.tabs { margin-top: 6px; }
.summary-wrap { display: grid; grid-template-columns: minmax(0, 1fr) 210px; gap: 28px; align-items: start; }
.summary-wrap:has(> :only-child) { grid-template-columns: minmax(0, 1fr); }
.outline { position: sticky; top: 12px; display: flex; flex-direction: column; gap: 2px; border-left: 2px solid var(--kc-border); padding-left: 12px; max-height: 70vh; overflow: auto; }
.outline-title { font-size: 12px; margin-bottom: 6px; }
.outline a { font-size: 12.5px; color: var(--kc-text-2); cursor: pointer; padding: 3px 0; line-height: 1.4; transition: color 0.15s, transform 0.15s; text-decoration: none; }
.outline a:hover { color: var(--kc-primary); transform: translateX(2px); }
.outline a.lv3 { padding-left: 12px; font-size: 12px; }
.sources { display: flex; flex-direction: column; gap: 14px; }
.source-chips { display: flex; gap: 8px; flex-wrap: wrap; }
.source-chip {
  display: flex; flex-direction: column; align-items: flex-start; max-width: 260px; padding: 8px 12px; border-radius: 10px; cursor: pointer;
  border: 1px solid var(--kc-border); background: var(--kc-surface); color: var(--kc-text); font: inherit; font-size: 13px; transition: all 0.2s var(--kc-ease); text-align: left;
}
.source-chip:hover { border-color: var(--kc-primary); }
.source-chip.active { background: var(--kc-primary-soft); border-color: var(--kc-primary); }
.source-chip .host { font-size: 11.5px; }
.source-chip span { max-width: 100%; }
.source-links { display: flex; gap: 16px; font-size: 13px; margin-bottom: 12px; }
.source-links a { display: inline-flex; align-items: center; gap: 4px; }
.snapshot-tip { font-size: 12.5px; margin-bottom: 10px; }
.snapshot { width: 100%; height: 72vh; border: 1px solid var(--kc-border); border-radius: 12px; background: #fff; }
.field-label { font-size: 13px; font-weight: 550; margin-bottom: 6px; }
@container (max-width: 780px) {
  .summary-wrap { grid-template-columns: minmax(0, 1fr); }
  .outline { display: none; }
}
@media (max-width: 900px) {
  .reader.is-wide { padding: 20px 20px 40px; }
}
</style>
