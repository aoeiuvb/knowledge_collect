<script setup lang="ts">
import { computed, h, ref, watch } from 'vue'
import { NIcon, NTree, type TreeOption } from 'naive-ui'
import { Folder } from '@vicons/tabler'
import type { CategoryNode } from '@/types'

const props = defineProps<{ tree: CategoryNode[]; selected: string | null; total: number }>()
const emit = defineEmits<{ select: [path: string | null]; drop: [docId: number, path: string] }>()

const ALL = '__all__'
const expanded = ref<string[]>([])
const dragOver = ref<string | null>(null)

function toOptions(nodes: CategoryNode[]): TreeOption[] {
  return nodes.map((n) => ({
    key: n.path,
    label: n.name,
    count: n.total_docs,
    children: n.children.length ? toOptions(n.children) : undefined,
  }))
}

const data = computed<TreeOption[]>(() => [{ key: ALL, label: '全部文档', count: props.total, isLeaf: true }, ...toOptions(props.tree)])
const selectedKeys = computed(() => [props.selected ?? ALL])
let initialized = false
watch(() => props.tree, (t) => {
  if (!initialized && t.length) {
    expanded.value = t.map((n) => n.path)
    initialized = true
  }
}, { immediate: true })

function renderLabel({ option }: { option: TreeOption }) {
  const key = option.key as string
  const droppable = key !== ALL
  return h(
    'div',
    {
      class: ['tree-label', { 'drag-over': dragOver.value === key }],
      onDragover: droppable ? (e: DragEvent) => { e.preventDefault(); dragOver.value = key } : undefined,
      onDragleave: droppable ? () => { if (dragOver.value === key) dragOver.value = null } : undefined,
      onDrop: droppable
        ? (e: DragEvent) => {
            e.preventDefault()
            dragOver.value = null
            const id = Number(e.dataTransfer?.getData('text/kc-doc'))
            if (id) emit('drop', id, key)
          }
        : undefined,
    },
    [h('span', { class: 'tree-name' }, option.label as string), option.count ? h('span', { class: 'tree-count' }, String(option.count)) : null],
  )
}

function renderPrefix({ option }: { option: TreeOption }) {
  if (option.key === ALL) return null
  const open = expanded.value.includes(option.key as string)
  return h(NIcon, { size: 16, color: open ? 'var(--kc-primary)' : 'var(--kc-text-3)' }, { default: () => h(Folder) })
}

function onSelect(keys: string[]) {
  const key = keys[0]
  emit('select', !key || key === ALL ? null : key)
}
</script>

<template>
  <n-tree
    block-line
    :data="data"
    :selected-keys="selectedKeys"
    v-model:expanded-keys="expanded"
    :render-label="renderLabel"
    :render-prefix="renderPrefix"
    expand-on-click
    animated
    @update:selected-keys="onSelect"
  />
</template>

<style>
.tree-label { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 2px 6px; margin: -2px -6px; border-radius: 6px; transition: background 0.15s, box-shadow 0.15s; }
.tree-label.drag-over { background: var(--kc-primary-soft); box-shadow: inset 0 0 0 1.5px var(--kc-primary); }
.tree-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tree-count { font-size: 11.5px; color: var(--kc-text-3); background: rgba(128, 128, 140, 0.1); padding: 0 7px; border-radius: 10px; line-height: 18px; }
</style>
