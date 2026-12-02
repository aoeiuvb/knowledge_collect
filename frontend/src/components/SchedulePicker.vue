<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NInput, NInputNumber, NRadioButton, NRadioGroup, NSelect, NTimePicker } from 'naive-ui'
import type { Schedule } from '@/types'

const model = defineModel<Schedule | null>({ default: null })

type Preset = 'none' | 'hourly' | 'every6h' | 'daily' | 'weekly' | 'custom'
const WEEKDAYS = [
  { label: '周一', value: 'mon' }, { label: '周二', value: 'tue' }, { label: '周三', value: 'wed' },
  { label: '周四', value: 'thu' }, { label: '周五', value: 'fri' }, { label: '周六', value: 'sat' }, { label: '周日', value: 'sun' },
]

const preset = ref<Preset>('none')
const time = ref('08:00')
const weekday = ref('mon')
const customType = ref<'interval' | 'cron'>('interval')
const customMinutes = ref(120)
const customCron = ref('0 9 * * *')

function parse(v: Schedule | null) {
  if (!v) return (preset.value = 'none')
  if (v.type === 'interval') {
    if (v.minutes === 60) return (preset.value = 'hourly')
    if (v.minutes === 360) return (preset.value = 'every6h')
    preset.value = 'custom'
    customType.value = 'interval'
    customMinutes.value = v.minutes || 60
    return
  }
  const expr = (v.expr || '').trim()
  let m = expr.match(/^(\d+) (\d+) \* \* \*$/)
  if (m) {
    preset.value = 'daily'
    time.value = `${m[2].padStart(2, '0')}:${m[1].padStart(2, '0')}`
    return
  }
  m = expr.match(/^(\d+) (\d+) \* \* (mon|tue|wed|thu|fri|sat|sun)$/)
  if (m) {
    preset.value = 'weekly'
    time.value = `${m[2].padStart(2, '0')}:${m[1].padStart(2, '0')}`
    weekday.value = m[3]
    return
  }
  preset.value = 'custom'
  customType.value = 'cron'
  customCron.value = expr
}

const built = computed<Schedule | null>(() => {
  const [h, mi] = time.value.split(':').map((x) => parseInt(x, 10))
  switch (preset.value) {
    case 'none': return null
    case 'hourly': return { type: 'interval', minutes: 60 }
    case 'every6h': return { type: 'interval', minutes: 360 }
    case 'daily': return { type: 'cron', expr: `${mi} ${h} * * *` }
    case 'weekly': return { type: 'cron', expr: `${mi} ${h} * * ${weekday.value}` }
    default:
      return customType.value === 'interval'
        ? { type: 'interval', minutes: Math.max(1, customMinutes.value || 1) }
        : { type: 'cron', expr: customCron.value.trim() }
  }
})

const description = computed(() => {
  const s = built.value
  if (!s) return '不自动执行，仅手动触发'
  if (preset.value === 'daily') return `每天 ${time.value} 自动检查更新`
  if (preset.value === 'weekly') return `每${WEEKDAYS.find((w) => w.value === weekday.value)?.label} ${time.value} 自动检查更新`
  if (s.type === 'interval') {
    const m = s.minutes || 0
    return m % 60 === 0 ? `每 ${m / 60} 小时自动检查更新` : `每 ${m} 分钟自动检查更新`
  }
  return `按 Cron 表达式「${s.expr}」执行（分 时 日 月 周，周可用 mon~sun）`
})

let syncing = false
watch(model, (v) => {
  if (syncing) return
  parse(v)
}, { immediate: true })
watch(built, (v) => {
  syncing = true
  model.value = v
  queueMicrotask(() => (syncing = false))
}, { deep: true })
</script>

<template>
  <div class="schedule-picker">
    <n-radio-group v-model:value="preset" size="small">
      <n-radio-button value="none">不重复</n-radio-button>
      <n-radio-button value="hourly">每小时</n-radio-button>
      <n-radio-button value="every6h">每 6 小时</n-radio-button>
      <n-radio-button value="daily">每天</n-radio-button>
      <n-radio-button value="weekly">每周</n-radio-button>
      <n-radio-button value="custom">自定义</n-radio-button>
    </n-radio-group>
    <transition name="slide-up" mode="out-in">
      <div v-if="preset === 'daily' || preset === 'weekly'" :key="preset" class="row">
        <n-select v-if="preset === 'weekly'" v-model:value="weekday" :options="WEEKDAYS" size="small" style="width: 100px" />
        <n-time-picker v-model:formatted-value="time" value-format="HH:mm" format="HH:mm" size="small" style="width: 120px" :actions="null" />
      </div>
      <div v-else-if="preset === 'custom'" key="custom" class="row">
        <n-radio-group v-model:value="customType" size="small">
          <n-radio-button value="interval">固定间隔</n-radio-button>
          <n-radio-button value="cron">Cron</n-radio-button>
        </n-radio-group>
        <n-input-number v-if="customType === 'interval'" v-model:value="customMinutes" :min="1" size="small" style="width: 160px">
          <template #suffix>分钟</template>
        </n-input-number>
        <n-input v-else v-model:value="customCron" size="small" placeholder="0 9 * * mon" class="kc-mono" style="width: 200px" />
      </div>
    </transition>
    <div class="desc kc-muted">{{ description }}</div>
  </div>
</template>

<style scoped>
.schedule-picker { display: flex; flex-direction: column; gap: 10px; width: 100%; }
.row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.desc { font-size: 12.5px; }
</style>
