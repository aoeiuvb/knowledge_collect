<script setup lang="ts">
import { computed } from 'vue'
import { NTag, NTooltip } from 'naive-ui'
import type { RunStatus } from '@/types'
import { STATUS_META } from '@/utils'

const props = defineProps<{ status: RunStatus | null | undefined; stageLabel?: string; progress?: number; error?: string | null; size?: 'small' | 'medium' }>()

const meta = computed(() => (props.status ? STATUS_META[props.status] : { label: '未运行', type: 'default' as const }))
const live = computed(() => props.status === 'running' || props.status === 'queued')
</script>

<template>
  <transition name="fade" mode="out-in">
    <div v-if="live" :key="'live'" class="live">
      <span class="pulse-dot" :class="{ queued: status === 'queued' }" />
      <span class="live-text">{{ status === 'queued' ? '排队中' : stageLabel || '运行中' }}</span>
      <div v-if="status === 'running'" class="kc-progress live-bar"><i :style="{ width: `${Math.max(progress || 0, 5)}%` }" /></div>
    </div>
    <n-tooltip v-else-if="error && status === 'failed'" :key="'err'" :style="{ maxWidth: '420px' }">
      <template #trigger>
        <n-tag :type="meta.type" :size="size || 'small'" round :bordered="false">{{ meta.label }}</n-tag>
      </template>
      {{ error }}
    </n-tooltip>
    <n-tag v-else :key="status || 'none'" :type="meta.type" :size="size || 'small'" round :bordered="false">{{ meta.label }}</n-tag>
  </transition>
</template>

<style scoped>
.live { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--kc-primary); min-width: 120px; }
.pulse-dot.queued { background: var(--kc-text-3); }
.live-text { white-space: nowrap; }
.live-bar { width: 56px; }
</style>
