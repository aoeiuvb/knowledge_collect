<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NEmpty, NIcon, NTooltip } from 'naive-ui'
import { Books, DeviceDesktop, Moon, Sun } from '@vicons/tabler'
import DocReader from '@/components/DocReader.vue'
import { useRunsStore } from '@/stores/runs'
import { useTheme } from '@/theme'
import type { DocDetail } from '@/types'

const route = useRoute()
const router = useRouter()
const runs = useRunsStore()
const { mode, cycle } = useTheme()

const docTitle = ref('')
const docId = computed(() => {
  const raw = Array.isArray(route.params.id) ? route.params.id[0] : route.params.id
  const id = Number(raw)
  return Number.isFinite(id) && id > 0 ? id : null
})
const initialTab = computed(() => (typeof route.query.tab === 'string' ? route.query.tab : ''))
const themeIcon = computed(() => (mode.value === 'auto' ? DeviceDesktop : mode.value === 'dark' ? Moon : Sun))
const themeLabel = computed(() => ({ auto: '跟随系统', light: '亮色', dark: '暗色' })[mode.value])

function onLoaded(doc: DocDetail) {
  docTitle.value = doc.title
  document.title = `${doc.title} · 知识采集`
}

function onChanged(kind: 'moved' | 'deleted' | 'updated') {
  if (kind === 'deleted') {
    router.replace('/library')
  }
}

function openInLibrary() {
  if (docId.value) router.push({ path: '/library', query: { doc: String(docId.value) } })
  else router.push('/library')
}

onMounted(() => runs.connect())
</script>

<template>
  <div class="doc-window">
    <header class="doc-topbar">
      <div class="left">
        <button class="brand" @click="router.push('/')">
          <img src="/favicon.svg" alt="" />
          <span>知识采集</span>
        </button>
        <span class="sep kc-muted">/</span>
        <span class="doc-name kc-ellipsis">{{ docTitle || '文档阅读' }}</span>
      </div>
      <div class="right">
        <n-button size="small" quaternary @click="openInLibrary">
          <template #icon><n-icon :component="Books" /></template>
          在知识库中打开
        </n-button>
        <n-tooltip placement="bottom">
          <template #trigger>
            <button class="icon-btn" aria-label="切换主题" @click="cycle">
              <n-icon :component="themeIcon" size="18" />
            </button>
          </template>
          主题：{{ themeLabel }}
        </n-tooltip>
      </div>
    </header>

    <main class="doc-main">
      <doc-reader
        v-if="docId"
        :key="docId"
        :doc-id="docId"
        standalone
        :initial-tab="initialTab"
        @loaded="onLoaded"
        @changed="onChanged"
      />
      <div v-else class="invalid">
        <n-empty description="无效的文档链接">
          <template #extra>
            <n-button type="primary" size="small" @click="router.replace('/library')">前往知识库</n-button>
          </template>
        </n-empty>
      </div>
    </main>
  </div>
</template>

<style scoped>
.doc-window { height: 100vh; display: flex; flex-direction: column; background: var(--kc-surface); overflow: hidden; }
.doc-topbar {
  height: 54px; flex: none; display: flex; align-items: center; justify-content: space-between; gap: 16px;
  padding: 0 24px; background: var(--kc-glass); backdrop-filter: saturate(180%) blur(14px);
  border-bottom: 1px solid var(--kc-border); z-index: 10;
}
.left { display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1; }
.brand {
  display: inline-flex; align-items: center; gap: 8px; padding: 4px 6px; border: none; background: transparent;
  color: var(--kc-text); font: inherit; font-weight: 700; font-size: 15px; cursor: pointer; flex: none;
  border-radius: 8px; transition: background-color 0.2s;
}
.brand:hover { background: var(--kc-primary-soft); color: var(--kc-primary); }
.brand img { width: 24px; height: 24px; }
.sep { flex: none; opacity: 0.6; }
.doc-name { font-size: 14px; font-weight: 550; color: var(--kc-text-2); min-width: 0; }
.right { display: flex; align-items: center; gap: 8px; flex: none; }
.icon-btn {
  width: 34px; height: 34px; border-radius: 10px; border: 1px solid var(--kc-border); background: transparent; color: var(--kc-text-2);
  display: inline-flex; align-items: center; justify-content: center; cursor: pointer; transition: all 0.2s;
}
.icon-btn:hover { color: var(--kc-primary); border-color: var(--kc-primary); }
.doc-main { flex: 1; overflow: auto; }
.invalid { height: 100%; display: flex; align-items: center; justify-content: center; }
</style>
