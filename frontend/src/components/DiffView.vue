<script setup lang="ts">
import { computed } from 'vue'
import { html as diffHtml } from 'diff2html'
import 'diff2html/bundles/css/diff2html.min.css'

const props = defineProps<{ diff: string; mode?: 'side-by-side' | 'line-by-line' }>()

const rendered = computed(() =>
  props.diff.trim()
    ? diffHtml(props.diff, { drawFileList: false, outputFormat: props.mode || 'side-by-side', matching: 'lines', diffStyle: 'word' })
    : '',
)
</script>

<template>
  <div v-if="rendered" class="diff-view" v-html="rendered" />
  <div v-else class="kc-muted diff-empty">两个版本内容一致</div>
</template>

<style>
.diff-view { font-size: 12.5px; }
.diff-view .d2h-wrapper { border-radius: 12px; overflow: hidden; }
.diff-view .d2h-file-wrapper { border-color: var(--kc-border); border-radius: 12px; margin: 0; }
.diff-view .d2h-file-header { display: none; }
/* 长段落 Markdown 需要自动换行：行号改为普通表格单元格，表格固定布局 */
.diff-view .d2h-file-side-diff { overflow-x: hidden; }
.diff-view .d2h-diff-table { table-layout: fixed; width: 100%; }
.diff-view .d2h-code-side-linenumber, .diff-view .d2h-code-linenumber {
  position: static; display: table-cell; vertical-align: top; padding: 0 6px; text-align: right;
}
.diff-view .d2h-code-side-linenumber { width: 3.2em; }
.diff-view .d2h-code-linenumber { width: 6.4em; }
.diff-view .d2h-code-linenumber .line-num1, .diff-view .d2h-code-linenumber .line-num2 { width: 2.6em; display: inline-block; }
.diff-view .d2h-code-side-line, .diff-view .d2h-code-line { padding: 0 10px; width: auto; display: block; white-space: normal; line-height: 1.6; }
.diff-view .d2h-code-line-prefix { display: inline; white-space: pre; }
.diff-view .d2h-code-line-ctn { display: inline; white-space: pre-wrap; word-break: break-word; }
.diff-view .d2h-code-side-emptyplaceholder, .diff-view .d2h-emptyplaceholder { min-height: 1.6em; }
html.dark .diff-view .d2h-file-wrapper, html.dark .diff-view .d2h-file-side-diff, html.dark .diff-view .d2h-code-side-linenumber,
html.dark .diff-view .d2h-code-linenumber, html.dark .diff-view .d2h-diff-table { background: #161922; color: #c9d1d9; border-color: #262a36; }
html.dark .diff-view .d2h-del { background: rgba(248, 81, 73, 0.15); border-color: rgba(248, 81, 73, 0.3); }
html.dark .diff-view .d2h-ins { background: rgba(46, 160, 67, 0.15); border-color: rgba(46, 160, 67, 0.3); }
html.dark .diff-view .d2h-info { background: #1a1d27; color: #8b949e; border-color: #262a36; }
html.dark .diff-view del { background: rgba(248, 81, 73, 0.4); }
html.dark .diff-view ins { background: rgba(46, 160, 67, 0.4); }
html.dark .diff-view .d2h-emptyplaceholder, html.dark .diff-view .d2h-code-side-emptyplaceholder { background: #1a1d27; border-color: #262a36; }
.diff-empty { padding: 40px; text-align: center; }
</style>
