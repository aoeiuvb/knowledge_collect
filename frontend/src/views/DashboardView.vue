<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NButton, NEmpty, NIcon, NSkeleton, NTag } from 'naive-ui'
import { AlertTriangle, Bolt, Books, CalendarTime, CircleCheck, FileText, Link as LinkIcon, Stars } from '@vicons/tabler'
import { api } from '@/api'
import StatCard from '@/components/StatCard.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useRunsStore } from '@/stores/runs'
import type { Dashboard } from '@/types'
import { toastError, ui } from '@/ui'
import { detectInput, fmtNumber, fmtTime, fromNow } from '@/utils'

const router = useRouter()
const runs = useRunsStore()
const data = ref<Dashboard | null>(null)
const input = ref('')
const submitting = ref(false)
const detected = computed(() => detectInput(input.value))

async function load() {
  try {
    data.value = await api.dashboard()
  } catch (e) {
    toastError(e, '加载总览失败')
  }
}

async function submit() {
  if (detected.value.kind === 'empty' || submitting.value) return
  submitting.value = true
  try {
    const res = await api.quickCollect(input.value)
    ui.message?.success(res.items.length > 1 ? `已拆分为 ${res.items.length} 个采集任务并开始执行` : '采集任务已创建并开始执行')
    input.value = ''
    load()
  } catch (e) {
    toastError(e, '提交失败')
  } finally {
    submitting.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submit()
}

function openTarget(_type: string, id: number) {
  router.push({ path: '/tasks', query: { id } })
}

onMounted(load)
watch(() => runs.tick, load)
</script>

<template>
  <div class="kc-page dashboard">
    <section class="hero kc-card">
      <div class="hero-text">
        <h2>想收集点什么？</h2>
        <p>粘贴一个或多个链接（自动识别分页并抓全），或直接描述采集与研究需求——全部由智能体自主抓取、归类并生成结构化笔记。</p>
      </div>
      <div class="hero-input" :class="{ focused: input.length > 0 }">
        <textarea
          v-model="input"
          rows="3"
          placeholder="https://example.com/article&#10;或：整理一下 2026 年主流 AI Agent 框架的对比"
          @keydown="onKeydown"
        />
        <div class="hero-actions">
          <transition name="fade" mode="out-in">
            <span v-if="detected.kind === 'link'" key="l" class="chip link"><n-icon :component="LinkIcon" /> {{ detected.urls.length > 1 ? `将拆分为 ${detected.urls.length} 个采集任务` : '智能体链接采集（支持自动分页）' }}</span>
            <span v-else-if="detected.kind === 'prompt'" key="p" class="chip prompt"><n-icon :component="Stars" /> 智能体研究采集</span>
            <span v-else key="e" class="kc-muted hint">Ctrl + Enter 快速提交</span>
          </transition>
          <div class="hero-btns">
            <n-button v-if="detected.kind !== 'empty'" quaternary @click="router.push({ path: '/tasks', query: { draft: input } })">详细编辑</n-button>
            <n-button type="primary" :loading="submitting" :disabled="detected.kind === 'empty'" @click="submit">
              <template #icon><n-icon :component="Bolt" /></template>
              开始采集
            </n-button>
          </div>
        </div>
      </div>
    </section>

    <section class="stats">
      <template v-if="data">
        <stat-card label="知识文档" :value="data.stats.documents" :icon="Books" :hint="`${data.stats.tasks} 个采集任务`" />
        <stat-card label="今日采集成功" :value="data.stats.today_success" :icon="CircleCheck" tone="success" :hint="`另有 ${data.stats.today_unchanged} 次无变化`" />
        <stat-card label="今日失败" :value="data.stats.today_failed" :icon="AlertTriangle" tone="error" hint="可在运行记录查看原因" />
        <stat-card label="今日 Tokens" :value="data.stats.today_tokens" :icon="Stars" tone="accent" hint="大模型调用消耗" />
      </template>
      <template v-else>
        <n-skeleton v-for="i in 4" :key="i" height="92px" :sharp="false" style="border-radius: 14px" />
      </template>
    </section>

    <section class="grid">
      <div class="kc-card panel">
        <h3 class="kc-section-title"><span class="pulse-dot" v-if="runs.activeCount" /> 进行中的任务</h3>
        <transition-group name="list" tag="div" class="run-list">
          <div v-for="r in runs.activeList" :key="r.run_id" class="run-row" @click="router.push({ path: '/runs', query: { run: r.run_id } })">
            <div class="run-main">
              <div class="kc-ellipsis run-label">{{ r.label || `任务 #${r.run_id}` }}</div>
              <status-badge :status="r.status" :stage-label="r.stage_label" :progress="r.progress" />
            </div>
            <div class="kc-progress"><i :style="{ width: `${Math.max(r.progress, 3)}%` }" /></div>
          </div>
        </transition-group>
        <n-empty v-if="!runs.activeCount" description="当前没有进行中的任务" size="small" class="empty" />
      </div>

      <div class="kc-card panel">
        <h3 class="kc-section-title"><n-icon :component="FileText" /> 最近产出</h3>
        <div v-if="!data" class="skeletons"><n-skeleton text :repeat="4" /></div>
        <transition-group v-else name="list" tag="div" class="doc-list">
          <div v-for="d in data.recent_documents" :key="d.id" class="doc-row" @click="router.push({ path: '/library', query: { doc: String(d.id) } })">
            <div class="doc-title kc-ellipsis">{{ d.title }}</div>
            <div class="doc-meta">
              <span class="kc-ellipsis">{{ d.category_path }}</span>
              <n-tag size="tiny" :bordered="false" round>v{{ d.version }}</n-tag>
              <span class="kc-muted">{{ fromNow(d.updated_at) }}</span>
            </div>
          </div>
        </transition-group>
        <n-empty v-if="data && !data.recent_documents.length" description="还没有知识文档，试试上方快捷采集" size="small" class="empty" />
      </div>

      <div class="kc-card panel">
        <h3 class="kc-section-title"><n-icon :component="CalendarTime" /> 即将执行</h3>
        <div v-if="data?.upcoming.length" class="up-list">
          <div v-for="u in data.upcoming" :key="`${u.target_type}-${u.target_id}`" class="up-row" @click="openTarget(u.target_type, u.target_id)">
            <n-icon :component="u.target_type === 'source' ? LinkIcon : Stars" class="kc-muted" />
            <span class="kc-ellipsis up-label">{{ u.label || `#${u.target_id}` }}</span>
            <span class="kc-muted up-time">{{ fmtTime(u.next_run_at) }}</span>
          </div>
        </div>
        <n-empty v-else description="没有配置周期任务" size="small" class="empty" />
      </div>

      <div class="kc-card panel">
        <h3 class="kc-section-title"><n-icon :component="CircleCheck" /> 最近运行</h3>
        <div v-if="data?.recent_runs.length" class="up-list">
          <div v-for="r in data.recent_runs" :key="r.id" class="up-row" @click="router.push({ path: '/runs', query: { run: r.id } })">
            <status-badge :status="r.status" :error="r.error" />
            <span class="kc-ellipsis up-label">{{ r.target_label || `#${r.target_id}` }}</span>
            <span class="kc-muted up-time">{{ fromNow(r.ended_at) }} · {{ fmtNumber(r.tokens) }} tok</span>
          </div>
        </div>
        <n-empty v-else description="暂无运行记录" size="small" class="empty" />
      </div>
    </section>
  </div>
</template>

<style scoped>
.dashboard { display: flex; flex-direction: column; gap: 10px; }
.hero {
  padding: 16px 20px; display: grid; grid-template-columns: minmax(220px, 1fr) 1.7fr; gap: 20px; align-items: center;
  background:
    radial-gradient(600px 200px at 0% 0%, var(--kc-primary-soft), transparent 70%),
    radial-gradient(500px 200px at 100% 100%, rgba(6, 182, 212, 0.08), transparent 70%),
    var(--kc-surface);
}
.hero-text h2 { margin: 0 0 4px; font-size: 20px; font-weight: 750; letter-spacing: -0.02em; }
.hero-text p { margin: 0; color: var(--kc-text-2); line-height: 1.65; font-size: 13px; }
.hero-input {
  border: 1.5px solid var(--kc-border); border-radius: 10px; background: var(--kc-surface); padding: 10px 12px 8px;
  transition: border-color 0.25s, box-shadow 0.25s var(--kc-ease);
}
.hero-input:focus-within, .hero-input.focused { border-color: var(--kc-primary); box-shadow: 0 0 0 4px var(--kc-primary-soft); }
.hero-input textarea { width: 100%; border: none; outline: none; resize: none; background: transparent; color: var(--kc-text); font: inherit; font-size: 14px; line-height: 1.6; }
.hero-input textarea::placeholder { color: var(--kc-text-3); }
.hero-actions { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 6px; }
.hero-btns { display: flex; gap: 8px; }
.chip { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; padding: 3px 10px; border-radius: 20px; }
.chip.link { background: rgba(6, 182, 212, 0.12); color: #0891b2; }
.chip.prompt { background: var(--kc-primary-soft); color: var(--kc-primary); }
.hint { font-size: 12px; }
.stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; }
.panel { padding: 14px 16px; min-height: 190px; }
.run-list, .doc-list { display: flex; flex-direction: column; gap: 6px; position: relative; }
.run-row { padding: 10px 12px; border-radius: 10px; background: var(--kc-surface-2); cursor: pointer; transition: background 0.2s; }
.run-row:hover { background: var(--kc-primary-soft); }
.run-main { display: flex; justify-content: space-between; gap: 12px; align-items: center; margin-bottom: 8px; }
.run-label { font-size: 13.5px; font-weight: 500; }
.doc-row { padding: 10px 12px; border-radius: 10px; cursor: pointer; transition: background 0.2s, transform 0.2s var(--kc-ease); }
.doc-row:hover { background: var(--kc-surface-2); transform: translateX(3px); }
.doc-title { font-weight: 550; font-size: 14px; }
.doc-meta { display: flex; gap: 8px; align-items: center; font-size: 12px; color: var(--kc-text-2); margin-top: 3px; }
.up-list { display: flex; flex-direction: column; }
.up-row { display: flex; align-items: center; gap: 10px; padding: 9px 6px; border-bottom: 1px dashed var(--kc-border); cursor: pointer; font-size: 13.5px; transition: padding 0.2s var(--kc-ease); }
.up-row:hover { padding-left: 10px; }
.up-row:last-child { border-bottom: none; }
.up-label { flex: 1; min-width: 0; }
.up-time { font-size: 12px; white-space: nowrap; }
.empty { padding: 30px 0; }
@media (max-width: 1100px) {
  .hero { grid-template-columns: 1fr; }
  .stats { grid-template-columns: repeat(2, 1fr); }
  .grid { grid-template-columns: 1fr; }
}
</style>
