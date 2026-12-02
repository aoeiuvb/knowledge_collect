export type RunStatus = 'queued' | 'running' | 'success' | 'unchanged' | 'failed' | 'cancelled'
export type FetchMode = 'auto' | 'http' | 'browser'
export type ProxyMode = 'auto' | 'proxy' | 'direct'

export interface Schedule {
  type: 'interval' | 'cron'
  minutes?: number | null
  expr?: string | null
}

export interface CollectTask {
  id: number
  name: string
  prompt: string
  optimized_prompt: string | null
  use_optimized: boolean
  max_sources: number
  max_steps: number
  fetch_mode: FetchMode
  proxy_mode: ProxyMode
  category_path: string | null
  schedule: Schedule | null
  schedule_text: string
  enabled: boolean
  last_status: RunStatus | null
  last_error: string | null
  last_run_at: string | null
  next_run_at: string | null
  document_id: number | null
  created_at: string
  updated_at: string
  run_id?: number
  created?: boolean
}

export interface Doc {
  id: number
  kind: 'task' | 'link' | 'prompt'
  title: string
  category_path: string
  dir_path: string
  source_url: string | null
  version: number
  tags: string[]
  engine: string | null
  excerpt: string | null
  content_hash: string
  created_at: string
  updated_at: string
}

export interface DocVersion {
  version: number
  note: string | null
  content_hash: string
  created_at: string
}

export interface DocDetail extends Doc {
  summary: string
  summary_file: string | null
  has_raw: boolean
  has_html: boolean
  files: string[]
  sources: { dir: string; name: string; url: string | null }[]
  abs_dir: string
  versions: DocVersion[]
  task_id: number | null
}

export interface RunEvent {
  seq?: number
  ts: string
  level: 'info' | 'warn' | 'error' | 'debug'
  stage: string
  message: string
}

export interface PendingVerification {
  id: string
  run_id: number | null
  url: string
  domain: string
  created_at: string
  timeout_seconds: number
  expires_at: string
  hint?: string | null
}

export interface Run {
  id: number
  target_type: 'task' | 'source' | 'prompt'
  target_id: number
  target_label: string | null
  trigger: 'manual' | 'schedule'
  force: boolean
  status: RunStatus
  stage: string | null
  progress: number
  document_id: number | null
  tokens: number
  error: string | null
  created_at: string
  started_at: string | null
  ended_at: string | null
  events?: RunEvent[]
}

export interface CategoryNode {
  name: string
  path: string
  children: CategoryNode[]
  doc_count: number
  total_docs: number
}

export interface Dashboard {
  stats: {
    documents: number
    tasks: number
    today_success: number
    today_failed: number
    today_unchanged: number
    today_tokens: number
  }
  active_runs: Run[]
  recent_runs: Run[]
  recent_documents: Doc[]
  upcoming: { target_type: string; target_id: number; label: string | null; next_run_at: string }[]
}

export interface Settings {
  llm: {
    base_url: string
    api_key: string
    has_api_key: boolean
    timeout_seconds: number
    retry_budget_seconds: number
    reasoning_effort: string | null
    temperature: number | null
    max_tokens: number | null
    chunk_chars: number
  }
  models: { summary: string; classify: string; agent: string; optimize: string }
  proxy: { mode: 'none' | 'system' | 'custom'; url: string; bypass: string[] }
  fetch: {
    concurrency: number
    domain_interval_min: number
    domain_interval_max: number
    timeout_seconds: number
    browser_headless: boolean
    browser_idle_seconds: number
    manual_verify_enabled: boolean
    manual_verify_timeout_seconds: number
    max_images: number
    accept_language: string
  }
  storage: { git_auto_commit: boolean }
  agent: { max_steps: number; max_sources: number }
  prompts: { overridden: string[] }
  paths: { knowledge_root: string; data_dir: string }
}

export interface PromptTemplate {
  name: string
  label: string
  content: string
  builtin: string
  overridden: boolean
}
