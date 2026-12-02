import type { DialogApiInjection } from 'naive-ui/es/dialog/src/DialogProvider'
import type { MessageApiInjection } from 'naive-ui/es/message/src/MessageProvider'
import type { NotificationApiInjection } from 'naive-ui/es/notification/src/NotificationProvider'

/** 由 ProviderBridge 注入，供 store/工具函数在组件外使用 Naive UI 的反馈组件。 */
export const ui: {
  message: MessageApiInjection | null
  notification: NotificationApiInjection | null
  dialog: DialogApiInjection | null
} = { message: null, notification: null, dialog: null }

export function toastError(err: unknown, prefix = '') {
  const msg = err instanceof Error ? err.message : String(err)
  ui.message?.error(prefix ? `${prefix}：${msg}` : msg, { duration: 5000 })
}

export function confirm(title: string, content: string, positiveText = '确定', type: 'warning' | 'error' | 'info' = 'warning'): Promise<boolean> {
  return new Promise((resolve) => {
    if (!ui.dialog) return resolve(window.confirm(content))
    ui.dialog[type]({
      title,
      content,
      positiveText,
      negativeText: '取消',
      onPositiveClick: () => resolve(true),
      onNegativeClick: () => resolve(false),
      onClose: () => resolve(false),
      onMaskClick: () => resolve(false),
    })
  })
}
