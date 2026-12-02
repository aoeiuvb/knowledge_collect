<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { onClickOutside, onKeyStroke, refDebounced } from '@vueuse/core'
import { NButton, NEmpty, NIcon, NInput, NSkeleton, NTag, NTooltip } from 'naive-ui'
import { Books, FileText, Folders, Pin, PinnedOff, Search, X } from '@vicons/tabler'
import { api } from '@/api'
import CategoryTree from '@/components/CategoryTree.vue'
import DocReader from '@/components/DocReader.vue'
import { useRunsStore } from '@/stores/runs'
import type { CategoryNode, Doc } from '@/types'
import { toastError, ui } from '@/ui'
import { fromNow } from '@/utils'

defineOptions({ name: 'LibraryView' })

const route = useRoute()
const router = useRouter()
const runs = useRunsStore()
const tree = ref<CategoryNode[]>([])
const total = ref(0)
const docs = ref<Doc[]>([])
const loading = ref(true)
const category = ref<string | null>(null)
const q = ref('')
const qDebounced = refDebounced(q, 300)
const currentId = ref<number | null>(null)
const dragging = ref<number | null>(null)
const readerFullscreen = ref(false)
const listBodyRef = ref<HTMLElement>()

// 分类目录：默认折叠，悬浮展开（支持悬停展开、点击切换、可选固定、拖拽自动展开）
const treeOpen = ref(false)
const treePinned = ref(false)
const treeFloatRef = ref<HTMLElement>()
const treeTriggerRef = ref<HTMLElement>()
let closeTimer: ReturnType<typeof setTimeout> | null = null
let hoverOpenedAt = 0

const treeVisible = computed(() => !readerFullscreen.value && (treeOpen.value || treePinned.value))

function cancelTreeClose() {
  if (closeTimer) {
    clearTimeout(closeTimer)
    closeTimer = null
  }
}

function scheduleTreeClose(delay = 220) {
  cancelTreeClose()
  if (treePinned.value) return
  closeTimer = setTimeout(() => {
    treeOpen.value = false
    closeTimer = null
  }, delay)
}

function closeTree(force = false) {
  cancelTreeClose()
  treeOpen.value = false
  if (force) treePinned.value = false
}

function onTreeTriggerEnter() {
  if (readerFullscreen.value) return
  cancelTreeClose()
  if (!treeOpen.value && !treePinned.value) {
    hoverOpenedAt = Date.now()
    treeOpen.value = true
  }
}

function onTreeTriggerLeave() {
  if (dragging.value !== null) return
  scheduleTreeClose(220)
}

function onTreeTriggerClick() {
  if (readerFullscreen.value) return
  cancelTreeClose()
  // 鼠标移入按钮瞬间刚触发悬停展开时紧跟着点击，避免闪烁关闭
  if (treeOpen.value && !treePinned.value && Date.now() - hoverOpenedAt < 380) {
    return
  }
  if (treeVisible.value) {
    closeTree(true)
  } else {
    treeOpen.value = true
  }
}

function openTreeForDrag() {
  if (readerFullscreen.value) return
  cancelTreeClose()
  treeOpen.value = true
}

function togglePin() {
  cancelTreeClose()
  treePinned.value = !treePinned.value
  treeOpen.value = treePinned.value
}

function onSelectCategory(path: string | null) {
  category.value = path
}

onClickOutside(
  treeFloatRef,
  () => {
    if (treeOpen.value && !treePinned.value) closeTree()
  },
  { ignore: [treeTriggerRef] },
)

function parseDocQuery(): number | null {
  const raw = Array.isArray(route.query.doc) ? route.query.doc[0] : route.query.doc
  const id = Number(raw)
  return Number.isFinite(id) && id > 0 ? id : null
}

async function loadTree() {
  try {
    const [t, all] = await Promise.all([api.categories(), api.documents.list({ limit: 1 })])
    tree.value = t
    total.value = all.total
  } catch (e) {
    toastError(e, '加载目录失败')
  }
}

async function loadDocs(opts: { query?: string; cat?: string | null } = {}) {
  const keyword = opts.query !== undefined ? opts.query : qDebounced.value
  const cat = opts.cat !== undefined ? opts.cat : category.value
  try {
    const res = await api.documents.list({ q: keyword || undefined, category: cat || undefined, limit: 500 })
    docs.value = res.items
  } catch (e) {
    toastError(e, '加载文档失败')
  } finally {
    loading.value = false
  }
}

async function scrollActiveCardIntoView() {
  await nextTick()
  const activeEl = listBodyRef.value?.querySelector('.doc-card.active') as HTMLElement | null
  activeEl?.scrollIntoView({ block: 'nearest' })
}

async function syncDocFromRoute() {
  if (route.path !== '/library') return
  const id = parseDocQuery()
  if (!id) return
  if (currentId.value !== id) currentId.value = id
  if (!loading.value && (category.value || q.value) && !docs.value.some((d) => d.id === id)) {
    category.value = null
    q.value = ''
    await loadDocs({ query: '', cat: null })
  }
  await scrollActiveCardIntoView()
}

function open(doc: Doc) {
  currentId.value = doc.id
  if (route.path === '/library') {
    router.replace({ query: { ...route.query, doc: String(doc.id) } })
  }
}

function onDragStart(e: DragEvent, doc: Doc) {
  dragging.value = doc.id
  e.dataTransfer?.setData('text/kc-doc', String(doc.id))
  if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move'
}

function onDragEnd() {
  dragging.value = null
  if (!treePinned.value) scheduleTreeClose(180)
}

async function onDrop(docId: number, path: string) {
  dragging.value = null
  const doc = docs.value.find((d) => d.id === docId)
  if (doc?.category_path === path) {
    if (!treePinned.value) closeTree()
    return
  }
  try {
    await api.documents.move(docId, path)
    ui.message?.success(`已移动到 ${path}`)
    await Promise.all([loadTree(), loadDocs()])
  } catch (e) {
    toastError(e, '移动失败')
  } finally {
    if (!treePinned.value) closeTree()
  }
}

function onChanged(kind: string) {
  if (kind === 'deleted') {
    currentId.value = null
    readerFullscreen.value = false
    if (route.path === '/library') router.replace({ query: {} })
  }
  loadTree()
  loadDocs()
}

function toggleFullscreen() {
  readerFullscreen.value = !readerFullscreen.value
  if (readerFullscreen.value) closeTree()
}

onKeyStroke('Escape', (e) => {
  if (route.path !== '/library') return
  if (document.querySelector('.n-modal-mask')) return
  if (treeVisible.value) {
    e.preventDefault()
    closeTree(true)
    return
  }
  if (readerFullscreen.value) {
    e.preventDefault()
    readerFullscreen.value = false
  }
})

watch([qDebounced, category], () => loadDocs())
watch(() => runs.tick, () => { loadTree(); loadDocs() })
watch(
  () => [route.path, route.query.doc],
  () => {
    if (route.path === '/library') syncDocFromRoute()
  },
)

onMounted(async () => {
  const id = parseDocQuery()
  if (id) currentId.value = id
  await Promise.all([loadTree(), loadDocs()])
  await scrollActiveCardIntoView()
})

onActivated(() => {
  syncDocFromRoute()
})

onDeactivated(() => {
  closeTree()
})

onBeforeUnmount(() => {
  cancelTreeClose()
})
</script>

<template>
  <div class="library" :class="{ 'reader-fullscreen': readerFullscreen }">
    <transition name="tree-float">
      <aside
        v-show="treeVisible"
        ref="treeFloatRef"
        class="tree-float"
        aria-label="分类目录悬浮面板"
        @mouseenter="cancelTreeClose"
        @mouseleave="onTreeTriggerLeave"
        @dragover.prevent="cancelTreeClose"
      >
        <div class="pane-head">
          <span class="pane-title"><n-icon :component="Books" /> 分类目录</span>
          <div class="pane-head-actions">
            <n-tooltip placement="bottom">
              <template #trigger>
                <n-button
                  size="tiny"
                  :type="treePinned ? 'primary' : 'default'"
                  :secondary="treePinned"
                  :quaternary="!treePinned"
                  circle
                  :aria-label="treePinned ? '取消固定分类目录' : '固定分类目录'"
                  @click="togglePin"
                >
                  <template #icon><n-icon :component="treePinned ? PinnedOff : Pin" /></template>
                </n-button>
              </template>
              {{ treePinned ? '取消固定' : '固定展开' }}
            </n-tooltip>
            <n-tooltip placement="bottom">
              <template #trigger>
                <n-button size="tiny" quaternary circle aria-label="收起分类目录" @click="closeTree(true)">
                  <template #icon><n-icon :component="X" /></template>
                </n-button>
              </template>
              收起
            </n-tooltip>
          </div>
        </div>
        <div class="pane-body">
          <category-tree :tree="tree" :selected="category" :total="total" @select="onSelectCategory" @drop="onDrop" />
          <div class="drop-tip kc-muted">提示：拖动右侧文档到「分类」或目录上即可移动</div>
        </div>
      </aside>
    </transition>

    <section class="pane list-pane" :aria-hidden="readerFullscreen">
      <div class="list-tools">
        <div class="list-search-row">
          <div
            ref="treeTriggerRef"
            class="tree-trigger-wrap"
            @mouseenter="onTreeTriggerEnter"
            @mouseleave="onTreeTriggerLeave"
            @dragenter.prevent="openTreeForDrag"
            @dragover.prevent="openTreeForDrag"
          >
            <n-button
              size="small"
              :type="treeVisible || category || dragging !== null ? 'primary' : 'default'"
              :secondary="treeVisible || !!category || dragging !== null"
              :quaternary="!treeVisible && !category && dragging === null"
              aria-label="分类目录"
              :aria-expanded="treeVisible"
              class="tree-trigger-btn"
              :class="{ 'drag-ready': dragging !== null }"
              @click="onTreeTriggerClick"
            >
              <template #icon><n-icon :component="Folders" /></template>
              分类
            </n-button>
          </div>
          <n-input v-model:value="q" placeholder="全文搜索标题、总结、原文…" clearable size="small">
            <template #prefix><n-icon :component="Search" /></template>
          </n-input>
        </div>
        <div v-if="category" class="active-cat-bar">
          <n-tag size="small" round closable :bordered="false" type="primary" @close="category = null">
            分类：{{ category }}
          </n-tag>
        </div>
      </div>
      <div ref="listBodyRef" class="list-body">
        <div v-if="loading" class="skeletons"><n-skeleton v-for="i in 6" :key="i" height="78px" :sharp="false" style="border-radius: 10px" /></div>
        <transition-group v-else name="list" tag="div" class="doc-cards">
          <div
            v-for="d in docs"
            :key="d.id"
            class="doc-card"
            :class="{ active: d.id === currentId, dragging: d.id === dragging }"
            draggable="true"
            @click="open(d)"
            @dragstart="onDragStart($event, d)"
            @dragend="onDragEnd"
          >
            <div class="doc-head">
              <n-icon :component="FileText" class="kind-icon" />
              <span class="doc-title">{{ d.title }}</span>
            </div>
            <div v-if="d.excerpt" class="doc-excerpt">{{ d.excerpt }}</div>
            <div class="doc-foot">
              <span class="kc-ellipsis cat">{{ d.category_path }}</span>
              <n-tag v-if="d.version > 1" size="tiny" round :bordered="false" type="info">v{{ d.version }}</n-tag>
              <span class="kc-muted">{{ fromNow(d.updated_at) }}</span>
            </div>
          </div>
        </transition-group>
        <n-empty v-if="!loading && !docs.length" :description="q ? '没有匹配的文档' : '这里还没有文档'" style="padding: 60px 0" />
      </div>
    </section>

    <section class="pane reader-pane">
      <transition name="page" mode="out-in">
        <doc-reader
          v-if="currentId"
          :key="currentId"
          :doc-id="currentId"
          :fullscreen="readerFullscreen"
          @changed="onChanged"
          @toggle-fullscreen="toggleFullscreen"
        />
        <div v-else class="reader-empty">
          <n-empty description="选择一篇文档开始阅读">
            <template #icon><n-icon :component="Books" /></template>
          </n-empty>
        </div>
      </transition>
    </section>
  </div>
</template>

<style scoped>
.library {
  position: relative;
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  height: 100%;
  transition: grid-template-columns 0.28s var(--kc-ease);
}
.library.reader-fullscreen {
  grid-template-columns: 0px minmax(0, 1fr);
}
.pane { min-height: 0; min-width: 0; display: flex; flex-direction: column; border-right: 1px solid var(--kc-border); }

/* 分类目录悬浮层：默认折叠，悬停/点击时悬浮在内容区左侧上方，不挤压页面布局 */
.tree-float {
  position: absolute;
  top: 48px;
  left: 10px;
  bottom: 10px;
  width: 268px;
  z-index: 30;
  display: flex;
  flex-direction: column;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: 12px;
  box-shadow: 0 12px 36px rgba(16, 24, 40, 0.14), 0 2px 8px rgba(16, 24, 40, 0.06);
}
.tree-float::before {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  top: -12px;
  height: 12px;
}
:global(html.dark) .tree-float {
  box-shadow: 0 14px 40px rgba(0, 0, 0, 0.5), 0 2px 10px rgba(0, 0, 0, 0.35);
}
.tree-float-enter-active,
.tree-float-leave-active {
  transition: opacity 0.2s var(--kc-ease), transform 0.22s var(--kc-ease);
}
.tree-float-enter-from,
.tree-float-leave-to {
  opacity: 0;
  transform: translate(-6px, -4px) scale(0.98);
}

.pane-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  font-weight: 600; padding: 12px 10px 8px 14px; font-size: 13.5px; white-space: nowrap;
  border-bottom: 1px solid var(--kc-border);
}
.pane-title { display: inline-flex; align-items: center; gap: 7px; min-width: 0; }
.pane-head-actions { display: inline-flex; align-items: center; gap: 2px; flex: none; }
.pane-body { flex: 1; min-height: 0; overflow: auto; padding: 6px 10px 14px; }
.drop-tip { font-size: 11.5px; padding: 12px 8px 4px; }

.list-pane {
  background: var(--kc-surface-2);
  overflow: hidden;
  transition: opacity 0.2s var(--kc-ease);
}
.library.reader-fullscreen .list-pane {
  opacity: 0;
  border-right-width: 0;
  pointer-events: none;
}
.list-tools { display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; border-bottom: 1px solid var(--kc-border); }
.list-search-row { display: flex; align-items: center; gap: 8px; }
.tree-trigger-wrap { flex: none; display: inline-flex; }
.tree-trigger-btn { padding: 0 9px; }
.tree-trigger-btn.drag-ready { border: 1px dashed var(--kc-primary); }
.active-cat-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.list-body { flex: 1; overflow: auto; padding: 10px; }
.skeletons { display: flex; flex-direction: column; gap: 8px; }
.doc-cards { position: relative; display: flex; flex-direction: column; gap: 8px; }
.doc-card {
  padding: 11px 13px; border-radius: 10px; background: var(--kc-surface); border: 1px solid var(--kc-border); cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.25s var(--kc-ease), transform 0.25s var(--kc-ease), opacity 0.2s;
}
.doc-card:hover { box-shadow: var(--kc-shadow); transform: translateY(-1px); }
.doc-card.active { border-color: var(--kc-primary); box-shadow: 0 0 0 3px var(--kc-primary-soft); }
.doc-card.dragging { opacity: 0.45; }
.doc-head { display: flex; gap: 8px; align-items: flex-start; }
.kind-icon { margin-top: 3px; color: var(--kc-text-3); flex: none; }
.doc-title { font-weight: 600; font-size: 14px; line-height: 1.45; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.doc-excerpt { font-size: 12.5px; color: var(--kc-text-2); line-height: 1.6; margin: 6px 0 0; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.doc-foot { display: flex; gap: 8px; align-items: center; font-size: 11.5px; margin-top: 8px; }
.cat { flex: 1; min-width: 0; color: var(--kc-text-3); }
.reader-pane { overflow: auto; border-right: none; background: var(--kc-surface); }
.reader-empty { height: 100%; display: flex; align-items: center; justify-content: center; }
@media (max-width: 1200px) {
  .library { grid-template-columns: 280px minmax(0, 1fr); }
  .library.reader-fullscreen { grid-template-columns: 0px minmax(0, 1fr); }
}
</style>
