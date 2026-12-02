<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  NAlert, NButton, NDynamicTags, NForm, NFormItem, NIcon, NInput, NInputNumber, NRadioButton, NRadioGroup, NSelect,
  NSkeleton, NSlider, NSpace, NSwitch, NTabPane, NTabs, NTag,
} from 'naive-ui'
import { Bulb, DeviceFloppy, Fingerprint, Folders, Globe, Robot, Template, Bug } from '@vicons/tabler'
import { api } from '@/api'
import type { PromptTemplate, Settings } from '@/types'
import { toastError, ui } from '@/ui'

const settings = ref<Settings | null>(null)
const models = ref<string[]>([])
const saving = ref(false)
const templates = ref<PromptTemplate[]>([])
const tplName = ref('summarize')
const tplContent = ref('')
const llmTest = ref<any>(null)
const proxyTest = ref<any>(null)
const fpTest = ref<Record<string, any>>({})
const testing = ref<string | null>(null)

const modelOptions = computed(() => models.value.map((m) => ({ label: m, value: m })))
const currentTpl = computed(() => templates.value.find((t) => t.name === tplName.value))
const intervalRange = computed({
  get: () => [settings.value?.fetch.domain_interval_min ?? 2, settings.value?.fetch.domain_interval_max ?? 5] as [number, number],
  set: (v: [number, number]) => {
    if (!settings.value) return
    settings.value.fetch.domain_interval_min = v[0]
    settings.value.fetch.domain_interval_max = v[1]
  },
})

async function load() {
  try {
    const [s, t] = await Promise.all([api.settings.get(), api.settings.prompts()])
    settings.value = s
    templates.value = t
    selectTpl(tplName.value)
    api.settings.models().then((m) => (models.value = m)).catch(() => {})
  } catch (e) {
    toastError(e, '加载设置失败')
  }
}

async function save() {
  if (!settings.value) return
  saving.value = true
  try {
    const { paths: _p, prompts: _t, ...body } = settings.value
    settings.value = await api.settings.update(body)
    ui.message?.success('设置已保存并生效')
  } catch (e) {
    toastError(e, '保存失败')
  } finally {
    saving.value = false
  }
}

function selectTpl(name: string) {
  tplName.value = name
  tplContent.value = templates.value.find((t) => t.name === name)?.content || ''
}

async function saveTpl(reset = false) {
  try {
    templates.value = await api.settings.setPrompt(tplName.value, reset ? null : tplContent.value)
    selectTpl(tplName.value)
    ui.message?.success(reset ? '已恢复默认模板' : '模板已保存')
  } catch (e) {
    toastError(e)
  }
}

async function runTest(kind: 'llm' | 'proxy' | 'http' | 'browser') {
  testing.value = kind
  try {
    await save()
    if (kind === 'llm') {
      llmTest.value = await api.settings.testLLM()
      if (llmTest.value.models?.length) models.value = llmTest.value.models
    } else if (kind === 'proxy') proxyTest.value = await api.settings.testProxy()
    else fpTest.value = { ...fpTest.value, [kind]: await api.settings.testFingerprint(kind) }
  } catch (e) {
    toastError(e)
  } finally {
    testing.value = null
  }
}

onMounted(load)
</script>

<template>
  <div class="kc-page">
    <div class="kc-page-header">
      <div>
        <h2>设置</h2>
        <p>修改后点击保存立即生效，无需重启服务</p>
      </div>
      <n-button type="primary" :loading="saving" :disabled="!settings" @click="save">
        <template #icon><n-icon :component="DeviceFloppy" /></template>保存设置
      </n-button>
    </div>

    <n-skeleton v-if="!settings" height="420px" :sharp="false" style="border-radius: 14px" />
    <div v-else class="kc-card settings-card">
      <n-tabs type="line" placement="left" animated class="tabs">
        <n-tab-pane name="llm">
          <template #tab><span class="tab-label"><n-icon :component="Bulb" /> 大模型</span></template>
          <n-form label-placement="left" label-width="128" :show-feedback="false" class="form">
            <n-form-item label="接口地址"><n-input v-model:value="settings.llm.base_url" placeholder="http://localhost:7863/v1" /></n-form-item>
            <n-form-item label="API Key"><n-input v-model:value="settings.llm.api_key" type="password" show-password-on="click" placeholder="未设置" /></n-form-item>
            <n-form-item label="总结模型"><n-select v-model:value="settings.models.summary" :options="modelOptions" filterable tag /></n-form-item>
            <n-form-item label="归类模型"><n-select v-model:value="settings.models.classify" :options="modelOptions" filterable tag /></n-form-item>
            <n-form-item label="采集 Agent 模型"><n-select v-model:value="settings.models.agent" :options="modelOptions" filterable tag /></n-form-item>
            <n-form-item label="提示词优化模型"><n-select v-model:value="settings.models.optimize" :options="modelOptions" filterable tag /></n-form-item>
            <n-form-item label="推理强度">
              <n-radio-group :value="settings.llm.reasoning_effort ?? ''" @update:value="(v: string) => (settings!.llm.reasoning_effort = v || null)">
                <n-radio-button value="">不设置</n-radio-button>
                <n-radio-button value="low">low</n-radio-button>
                <n-radio-button value="medium">medium</n-radio-button>
                <n-radio-button value="high">high</n-radio-button>
              </n-radio-group>
            </n-form-item>
            <n-form-item label="单次超时"><n-input-number v-model:value="settings.llm.timeout_seconds" :min="10" style="width: 180px"><template #suffix>秒</template></n-input-number></n-form-item>
            <n-form-item label="分段阈值">
              <n-input-number v-model:value="settings.llm.chunk_chars" :min="4000" :step="10000" style="width: 180px"><template #suffix>字符</template></n-input-number>
              <span class="kc-muted tip">原文超过该长度时先分段总结再合并</span>
            </n-form-item>
            <n-form-item label="连通性">
              <n-space vertical style="width: 100%">
                <n-button :loading="testing === 'llm'" @click="runTest('llm')">测试连接</n-button>
                <transition name="slide-up">
                  <n-alert v-if="llmTest" :type="llmTest.ok ? 'success' : 'error'" :title="llmTest.ok ? `连接成功 · ${llmTest.elapsed_ms} ms` : '连接失败'">
                    {{ llmTest.ok ? `模型回复：${llmTest.reply}；可用模型 ${llmTest.models.length} 个` : llmTest.error }}
                  </n-alert>
                </transition>
              </n-space>
            </n-form-item>
          </n-form>
        </n-tab-pane>

        <n-tab-pane name="proxy">
          <template #tab><span class="tab-label"><n-icon :component="Globe" /> 网络代理</span></template>
          <n-form label-placement="left" label-width="128" :show-feedback="false" class="form">
            <n-form-item label="代理模式">
              <n-radio-group v-model:value="settings.proxy.mode">
                <n-radio-button value="custom">自定义代理</n-radio-button>
                <n-radio-button value="system">系统环境变量</n-radio-button>
                <n-radio-button value="none">直连</n-radio-button>
              </n-radio-group>
            </n-form-item>
            <n-form-item v-if="settings.proxy.mode === 'custom'" label="代理地址"><n-input v-model:value="settings.proxy.url" placeholder="http://127.0.0.1:10808" class="kc-mono" /></n-form-item>
            <n-form-item label="直连名单">
              <n-space vertical style="width: 100%">
                <n-dynamic-tags v-model:value="settings.proxy.bypass" />
                <span class="kc-muted tip">支持通配符，如 *.cn、*.baidu.com；本机与内网地址始终直连</span>
              </n-space>
            </n-form-item>
            <n-form-item label="测试">
              <n-space vertical style="width: 100%">
                <n-button :loading="testing === 'proxy'" @click="runTest('proxy')">测试访问</n-button>
                <div v-if="proxyTest" class="test-list">
                  <div v-for="r in proxyTest.results" :key="r.url" class="test-row">
                    <n-tag :type="r.ok ? 'success' : 'error'" size="small" round :bordered="false">{{ r.ok ? r.status : '失败' }}</n-tag>
                    <b>{{ r.name }}</b>
                    <span class="kc-muted">{{ r.ok ? `${r.elapsed_ms} ms` : r.error }}</span>
                  </div>
                </div>
              </n-space>
            </n-form-item>
          </n-form>
        </n-tab-pane>

        <n-tab-pane name="fetch">
          <template #tab><span class="tab-label"><n-icon :component="Bug" /> 抓取</span></template>
          <n-form label-placement="left" label-width="128" :show-feedback="false" class="form">
            <n-form-item label="并发任务数"><n-input-number v-model:value="settings.fetch.concurrency" :min="1" :max="32" style="width: 140px" /></n-form-item>
            <n-form-item label="同域名间隔">
              <div style="width: 100%; max-width: 420px">
                <n-slider v-model:value="intervalRange" range :min="0" :max="15" :step="0.5" />
                <span class="kc-muted tip">{{ intervalRange[0] }} ~ {{ intervalRange[1] }} 秒随机，模拟人工浏览节奏</span>
              </div>
            </n-form-item>
            <n-form-item label="请求超时"><n-input-number v-model:value="settings.fetch.timeout_seconds" :min="5" style="width: 140px"><template #suffix>秒</template></n-input-number></n-form-item>
            <n-form-item label="Accept-Language"><n-input v-model:value="settings.fetch.accept_language" class="kc-mono" /></n-form-item>
            <n-form-item label="浏览器无头模式"><n-switch v-model:value="settings.fetch.browser_headless" /></n-form-item>
            <n-form-item label="允许人工验证窗口">
              <div style="display: flex; flex-direction: column; gap: 4px">
                <n-switch v-model:value="settings.fetch.manual_verify_enabled" />
                <span class="kc-muted tip" style="margin-left: 0">智能体先根据截图选图、点击或拖动验证。开启后，手动任务连续 3 轮失败或达到尝试上限才转人工窗口；定时任务会跳过。</span>
              </div>
            </n-form-item>
            <n-form-item v-if="settings.fetch.manual_verify_enabled" label="人工验证超时">
              <div style="display: flex; flex-direction: column; gap: 4px">
                <n-input-number v-model:value="settings.fetch.manual_verify_timeout_seconds" :min="30" :max="3600" style="width: 140px"><template #suffix>秒</template></n-input-number>
                <span class="kc-muted tip" style="margin-left: 0">完成验证后点击「继续抓取」，系统会保留浏览器会话 Cookie。</span>
              </div>
            </n-form-item>
            <n-form-item label="单篇图片上限"><n-input-number v-model:value="settings.fetch.max_images" :min="0" :max="2000" style="width: 140px" /></n-form-item>
            <n-form-item label="指纹自检">
              <n-space vertical style="width: 100%">
                <n-space>
                  <n-button :loading="testing === 'http'" @click="runTest('http')"><template #icon><n-icon :component="Fingerprint" /></template>HTTP（curl_cffi）</n-button>
                  <n-button :loading="testing === 'browser'" @click="runTest('browser')"><template #icon><n-icon :component="Fingerprint" /></template>浏览器（Camoufox）</n-button>
                </n-space>
                <div v-for="(r, k) in fpTest" :key="k" class="fp-card">
                  <div class="fp-title">{{ k === 'http' ? 'HTTP 指纹' : 'Camoufox 指纹' }}<n-tag v-if="!r.ok" type="error" size="tiny">失败</n-tag></div>
                  <template v-if="r.ok">
                    <div><span class="kc-muted">出口 IP</span><span class="kc-mono">{{ r.ip }}</span></div>
                    <div><span class="kc-muted">协议</span><span class="kc-mono">{{ r.http_version }}</span></div>
                    <div><span class="kc-muted">User-Agent</span><span class="kc-mono">{{ r.user_agent }}</span></div>
                    <div><span class="kc-muted">JA4</span><span class="kc-mono">{{ r.ja4 }}</span></div>
                    <div v-if="r.akamai_fingerprint"><span class="kc-muted">HTTP/2</span><span class="kc-mono">{{ r.akamai_fingerprint }}</span></div>
                  </template>
                  <div v-else class="kc-muted">{{ r.error }}</div>
                </div>
              </n-space>
            </n-form-item>
          </n-form>
        </n-tab-pane>

        <n-tab-pane name="agent">
          <template #tab><span class="tab-label"><n-icon :component="Robot" /> 采集智能体</span></template>
          <n-form label-placement="left" label-width="128" :show-feedback="false" class="form">
            <n-form-item label="默认来源/分页上限">
              <n-input-number v-model:value="settings.agent.max_sources" :min="1" :max="500" style="width: 140px" />
              <span class="kc-muted tip">单次任务允许抓取的最大来源或分页数量</span>
            </n-form-item>
            <n-form-item label="默认步数上限"><n-input-number v-model:value="settings.agent.max_steps" :min="3" :max="500" style="width: 140px" /></n-form-item>
          </n-form>
        </n-tab-pane>

        <n-tab-pane name="storage">
          <template #tab><span class="tab-label"><n-icon :component="Folders" /> 存储</span></template>
          <n-form label-placement="left" label-width="128" :show-feedback="false" class="form">
            <n-form-item label="知识库目录"><n-input :value="settings.paths.knowledge_root" readonly class="kc-mono" /></n-form-item>
            <n-form-item label="数据目录"><n-input :value="settings.paths.data_dir" readonly class="kc-mono" /></n-form-item>
            <n-form-item label="Git 自动提交">
              <n-space vertical>
                <n-switch v-model:value="settings.storage.git_auto_commit" />
                <n-alert type="warning" :show-icon="false" style="max-width: 560px">
                  开启后，每次写入 / 移动 / 回滚只会 <code>git add</code> 与 <code>git commit</code> 本次涉及的路径，不会提交你在仓库中的其他改动，也不会 push。
                </n-alert>
              </n-space>
            </n-form-item>
            <n-form-item label=""><span class="kc-muted tip">目录配置位于 backend/config.yaml，修改后需重启服务</span></n-form-item>
          </n-form>
        </n-tab-pane>

        <n-tab-pane name="templates">
          <template #tab><span class="tab-label"><n-icon :component="Template" /> 提示词模板</span></template>
          <div class="tpl">
            <div class="tpl-list">
              <div v-for="t in templates" :key="t.name" class="tpl-item" :class="{ active: t.name === tplName }" @click="selectTpl(t.name)">
                <span>{{ t.label }}</span>
                <n-tag v-if="t.overridden" size="tiny" type="primary" round :bordered="false">已自定义</n-tag>
              </div>
            </div>
            <div class="tpl-editor">
              <div class="kc-muted tip" style="margin-bottom: 8px">模板中的 <code v-pre>{{变量}}</code> 会在运行时替换，请保留。</div>
              <n-input v-model:value="tplContent" type="textarea" :autosize="{ minRows: 16, maxRows: 30 }" class="kc-mono" />
              <n-space justify="end" style="margin-top: 10px">
                <n-button :disabled="!currentTpl?.overridden" @click="saveTpl(true)">恢复默认</n-button>
                <n-button type="primary" @click="saveTpl(false)">保存模板</n-button>
              </n-space>
            </div>
          </div>
        </n-tab-pane>
      </n-tabs>
    </div>
  </div>
</template>

<style scoped>
.settings-card { padding: 12px 16px; min-height: calc(100vh - 134px); }
.tabs :deep(.n-tabs-nav) { min-width: 144px; }
.tab-label { display: inline-flex; align-items: center; gap: 8px; }
.form { display: flex; flex-direction: column; gap: 14px; padding: 4px 8px 4px 18px; max-width: 960px; }
.tip { font-size: 12px; margin-left: 10px; }
.test-list { display: flex; flex-direction: column; gap: 8px; }
.test-row { display: flex; gap: 10px; align-items: center; font-size: 13px; }
.fp-card { padding: 10px 12px; border-radius: 10px; background: var(--kc-surface-2); border: 1px solid var(--kc-border); font-size: 12.5px; display: flex; flex-direction: column; gap: 6px; max-width: 760px; }
.fp-card > div { display: grid; grid-template-columns: 90px 1fr; gap: 10px; word-break: break-all; }
.fp-title { font-weight: 600; display: flex !important; gap: 8px; align-items: center; }
.tpl { display: grid; grid-template-columns: 200px 1fr; gap: 14px; padding-left: 18px; }
.tpl-list { display: flex; flex-direction: column; gap: 4px; }
.tpl-item { display: flex; justify-content: space-between; align-items: center; padding: 9px 12px; border-radius: 10px; cursor: pointer; font-size: 13.5px; transition: background 0.2s; }
.tpl-item:hover { background: var(--kc-surface-2); }
.tpl-item.active { background: var(--kc-primary-soft); color: var(--kc-primary); font-weight: 550; }
code { font-family: var(--kc-mono); font-size: 12px; padding: 1px 5px; border-radius: 5px; background: rgba(128, 128, 140, 0.12); }
</style>
