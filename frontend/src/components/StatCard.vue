<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useTransition, TransitionPresets } from '@vueuse/core'
import { NIcon } from 'naive-ui'
import { fmtNumber } from '@/utils'

const props = defineProps<{ label: string; value: number; icon: any; tone?: 'primary' | 'success' | 'error' | 'accent'; hint?: string }>()
const source = ref(0)
watch(() => props.value, (v) => (source.value = v), { immediate: true })
const animated = useTransition(source, { duration: 900, transition: TransitionPresets.easeOutCubic })
const display = computed(() => fmtNumber(Math.round(animated.value)))
</script>

<template>
  <div class="stat kc-card hoverable" :class="tone || 'primary'">
    <div class="icon"><n-icon :component="icon" size="22" /></div>
    <div class="body">
      <div class="label">{{ label }}</div>
      <div class="value">{{ display }}</div>
      <div v-if="hint" class="hint kc-muted">{{ hint }}</div>
    </div>
  </div>
</template>

<style scoped>
.stat { display: flex; gap: 12px; align-items: center; padding: 13px 16px; position: relative; overflow: hidden; }
.stat::after {
  content: ''; position: absolute; right: -30px; top: -30px; width: 100px; height: 100px; border-radius: 50%;
  background: var(--tone-soft); transition: transform 0.5s var(--kc-ease);
}
.stat:hover::after { transform: scale(1.25); }
.icon { width: 40px; height: 40px; border-radius: 10px; display: flex; align-items: center; justify-content: center; background: var(--tone-soft); color: var(--tone); flex: none; }
.label { font-size: 12.5px; color: var(--kc-text-2); }
.value { font-size: 24px; font-weight: 750; letter-spacing: -0.02em; line-height: 1.25; font-variant-numeric: tabular-nums; }
.hint { font-size: 12px; }
.primary { --tone: var(--kc-primary); --tone-soft: var(--kc-primary-soft); }
.success { --tone: #16a34a; --tone-soft: rgba(22, 163, 74, 0.1); }
.error { --tone: #dc2626; --tone-soft: rgba(220, 38, 38, 0.1); }
.accent { --tone: #0891b2; --tone-soft: rgba(8, 145, 178, 0.1); }
</style>
