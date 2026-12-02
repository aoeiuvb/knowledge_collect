import dayjs from 'dayjs'
import relativeTime from 'dayjs/plugin/relativeTime'
import 'dayjs/locale/zh-cn'
import type { RunStatus } from './types'

dayjs.extend(relativeTime)
dayjs.locale('zh-cn')

export function fromNow(ts?: string | null): string {
  return ts ? dayjs(ts).fromNow() : '—'
}

export function fmtTime(ts?: string | null, fmt = 'MM-DD HH:mm'): string {
  return ts ? dayjs(ts).format(fmt) : '—'
}

export function duration(a?: string | null, b?: string | null): string {
  if (!a) return '—'
  const ms = dayjs(b || undefined).diff(dayjs(a))
  if (ms < 1000) return `${ms}ms`
  const s = Math.round(ms / 1000)
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${s % 60}s`
}

export const STATUS_META: Record<RunStatus, { label: string; type: 'default' | 'info' | 'success' | 'warning' | 'error' | 'primary' }> = {
  queued: { label: '排队中', type: 'default' },
  running: { label: '运行中', type: 'primary' },
  success: { label: '成功', type: 'success' },
  unchanged: { label: '无变化', type: 'info' },
  failed: { label: '失败', type: 'error' },
  cancelled: { label: '已取消', type: 'warning' },
}

export const STAGE_LABELS: Record<string, string> = {
  queued: '排队中',
  fetch: '抓取页面',
  extract: '提取正文',
  assets: '下载图片',
  classify: '智能归类',
  summarize: '生成总结',
  research: '智能采集',
  synthesize: '综合总结',
  save: '写入知识库',
  done: '完成',
}

const URL_LINE = /^(https?:\/\/\S+|([\w-]+\.)+[a-z]{2,}(:\d+)?(\/\S*)?)$/i

export function detectInput(text: string): { kind: 'empty' | 'link' | 'prompt'; urls: string[] } {
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean)
  if (!lines.length) return { kind: 'empty', urls: [] }
  if (lines.every((l) => URL_LINE.test(l))) return { kind: 'link', urls: lines }
  return { kind: 'prompt', urls: [] }
}

export function hostOf(url?: string | null): string {
  if (!url) return ''
  try {
    return new URL(url).hostname
  } catch {
    return url
  }
}

export function fmtNumber(n: number): string {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + 'M'
  if (n >= 10_000) return (n / 1000).toFixed(1) + 'k'
  return String(n)
}
