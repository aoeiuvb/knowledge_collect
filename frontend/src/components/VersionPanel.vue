<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NButton, NEmpty, NIcon, NPopconfirm, NRadioButton, NRadioGroup, NSpin, NTag, NTimeline, NTimelineItem } from 'naive-ui'
import { ArrowBackUp, GitCompare } from '@vicons/tabler'
import { api } from '@/api'
import DiffView from '@/components/DiffView.vue'
import type { DocVersion } from '@/types'
import { toastError, ui } from '@/ui'
import { fmtTime } from '@/utils'

const props = defineProps<{ docId: number; versions: DocVersion[]; current: number }>()
const emit = defineEmits<{ rolled: [] }>()

const a = ref<number | null>(null)
const b = ref<number | null>(null)
const file = ref<'summary' | 'raw'>('summary')
const diff = ref('')
const loading = ref(false)
const mode = ref<'side-by-side' | 'line-by-line'>('side-by-side')

const sorted = computed(() => [...props.versions].sort((x, y) => y.version - x.version))

watch(
  () => [props.docId, props.versions.length],
  () => {
    const vs = sorted.value
    b.value = vs[0]?.version ?? null
    a.value = vs[1]?.version ?? vs[0]?.version ?? null
  },
  { immediate: true },
)

watch([a, b, file], async () => {
  if (a.value == null || b.value == null) return
  loading.value = true
  try {
    diff.value = (await api.documents.diff(props.docId, a.value, b.value, file.value)).diff
  } catch (e) {
    diff.value = ''
    toastError(e, '加载对比失败')
  } finally {
    loading.value = false
  }
}, { immediate: true })

function pick(v: number) {
  if (v === b.value) return
  if (v === a.value) {
    a.value = b.value
    b.value = v
    return
  }
  if (b.value != null && v > b.value) {
    a.value = b.value
    b.value = v
  } else a.value = v
}

async function rollback(v: number) {
  try {
    await api.documents.rollback(props.docId, v)
    ui.message?.success(`已回滚至 v${v}（生成新版本 v${props.current + 1}）`)
    emit('rolled')
  } catch (e) {
    toastError(e, '回滚失败')
  }
}
</script>

<template>
  <div class="versions">
    <div class="timeline">
      <n-timeline>
        <n-timeline-item
          v-for="v in sorted"
          :key="v.version"
          :type="v.version === current ? 'success' : v.version === a || v.version === b ? 'info' : 'default'"
        >
          <div class="v-item" :class="{ selected: v.version === a || v.version === b }" @click="pick(v.version)">
            <div class="v-head">
              <b>v{{ v.version }}</b>
              <n-tag v-if="v.version === current" size="tiny" type="success" round :bordered="false">当前</n-tag>
              <n-tag v-if="v.version === a" size="tiny" round :bordered="false">A</n-tag>
              <n-tag v-if="v.version === b" size="tiny" type="info" round :bordered="false">B</n-tag>
            </div>
            <div class="kc-muted v-meta">{{ fmtTime(v.created_at, 'YYYY-MM-DD HH:mm') }} · {{ v.note || '更新' }}</div>
            <n-popconfirm v-if="v.version !== current" @positive-click="rollback(v.version)">
              <template #trigger>
                <n-button size="tiny" quaternary class="rb" @click.stop><template #icon><n-icon :component="ArrowBackUp" /></template>回滚到此版本</n-button>
              </template>
              回滚会以 v{{ v.version }} 的内容生成新版本，当前内容仍保留在历史中。
            </n-popconfirm>
          </div>
        </n-timeline-item>
      </n-timeline>
    </div>
    <div class="diff-area">
      <div class="diff-toolbar">
        <span class="kc-section-title" style="margin: 0"><n-icon :component="GitCompare" /> v{{ a }} → v{{ b }}</span>
        <div class="tools">
          <n-radio-group v-model:value="file" size="small">
            <n-radio-button value="summary">总结</n-radio-button>
            <n-radio-button value="raw">原文</n-radio-button>
          </n-radio-group>
          <n-radio-group v-model:value="mode" size="small">
            <n-radio-button value="side-by-side">并排</n-radio-button>
            <n-radio-button value="line-by-line">行内</n-radio-button>
          </n-radio-group>
        </div>
      </div>
      <n-empty v-if="versions.length < 2" description="只有一个版本，暂无可对比内容" style="padding: 60px 0" />
      <n-spin v-else :show="loading">
        <diff-view :diff="diff" :mode="mode" />
      </n-spin>
    </div>
  </div>
</template>

<style scoped>
.versions { display: grid; grid-template-columns: 240px 1fr; gap: 20px; }
.timeline { max-height: 70vh; overflow: auto; padding: 4px 8px 4px 2px; }
.v-item { padding: 6px 10px; margin: -6px -10px; border-radius: 10px; cursor: pointer; transition: background 0.2s; }
.v-item:hover, .v-item.selected { background: var(--kc-surface-2); }
.v-head { display: flex; gap: 6px; align-items: center; }
.v-meta { font-size: 12px; margin: 2px 0; }
.rb { margin-left: -6px; opacity: 0; transition: opacity 0.2s; }
.v-item:hover .rb { opacity: 1; }
.diff-area { min-width: 0; }
.diff-toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; gap: 10px; flex-wrap: wrap; }
.tools { display: flex; gap: 8px; }
</style>
