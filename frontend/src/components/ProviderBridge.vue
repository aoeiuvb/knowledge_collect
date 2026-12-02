<script setup lang="ts">
import { useDialog, useLoadingBar, useMessage, useNotification } from 'naive-ui'
import { useRouter } from 'vue-router'
import { ui } from '@/ui'

ui.message = useMessage()
ui.notification = useNotification()
ui.dialog = useDialog()

const loadingBar = useLoadingBar()
const router = useRouter()
router.beforeEach(() => { loadingBar.start() })
router.afterEach(() => { loadingBar.finish() })
router.onError(() => { loadingBar.error() })
</script>

<template><span style="display: none" /></template>
