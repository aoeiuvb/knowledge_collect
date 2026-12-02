<script setup lang="ts">
import { computed, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import { NConfigProvider, NDialogProvider, NGlobalStyle, NLoadingBarProvider, NMessageProvider, NNotificationProvider, dateZhCN, zhCN } from 'naive-ui'
import AppLayout from '@/layouts/AppLayout.vue'
import ProviderBridge from '@/components/ProviderBridge.vue'
import { useTheme } from '@/theme'

const route = useRoute()
const { theme, overrides, isDark } = useTheme()
const isStandalone = computed(() => Boolean(route.meta.standalone))

watchEffect(() => {
  document.documentElement.classList.toggle('dark', isDark.value)
})
</script>

<template>
  <n-config-provider :theme="theme" :theme-overrides="overrides" :locale="zhCN" :date-locale="dateZhCN">
    <n-global-style />
    <n-loading-bar-provider>
      <n-message-provider placement="top">
        <n-notification-provider placement="bottom-right" :max="4">
          <n-dialog-provider>
            <provider-bridge />
            <router-view v-if="isStandalone" />
            <app-layout v-else />
          </n-dialog-provider>
        </n-notification-provider>
      </n-message-provider>
    </n-loading-bar-provider>
  </n-config-provider>
</template>
