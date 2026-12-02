import type {
  CategoryNode, CollectTask, Dashboard, Doc, DocDetail, FetchMode, PendingVerification, PromptTemplate, ProxyMode, Run, Schedule, Settings,
} from './types'

export class ApiError extends Error {}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch('/api' + url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const data = await res.json()
      detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail ?? data)
    } catch {
      /* ignore */
    }
    throw new ApiError(detail || `HTTP ${res.status}`)
  }
  const ct = res.headers.get('content-type') || ''
  return (ct.includes('application/json') ? res.json() : res.text()) as Promise<T>
}

const get = <T>(url: string) => request<T>('GET', url)
const post = <T>(url: string, body?: unknown) => request<T>('POST', url, body ?? {})
const patch = <T>(url: string, body: unknown) => request<T>('PATCH', url, body)
const put = <T>(url: string, body: unknown) => request<T>('PUT', url, body)
const del = <T>(url: string) => request<T>('DELETE', url)

function qs(params: Record<string, unknown>): string {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') p.set(k, String(v))
  }
  const s = p.toString()
  return s ? `?${s}` : ''
}

export interface TaskBatchInput {
  input: string
  max_sources?: number
  max_steps?: number
  fetch_mode?: FetchMode
  proxy_mode?: ProxyMode
  category_path?: string | null
  schedule?: Schedule | null
  enabled?: boolean
  run_now?: boolean
}

export const api = {
  dashboard: () => get<Dashboard>('/dashboard'),
  quickCollect: (input: string) => post<{ kind: 'task'; items: CollectTask[] }>('/collect/quick', { input }),

  tasks: {
    list: () => get<CollectTask[]>('/tasks'),
    get: (id: number) => get<CollectTask>(`/tasks/${id}`),
    create: (body: Partial<CollectTask> & { run_now?: boolean }) => post<CollectTask>('/tasks', body),
    createBatch: (body: TaskBatchInput) => post<CollectTask[]>('/tasks/batch', body),
    update: (id: number, body: Partial<CollectTask>) => patch<CollectTask>(`/tasks/${id}`, body),
    remove: (id: number) => del(`/tasks/${id}`),
    run: (id: number, force = false) => post<Run>(`/tasks/${id}/run${qs({ force })}`),
  },

  documents: {
    list: (params: { q?: string; category?: string; tag?: string; kind?: string; limit?: number } = {}) =>
      get<{ total: number; items: Doc[] }>(`/documents${qs(params)}`),
    get: (id: number) => get<DocDetail>(`/documents/${id}`),
    text: (id: number, path: string) => get<string>(`/documents/${id}/text${qs({ path })}`),
    move: (id: number, category_path: string, title?: string) => post<Doc>(`/documents/${id}/move`, { category_path, title }),
    tags: (id: number, tags: string[]) => put<Doc>(`/documents/${id}/tags`, { tags }),
    remove: (id: number, deleteFiles: boolean) => del(`/documents/${id}${qs({ delete_files: deleteFiles })}`),
    diff: (id: number, a: number, b: number, file: string) =>
      get<{ diff: string; a_text: string; b_text: string }>(`/documents/${id}/diff${qs({ a, b, file })}`),
    rollback: (id: number, version: number) => post<DocDetail>(`/documents/${id}/rollback${qs({ version })}`),
  },

  categories: () => get<CategoryNode[]>('/categories/tree'),
  tags: () => get<{ tag: string; count: number }[]>('/tags'),

  runs: {
    list: (params: { status?: string; target_type?: string; target_id?: number; limit?: number; offset?: number } = {}) =>
      get<{ total: number; items: Run[] }>(`/runs${qs(params)}`),
    get: (id: number) => get<Run>(`/runs/${id}`),
    cancel: (id: number) => post<{ ok: boolean }>(`/runs/${id}/cancel`),
    clear: () => del<{ deleted: number }>('/runs'),
  },

  verifications: {
    list: () => get<PendingVerification[]>('/verifications'),
    confirm: (id: string) => post<{ ok: boolean }>(`/verifications/${id}/confirm`),
    cancel: (id: string) => post<{ ok: boolean }>(`/verifications/${id}/cancel`),
  },

  settings: {
    get: () => get<Settings>('/settings'),
    update: (body: unknown) => put<Settings>('/settings', body),
    models: () => get<string[]>('/settings/models'),
    prompts: () => get<PromptTemplate[]>('/settings/prompts'),
    setPrompt: (name: string, content: string | null) => put<PromptTemplate[]>(`/settings/prompts/${name}`, { content }),
    testLLM: () => post<any>('/settings/test/llm'),
    testProxy: () => post<any>('/settings/test/proxy'),
    testFingerprint: (engine: 'http' | 'browser') => post<any>(`/settings/test/fingerprint${qs({ engine })}`),
  },
}

export function fileUrl(docId: number, path: string): string {
  return `/api/documents/${docId}/file?path=${encodeURIComponent(path)}`
}

/** 以 fetch 方式消费 POST 型 SSE 流（EventSource 只支持 GET）。 */
export async function streamSSE(
  url: string,
  body: unknown,
  onEvent: (event: string, data: any) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch('/api' + url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) throw new ApiError(`HTTP ${res.status}`)
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    let idx
    while ((idx = buffer.indexOf('\n\n')) !== -1) {
      const block = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)
      let event = 'message'
      const dataLines: string[] = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
      }
      if (!dataLines.length) continue
      try {
        onEvent(event, JSON.parse(dataLines.join('\n')))
      } catch {
        onEvent(event, dataLines.join('\n'))
      }
    }
  }
}
