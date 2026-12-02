<script setup lang="ts">
import { computed, h, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NDataTable, NIcon, NPopconfirm, NTabPane, NTabs, NTag, type DataTableColumns } from 'naive-ui'
import { Clock, Stars, Trash } from '@vicons/tabler'
import { api } from '@/api'
import RunDetail from '@/components/RunDetail.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunsStore } from '@/stores/runs'
import type { Run } from '@/types'
import { toastError, ui } from '@/ui'
import { duration, fmtNumber, fmtTime } from '@/utils'

const route = useRoute()
const router = useRouter()
const runs = useRunsStore()
const items = ref<Run[]>([])
const total = ref(0)
const loading = ref(true)
const filter = ref('')
const page = ref(1)
const pageSize = 30
const detailId = ref<number | null>(null)
const detailOpen = ref(false)

const FILTERS: Record<string, string> = { '': '全部', 'queued,running': '进行中', success: '成功', unchanged: '无变化', failed: '失败' }

async function load() {
  try {
    const res = await api.runs.list({ status: filter.value || undefined, limit: pageSize, offset: (page.value - 1) * pageSize })
    items.value = res.items
    total.value = res.total
  } catch (e) {
    toastError(e)
  } finally {
    loading.value = false
  }
}

function openDetail(id: number, syncUrl = true) {
  detailId.value = id
  detailOpen.value = true
  if (syncUrl && route.path === '/runs' && String(route.query.run || '') !== String(id)) {
    router.replace({ query: { ...route.query, run: String(id) } })
  }
}

async function clear() {
  const res = await api.runs.clear()
  ui.message?.success(`已清理 ${res.deleted} 条记录`)
  load()
}

const columns = computed<DataTableColumns<Run>>(() => [
  {
    title: '状态', key: 'status', width: 170,
    render: (r) => {
      const l = runs.live[r.id]
      return h(StatusBadge, { status: l?.status || r.status, stageLabel: l?.stage_label, progress: l?.progress, error: r.error })
    },
  },
  {
    title: '目标', key: 'target_label', minWidth: 280,
    render: (r) => h('div', { class: 'target' }, [
      h(NIcon, { component: Stars, class: 'kc-muted' }),
      h('span', { class: 'kc-ellipsis' }, r.target_label || `#${r.target_id}`),
    ]),
  },
  {
    title: '触发', key: 'trigger', width: 110,
    render: (r) => h(NTag, { size: 'small', bordered: false, round: true, type: r.trigger === 'schedule' ? 'info' : 'default' }, {
      default: () => (r.trigger === 'schedule' ? '定时' : '手动') + (r.force ? '·强制' : ''),
      icon: r.trigger === 'schedule' ? () => h(NIcon, { component: Clock }) : undefined,
    }),
  },
  { title: 'Tokens', key: 'tokens', width: 90, render: (r) => fmtNumber(runs.live[r.id]?.tokens ?? r.tokens) },
  { title: '耗时', key: 'duration', width: 90, render: (r) => duration(r.started_at, r.ended_at) },
  { title: '创建时间', key: 'created_at', width: 130, render: (r) => fmtTime(r.created_at) },
])

const rowProps = (r: Run) => ({ style: 'cursor: pointer', onClick: () => openDetail(r.id) })

watch([filter, page], load)
watch(() => runs.tick, load)
watch(detailOpen, (v) => {
  if (!v && route.path === '/runs' && route.query.run !== undefined) {
    const { run: _removed, ...rest } = route.query
    router.replace({ query: rest })
  }
})
watch(
  () => route.query.run,
  (v) => {
    if (route.path !== '/runs') return
    const raw = Array.isArray(v) ? v[0] : v
    const id = Number(raw)
    if (Number.isFinite(id) && id > 0) {
      if (detailId.value !== id || !detailOpen.value) openDetail(id, false)
    } else if (!raw && detailOpen.value) {
      detailOpen.value = false
    }
  },
)
onMounted(() => {
  load()
  const raw = Array.isArray(route.query.run) ? route.query.run[0] : route.query.run
  const id = Number(raw)
  if (Number.isFinite(id) && id > 0) openDetail(id, false)
})
</script>

<template>
  <div class="kc-page">
    <div class="kc-page-header">
      <div>
        <h2>运行记录</h2>
        <p>每一次采集的执行过程、日志与 Token 消耗</p>
      </div>
      <n-popconfirm @positive-click="clear">
        <template #trigger>
          <n-button quaternary><template #icon><n-icon :component="Trash" /></template>清理已结束记录</n-button>
        </template>
        删除所有已结束（非排队/运行中）的运行记录？
      </n-popconfirm>
    </div>
    <div class="kc-card table-card">
      <n-tabs v-model:value="filter" type="line" size="small" class="filters" @update:value="page = 1">
        <n-tab-pane v-for="(label, key) in FILTERS" :key="key" :name="key" :tab="label" />
      </n-tabs>
      <n-data-table
        :columns="columns"
        :data="items"
        :loading="loading"
        :bordered="false"
        :row-props="rowProps"
        :row-key="(r: Run) => r.id"
        remote
        :pagination="{ page, pageSize, itemCount: total, onUpdatePage: (p: number) => (page = p) }"
      />
    </div>
    <run-detail v-model:show="detailOpen" :run-id="detailId" />
  </div>
</template>

<style scoped>
.table-card { padding: 2px 12px 10px; min-height: calc(100vh - 134px); }
.filters { margin-bottom: 4px; }
:deep(.target) { display: flex; gap: 8px; align-items: center; min-width: 0; }
</style>
