<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { NAutoComplete } from 'naive-ui'
import { api } from '@/api'
import type { CategoryNode } from '@/types'

const model = defineModel<string | null>({ default: null })
defineProps<{ placeholder?: string }>()
const paths = ref<string[]>([])

function flatten(nodes: CategoryNode[], out: string[] = []): string[] {
  for (const n of nodes) {
    out.push(n.path)
    flatten(n.children, out)
  }
  return out
}

onMounted(async () => {
  try {
    paths.value = flatten(await api.categories())
  } catch {
    paths.value = []
  }
})

const text = computed({
  get: () => model.value || '',
  set: (v: string) => (model.value = v.trim() ? v : null),
})
const options = computed(() => {
  const q = text.value.trim().toLowerCase()
  return paths.value.filter((p) => !q || p.toLowerCase().includes(q)).slice(0, 12).map((p) => ({ label: p, value: p }))
})
</script>

<template>
  <n-auto-complete
    v-model:value="text"
    :options="options"
    :placeholder="placeholder || '留空则由 AI 自动归类，例如：技术/大数据/Flink'"
    clearable
    :get-show="() => true"
  />
</template>
