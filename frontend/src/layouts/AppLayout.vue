<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { onKeyStroke, useStorage } from '@vueuse/core'
import { NBadge, NButton, NIcon, NPopover, NTag, NTooltip } from 'naive-ui'
import {
  AlertTriangle, Books, ChevronsLeft, ChevronsRight, Command, DeviceDesktop, History, LayoutGrid,
  Moon, Search, Settings as SettingsIcon, Stars, Sun,
} from '@vicons/tabler'
import CommandPalette from '@/components/CommandPalette.vue'
import { useRunsStore } from '@/stores/runs'
import { useTheme } from '@/theme'

const route = useRoute()
const router = useRouter()
const runs = useRunsStore()
const { mode, cycle } = useTheme()
const collapsed = useStorage('kc-sidebar-collapsed', false)
const paletteOpen = ref(false)

const nav = [
  { path: '/', label: '总览', icon: LayoutGrid },
  { path: '/tasks', label: '采集任务', icon: Stars },
  { path: '/runs', label: '运行记录', icon: History },
  { path: '/library', label: '知识库', icon: Books },
  { path: '/settings', label: '设置', icon: SettingsIcon },
]
const activeIndex = computed(() => Math.max(0, nav.findIndex((n) => (n.path === '/' ? route.path === '/' : route.path.startsWith(n.path)))))
const themeIcon = computed(() => (mode.value === 'auto' ? DeviceDesktop : mode.value === 'dark' ? Moon : Sun))
const themeLabel = computed(() => ({ auto: '跟随系统', light: '亮色', dark: '暗色' })[mode.value])
const isMac = navigator.platform.toLowerCase().includes('mac')
const nowMs = ref(Date.now())
let timer: ReturnType<typeof setInterval> | null = null

function remainText(expiresAt: string): string {
  const sec = Math.max(0, Math.ceil((new Date(expiresAt).getTime() - nowMs.value) / 1000))
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

watch(
  () => runs.verifications.length,
  (len) => {
    if (len > 0 && !timer) {
      nowMs.value = Date.now()
      timer = setInterval(() => { nowMs.value = Date.now() }, 1000)
    } else if (len === 0 && timer) {
      clearInterval(timer)
      timer = null
    }
  },
  { immediate: true },
)

onKeyStroke(['k', 'K'], (e) => {
  if (e.metaKey || e.ctrlKey) {
    e.preventDefault()
    paletteOpen.value = !paletteOpen.value
  }
})

onMounted(() => runs.connect())
onBeforeUnmount(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="layout" :class="{ collapsed }">
    <aside class="sidebar">
      <div class="brand" @click="router.push('/')">
        <img src="/favicon.svg" alt="" />
        <transition name="fade"><span v-if="!collapsed" class="brand-text">知识采集</span></transition>
      </div>
      <nav class="nav">
        <span class="nav-indicator" :style="{ transform: `translateY(${activeIndex * 46}px)` }" />
        <n-tooltip v-for="item in nav" :key="item.path" placement="right" :disabled="!collapsed">
          <template #trigger>
            <router-link :to="item.path" class="nav-item" :class="{ active: nav[activeIndex].path === item.path }">
              <n-icon :component="item.icon" size="20" />
              <span class="nav-label">{{ item.label }}</span>
              <span v-if="item.path === '/runs' && runs.activeCount" class="nav-count">{{ runs.activeCount }}</span>
            </router-link>
          </template>
          {{ item.label }}
        </n-tooltip>
      </nav>
      <div class="sidebar-footer">
        <n-tooltip placement="right">
          <template #trigger>
            <button class="icon-btn" @click="cycle"><n-icon :component="themeIcon" size="18" /></button>
          </template>
          主题：{{ themeLabel }}
        </n-tooltip>
        <button class="icon-btn" @click="collapsed = !collapsed">
          <n-icon :component="collapsed ? ChevronsRight : ChevronsLeft" size="18" />
        </button>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <transition name="slide-up" mode="out-in">
          <h1 :key="route.path" class="page-title">{{ route.meta.title }}</h1>
        </transition>
        <button class="cmd-trigger" @click="paletteOpen = true">
          <n-icon :component="Search" size="16" />
          <span>粘贴链接，或描述想研究的主题…</span>
          <kbd><n-icon :component="Command" v-if="isMac" size="12" /><template v-else>Ctrl</template> K</kbd>
        </button>
        <div class="top-actions">
          <n-popover trigger="click" placement="bottom-end" :width="340">
            <template #trigger>
              <n-badge :value="runs.activeCount" :show="runs.activeCount > 0" :offset="[-4, 4]">
                <n-button quaternary circle>
                  <template #icon>
                    <span v-if="runs.activeCount" class="pulse-dot" />
                    <n-icon v-else :component="History" />
                  </template>
                </n-button>
              </n-badge>
            </template>
            <div class="live-pop">
              <div class="live-pop-title">进行中的任务</div>
              <div v-if="!runs.activeCount" class="kc-muted live-empty">暂无进行中的任务</div>
              <transition-group name="list" tag="div" class="live-list">
                <div v-for="r in runs.activeList" :key="r.run_id" class="live-item" @click="router.push({ path: '/runs', query: { run: r.run_id } })">
                  <div class="live-head">
                    <span class="kc-ellipsis">{{ r.label || `任务 #${r.run_id}` }}</span>
                    <span class="kc-muted">{{ r.status === 'queued' ? '排队中' : r.stage_label }}</span>
                  </div>
                  <div class="kc-progress"><i :style="{ width: `${Math.max(r.progress, 4)}%` }" /></div>
                </div>
              </transition-group>
            </div>
          </n-popover>
        </div>
      </header>

      <div v-if="runs.verifications.length" class="verify-bar">
        <div v-for="v in runs.verifications" :key="v.id" class="verify-item">
          <div class="verify-info">
            <n-icon :component="AlertTriangle" size="18" class="verify-icon" />
            <n-tag size="small" type="warning" round :bordered="false">需要人工验证</n-tag>
            <div class="verify-text">
              <div class="verify-title kc-ellipsis">
                <strong>{{ v.domain || '目标站点' }}</strong>
                <span class="kc-muted kc-mono verify-url">{{ v.url }}</span>
              </div>
              <div class="verify-hint kc-muted">
                {{ v.hint || '已弹出可见浏览器窗口，请在窗口内完成人机验证后点击右侧按钮继续。' }}
                <span class="kc-mono verify-remain">剩余 {{ remainText(v.expires_at) }}</span>
              </div>
            </div>
          </div>
          <div class="verify-actions">
            <n-button v-if="v.run_id" size="small" text @click="router.push({ path: '/runs', query: { run: v.run_id } })">查看任务</n-button>
            <n-button size="small" quaternary :disabled="runs.busyVerify[v.id]" @click="runs.cancelVerification(v.id)">放弃</n-button>
            <n-button size="small" type="primary" :loading="runs.busyVerify[v.id]" @click="runs.confirmVerification(v.id)">已完成验证，继续抓取</n-button>
          </div>
        </div>
      </div>

      <main class="content">
        <router-view v-slot="{ Component, route: r }">
          <transition name="page" mode="out-in">
            <keep-alive :include="['LibraryView']">
              <component :is="Component" :key="r.path" />
            </keep-alive>
          </transition>
        </router-view>
      </main>
    </div>

    <command-palette v-model:show="paletteOpen" />
  </div>
</template>

<style scoped>
.layout { display: flex; height: 100vh; overflow: hidden; }
.sidebar {
  width: var(--kc-sidebar); flex: none; display: flex; flex-direction: column; padding: 14px 10px;
  background: var(--kc-surface); border-right: 1px solid var(--kc-border);
  transition: width 0.3s var(--kc-ease), background-color 0.3s;
}
.collapsed .sidebar { width: 68px; }
.brand { display: flex; align-items: center; gap: 10px; padding: 2px 8px 16px; cursor: pointer; height: 50px; }
.brand img { width: 30px; height: 30px; flex: none; transition: transform 0.4s var(--kc-ease); }
.brand:hover img { transform: rotate(-8deg) scale(1.06); }
.brand-text { font-weight: 800; font-size: 16.5px; letter-spacing: 0.02em; white-space: nowrap; }
.nav { position: relative; display: flex; flex-direction: column; gap: 4px; }
.nav-indicator {
  position: absolute; left: 0; right: 0; top: 0; height: 42px; border-radius: 10px;
  background: var(--kc-primary-soft); transition: transform 0.35s var(--kc-ease);
}
.nav-indicator::before {
  content: ''; position: absolute; left: -10px; top: 10px; bottom: 10px; width: 3px; border-radius: 0 3px 3px 0; background: var(--kc-primary);
}
.nav-item {
  position: relative; display: flex; align-items: center; gap: 12px; height: 42px; padding: 0 13px; border-radius: 10px;
  color: var(--kc-text-2); font-weight: 500; text-decoration: none !important; white-space: nowrap; overflow: hidden;
  transition: color 0.2s, background-color 0.2s;
}
.nav-item:hover { color: var(--kc-text); background: rgba(128, 128, 140, 0.06); }
.nav-item.active { color: var(--kc-primary); }
.nav-label { transition: opacity 0.2s; }
.collapsed .nav-label { opacity: 0; }
.nav-count {
  margin-left: auto; min-width: 20px; height: 20px; padding: 0 6px; border-radius: 10px; font-size: 12px; line-height: 20px; text-align: center;
  background: var(--kc-primary); color: #fff;
}
.collapsed .nav-count { position: absolute; right: 6px; top: 4px; margin: 0; min-width: 16px; height: 16px; line-height: 16px; font-size: 10px; padding: 0 4px; }
.sidebar-footer { margin-top: auto; display: flex; gap: 6px; padding: 0 4px; }
.collapsed .sidebar-footer { flex-direction: column; align-items: center; }
.icon-btn {
  width: 36px; height: 36px; border-radius: 10px; border: 1px solid var(--kc-border); background: transparent; color: var(--kc-text-2);
  display: inline-flex; align-items: center; justify-content: center; cursor: pointer; transition: all 0.2s;
}
.icon-btn:hover { color: var(--kc-primary); border-color: var(--kc-primary); }

.main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.topbar {
  height: 54px; flex: none; display: flex; align-items: center; gap: 16px; padding: 0 18px;
  background: var(--kc-glass); backdrop-filter: saturate(180%) blur(14px); border-bottom: 1px solid var(--kc-border);
  position: relative; z-index: 10;
}
.page-title { margin: 0; font-size: 16px; font-weight: 650; min-width: 96px; }
.cmd-trigger {
  flex: 1; max-width: 520px; margin: 0 auto; height: 34px; display: flex; align-items: center; gap: 10px; padding: 0 12px;
  border-radius: 10px; border: 1px solid var(--kc-border); background: var(--kc-surface-2); color: var(--kc-text-3); cursor: pointer;
  font-size: 13px; transition: all 0.25s var(--kc-ease);
}
.cmd-trigger:hover { border-color: var(--kc-primary); box-shadow: 0 0 0 4px var(--kc-primary-soft); color: var(--kc-text-2); }
.cmd-trigger span { flex: 1; text-align: left; }
kbd {
  display: inline-flex; align-items: center; gap: 2px; font-family: inherit; font-size: 11px; padding: 2px 6px; border-radius: 6px;
  border: 1px solid var(--kc-border); background: var(--kc-surface); color: var(--kc-text-3);
}
.top-actions { display: flex; align-items: center; gap: 8px; min-width: 110px; justify-content: flex-end; }
.content { flex: 1; overflow: auto; position: relative; }

.live-pop-title { font-weight: 600; margin-bottom: 10px; }
.live-empty { padding: 12px 0; text-align: center; }
.live-list { display: flex; flex-direction: column; gap: 8px; position: relative; }
.live-item { padding: 10px; border-radius: 10px; background: var(--kc-surface-2); cursor: pointer; transition: background 0.2s; }
.live-item:hover { background: var(--kc-primary-soft); }
.live-head { display: flex; justify-content: space-between; gap: 10px; font-size: 13px; margin-bottom: 8px; }

.verify-bar {
  flex: none; display: flex; flex-direction: column; gap: 6px; padding: 8px 18px;
  background: rgba(245, 158, 11, 0.1); border-bottom: 1px solid rgba(245, 158, 11, 0.28);
}
.verify-item { display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.verify-info { display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1; }
.verify-icon { color: #d97706; flex: none; }
.verify-text { min-width: 0; flex: 1; }
.verify-title { display: flex; align-items: center; gap: 8px; font-size: 13.5px; }
.verify-url { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.verify-hint { font-size: 12px; margin-top: 2px; }
.verify-remain { margin-left: 8px; color: #b45309; font-weight: 600; }
.verify-actions { display: flex; align-items: center; gap: 8px; flex: none; }
</style>
