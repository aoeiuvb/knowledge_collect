<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { refDebounced } from '@vueuse/core'
import { NIcon, NModal, NSpin } from 'naive-ui'
import { ArrowRight, Books, CornerDownLeft, FileText, History, LayoutGrid, Link as LinkIcon, Settings, Stars } from '@vicons/tabler'
import { api } from '@/api'
import type { Doc } from '@/types'
import { ui, toastError } from '@/ui'
import { detectInput } from '@/utils'

const show = defineModel<boolean>('show', { default: false })
const router = useRouter()
const text = ref('')
const debounced = refDebounced(text, 250)
const inputRef = ref<HTMLTextAreaElement>()
const active = ref(0)
const submitting = ref(false)
const docs = ref<Doc[]>([])
const searching = ref(false)

const detected = computed(() => detectInput(text.value))

interface Item { key: string; icon: any; title: string; desc?: string; run: () => void | Promise<void>; primary?: boolean }

const navItems: Item[] = [
  { key: 'nav-/', icon: LayoutGrid, title: '前往 总览', run: () => go('/') },
  { key: 'nav-/tasks', icon: Stars, title: '前往 采集任务', run: () => go('/tasks') },
  { key: 'nav-/runs', icon: History, title: '前往 运行记录', run: () => go('/runs') },
  { key: 'nav-/library', icon: Books, title: '前往 知识库', run: () => go('/library') },
  { key: 'nav-/settings', icon: Settings, title: '前往 设置', run: () => go('/settings') },
]

const items = computed<Item[]>(() => {
  const d = detected.value
  const out: Item[] = []
  if (d.kind === 'link') {
    const multi = d.urls.length > 1
    out.push({
      key: 'collect-link',
      icon: LinkIcon,
      primary: true,
      title: multi ? `按行拆分为 ${d.urls.length} 个采集任务并执行` : '交给智能体采集该链接',
      desc: '自动识别分页并抓全 → 智能归类 → 生成总结',
      run: submit,
    })
    out.push({
      key: 'edit-link',
      icon: Stars,
      title: '在采集任务编辑器中打开（可附加要求 / 设周期）',
      run: () => go('/tasks', { draft: text.value }),
    })
  } else if (d.kind === 'prompt') {
    out.push({
      key: 'collect-prompt',
      icon: Stars,
      primary: true,
      title: '创建采集任务并立即执行',
      desc: '智能体自主抓取目标链接/分页或联网研究并整理成笔记',
      run: submit,
    })
    out.push({
      key: 'edit-prompt',
      icon: Stars,
      title: '在采集任务编辑器中打开（可先 AI 优化）',
      run: () => go('/tasks', { draft: text.value }),
    })
  }
  for (const doc of docs.value) {
    out.push({ key: `doc-${doc.id}`, icon: FileText, title: doc.title, desc: doc.category_path, run: () => go('/library', { doc: String(doc.id) }) })
  }
  if (d.kind === 'empty') out.push(...navItems)
  return out
})

watch(debounced, async (q) => {
  active.value = 0
  if (!q.trim() || detectInput(q).kind === 'link') {
    docs.value = []
    return
  }
  searching.value = true
  try {
    docs.value = (await api.documents.list({ q: q.trim(), limit: 6 })).items
  } catch {
    docs.value = []
  } finally {
    searching.value = false
  }
})

watch(show, async (v) => {
  if (v) {
    await nextTick()
    inputRef.value?.focus()
  } else {
    text.value = ''
    docs.value = []
  }
})

function go(path: string, query?: Record<string, string>) {
  show.value = false
  router.push({ path, query })
}

async function submit() {
  if (submitting.value) return
  submitting.value = true
  try {
    const res = await api.quickCollect(text.value)
    ui.message?.success(res.items.length > 1 ? `已创建 ${res.items.length} 个采集任务并开始执行` : '采集任务已创建并开始执行')
    show.value = false
  } catch (e) {
    toastError(e, '提交失败')
  } finally {
    submitting.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    active.value = (active.value + 1) % Math.max(items.value.length, 1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    active.value = (active.value - 1 + items.value.length) % Math.max(items.value.length, 1)
  } else if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    items.value[active.value]?.run()
  }
}
</script>

<template>
  <n-modal v-model:show="show" transform-origin="center" :auto-focus="false">
    <div class="palette">
      <div class="input-wrap">
        <textarea
          ref="inputRef"
          v-model="text"
          rows="1"
          placeholder="粘贴链接（多行自动拆分），或输入采集要求 / 研究主题…"
          @keydown="onKeydown"
          @input="(e) => { const t = e.target as HTMLTextAreaElement; t.style.height = 'auto'; t.style.height = Math.min(t.scrollHeight, 180) + 'px' }"
        />
        <transition name="fade">
          <span v-if="detected.kind !== 'empty'" class="chip" :class="detected.kind">
            {{ detected.kind === 'link' ? (detected.urls.length > 1 ? `将拆为 ${detected.urls.length} 个任务` : '智能体链接采集') : '智能体研究采集' }}
          </span>
        </transition>
      </div>
      <div class="list">
        <n-spin :show="submitting || searching" size="small">
          <transition-group name="list" tag="div" class="items">
            <div
              v-for="(item, i) in items"
              :key="item.key"
              class="item"
              :class="{ active: i === active, primary: item.primary }"
              @mouseenter="active = i"
              @click="item.run()"
            >
              <n-icon :component="item.icon" size="18" class="item-icon" />
              <div class="item-body">
                <div class="item-title kc-ellipsis">{{ item.title }}</div>
                <div v-if="item.desc" class="item-desc kc-ellipsis">{{ item.desc }}</div>
              </div>
              <n-icon :component="i === active ? CornerDownLeft : ArrowRight" size="15" class="item-enter" />
            </div>
          </transition-group>
        </n-spin>
      </div>
      <div class="footer kc-muted">
        <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
        <span><kbd>Enter</kbd> 执行</span>
        <span><kbd>Shift</kbd>+<kbd>Enter</kbd> 换行</span>
        <span><kbd>Esc</kbd> 关闭</span>
      </div>
    </div>
  </n-modal>
</template>

<style scoped>
.palette {
  position: fixed; top: 12vh; left: 0; right: 0; margin: 0 auto;
  width: min(640px, 92vw); background: var(--kc-surface); border: 1px solid var(--kc-border);
  border-radius: 18px; box-shadow: 0 24px 80px rgba(0, 0, 0, 0.25); overflow: hidden;
}
.input-wrap { position: relative; padding: 18px 20px 14px; border-bottom: 1px solid var(--kc-border); }
textarea {
  width: 100%; border: none; outline: none; resize: none; background: transparent; color: var(--kc-text);
  font: inherit; font-size: 16px; line-height: 1.6; padding-right: 150px;
}
textarea::placeholder { color: var(--kc-text-3); }
.chip { position: absolute; right: 18px; top: 20px; font-size: 12px; padding: 3px 10px; border-radius: 20px; }
.chip.link { background: rgba(6, 182, 212, 0.12); color: #0891b2; }
.chip.prompt { background: var(--kc-primary-soft); color: var(--kc-primary); }
.list { max-height: 380px; overflow: auto; padding: 8px; }
.items { position: relative; display: flex; flex-direction: column; gap: 2px; min-height: 40px; }
.item { display: flex; align-items: center; gap: 12px; padding: 10px 12px; border-radius: 10px; cursor: pointer; transition: background 0.15s; }
.item.active { background: var(--kc-primary-soft); }
.item.primary .item-title { font-weight: 600; color: var(--kc-primary); }
.item-icon { color: var(--kc-text-3); flex: none; }
.item.active .item-icon { color: var(--kc-primary); }
.item-body { flex: 1; min-width: 0; }
.item-title { font-size: 14px; }
.item-desc { font-size: 12px; color: var(--kc-text-3); margin-top: 2px; }
.item-enter { color: var(--kc-text-3); opacity: 0; transition: opacity 0.15s; }
.item.active .item-enter { opacity: 1; }
.footer { display: flex; gap: 16px; padding: 10px 18px; border-top: 1px solid var(--kc-border); font-size: 12px; background: var(--kc-surface-2); }
kbd { font-family: inherit; font-size: 11px; padding: 1px 5px; margin: 0 2px; border-radius: 5px; border: 1px solid var(--kc-border); background: var(--kc-surface); }
</style>
