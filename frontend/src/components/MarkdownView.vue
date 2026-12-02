<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import anchor from 'markdown-it-anchor'
import hljs from 'highlight.js/lib/common'
import { fileUrl } from '@/api'

const props = defineProps<{ content: string; docId?: number; baseDir?: string }>()
const emit = defineEmits<{ navigate: [path: string]; headings: [items: { id: string; text: string; level: number }[]] }>()

function slugify(s: string) {
  return 'h-' + encodeURIComponent(s.trim().toLowerCase().replace(/\s+/g, '-')).replace(/%/g, '').slice(0, 60)
}

const md: MarkdownIt = new MarkdownIt({
  html: false,
  linkify: true,
  typographer: false,
  highlight(code: string, lang: string): string {
    const language = lang && hljs.getLanguage(lang) ? lang : ''
    const html = language ? hljs.highlight(code, { language, ignoreIllegals: true }).value : md.utils.escapeHtml(code)
    return `<pre class="hljs"><span class="code-lang">${language || lang || ''}</span><code>${html}</code></pre>`
  },
}).use(anchor, { slugify, level: [1, 2, 3] })

function joinPath(base: string, rel: string): string {
  const parts = (base ? base.split('/') : []).concat(rel.split('/'))
  const out: string[] = []
  for (const p of parts) {
    if (!p || p === '.') continue
    if (p === '..') out.pop()
    else out.push(p)
  }
  return out.join('/')
}

const isRelative = (src: string) => !/^([a-z]+:|\/\/|#|\/)/i.test(src)

const defaultImage = md.renderer.rules.image!
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const token = tokens[idx]
  const src = token.attrGet('src') || ''
  if (props.docId && isRelative(src)) token.attrSet('src', fileUrl(props.docId, joinPath(props.baseDir || '', decodeURIComponent(src))))
  token.attrSet('loading', 'lazy')
  return defaultImage(tokens, idx, options, env, self)
}

const defaultLinkOpen = md.renderer.rules.link_open || ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options))
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  const token = tokens[idx]
  const href = token.attrGet('href') || ''
  if (isRelative(href)) {
    token.attrSet('data-rel', joinPath(props.baseDir || '', decodeURIComponent(href)))
    token.attrSet('href', '#')
  } else if (!href.startsWith('#')) {
    token.attrSet('target', '_blank')
    token.attrSet('rel', 'noopener noreferrer')
  }
  return defaultLinkOpen(tokens, idx, options, env, self)
}

const html = computed(() => md.render(props.content || ''))
const root = ref<HTMLElement>()

watch(html, async () => {
  await nextTick()
  const items = Array.from(root.value?.querySelectorAll('h2, h3') || []).map((el) => ({
    id: el.id, text: (el.textContent || '').trim(), level: Number(el.tagName[1]),
  }))
  emit('headings', items)
}, { immediate: true })

function onClick(e: MouseEvent) {
  const a = (e.target as HTMLElement).closest('a') as HTMLAnchorElement | null
  if (a?.dataset.rel) {
    e.preventDefault()
    emit('navigate', a.dataset.rel)
  }
}
</script>

<template>
  <article ref="root" class="markdown-body" @click="onClick" v-html="html" />
</template>

<style>
.markdown-body { font-size: 15px; line-height: 1.8; color: var(--kc-text); word-wrap: break-word; }
.markdown-body > :first-child { margin-top: 0; }
.markdown-body h1, .markdown-body h2, .markdown-body h3, .markdown-body h4 { line-height: 1.4; font-weight: 650; margin: 1.6em 0 0.6em; scroll-margin-top: 16px; }
.markdown-body h1 { font-size: 1.7em; letter-spacing: -0.01em; }
.markdown-body h2 { font-size: 1.32em; padding-bottom: 0.3em; border-bottom: 1px solid var(--kc-border); }
.markdown-body h3 { font-size: 1.12em; }
.markdown-body p { margin: 0.7em 0; }
.markdown-body a { color: var(--kc-primary); }
.markdown-body ul, .markdown-body ol { padding-left: 1.5em; margin: 0.6em 0; }
.markdown-body li { margin: 0.25em 0; }
.markdown-body li::marker { color: var(--kc-text-3); }
.markdown-body strong { font-weight: 650; }
.markdown-body blockquote {
  margin: 1em 0; padding: 0.4em 1em; border-left: 3px solid var(--kc-primary); background: var(--kc-primary-soft);
  border-radius: 0 10px 10px 0; color: var(--kc-text-2);
}
.markdown-body blockquote p { margin: 0.3em 0; }
.markdown-body code { font-family: var(--kc-mono); font-size: 0.88em; padding: 0.15em 0.4em; border-radius: 6px; background: rgba(128, 128, 140, 0.12); }
.markdown-body pre.hljs { position: relative; padding: 16px 18px; border-radius: 12px; overflow: auto; background: #f6f8fa; border: 1px solid var(--kc-border); font-size: 13px; line-height: 1.6; }
.markdown-body pre.hljs code { background: none; padding: 0; font-size: inherit; }
.markdown-body pre .code-lang { position: absolute; right: 12px; top: 8px; font-size: 11px; color: var(--kc-text-3); text-transform: uppercase; letter-spacing: 0.05em; }
.markdown-body img { max-width: 100%; border-radius: 10px; border: 1px solid var(--kc-border); display: block; margin: 12px auto; }
.markdown-body table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 0.94em; display: block; overflow: auto; }
.markdown-body th, .markdown-body td { border: 1px solid var(--kc-border); padding: 8px 12px; text-align: left; }
.markdown-body th { background: var(--kc-surface-2); font-weight: 600; }
.markdown-body hr { border: none; border-top: 1px solid var(--kc-border); margin: 2em 0; }
.markdown-body .header-anchor { display: none; }

/* highlight.js 亮色 */
.hljs-keyword, .hljs-selector-tag, .hljs-built_in { color: #8250df; }
.hljs-string, .hljs-attr, .hljs-template-variable { color: #0a3069; }
.hljs-comment, .hljs-quote { color: #6e7781; font-style: italic; }
.hljs-number, .hljs-literal { color: #0550ae; }
.hljs-title, .hljs-section, .hljs-function .hljs-title { color: #6639ba; }
.hljs-type, .hljs-class .hljs-title { color: #953800; }
.hljs-meta, .hljs-variable { color: #cf222e; }
/* 暗色 */
html.dark .markdown-body pre.hljs { background: #11141c; }
html.dark .hljs { color: #c9d1d9; }
html.dark .hljs-keyword, html.dark .hljs-selector-tag, html.dark .hljs-built_in { color: #d2a8ff; }
html.dark .hljs-string, html.dark .hljs-attr { color: #a5d6ff; }
html.dark .hljs-comment { color: #8b949e; }
html.dark .hljs-number, html.dark .hljs-literal { color: #79c0ff; }
html.dark .hljs-title, html.dark .hljs-section { color: #d2a8ff; }
html.dark .hljs-type { color: #ffa657; }
html.dark .hljs-meta, html.dark .hljs-variable { color: #ff7b72; }
</style>
