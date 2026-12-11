import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

/** 跨模块业务 API */
export async function fetchBusinessApi(endpoint: string): Promise<Record<string, unknown>> {
  const response = await request(`/api/business/${endpoint}`)
  if (!response.ok) throw new Error('跨模块数据加载失败')
  return response.json()
}

/** 跨模块路由映射：当前页面关联哪些跨模块接口 */
export const CROSS_MODULE_MAP: Record<string, Array<{ label: string; endpoint: string }>> = {
  field: [
    { label: '土壤检测匹配', endpoint: 'field-soil' },
    { label: '灌溉水源匹配', endpoint: 'field-water' },
  ],
  seed: [
    { label: '种植计划关联', endpoint: 'seed-seaplan' },
  ],
  fertilize: [
    { label: '肥力质检建议', endpoint: 'fertilize-quality' },
  ],
  pesticide: [
    { label: '药残检测建议', endpoint: 'pesticide-quality' },
  ],
  harvest: [
    { label: '仓储入库建议', endpoint: 'harvest-storage' },
  ],
  drying: [
    { label: '水分质检建议', endpoint: 'drying-quality' },
  ],
  task: [
    { label: '农机调配匹配', endpoint: 'task-machine' },
  ],
  change: [
    { label: '计划阻塞检查', endpoint: 'change-hold-plan' },
  ],
  progress: [
    { label: '全模块看板', endpoint: 'progress-dashboard' },
  ],
  handover: [
    { label: '未完成项冻结', endpoint: 'handover-freeze' },
    { label: '计划阻塞检查', endpoint: 'change-hold-plan' },
  ],
  seasonplan: [
    { label: '计划阻塞检查', endpoint: 'change-hold-plan' },
    { label: '全模块看板', endpoint: 'progress-dashboard' },
  ],
}

// ---- 抽样交割 / 样品受理 / 实验室待办 ----

export type SamplingTodo = {
  id: number
  样袋编号: string
  检测项目: string
  状态: string
  决定?: string
  续办人?: string
  标签状态?: string
  实收?: boolean
  已启测?: boolean
  药剂批号?: string
  阻塞原因?: string[]
  调整?: Record<string, unknown>[]
  报告?: Record<string, unknown>
  [key: string]: unknown
}

export type SamplingReceipt = {
  凭证编号: string
  接收时间: string
  行: Record<string, unknown>[]
  [key: string]: unknown
}

export type SamplingBagView = {
  ok: boolean
  样袋编号: string
  实收: Record<string, unknown> | null
  入账次数: number
  实收凭证: string[]
  凭证: SamplingReceipt[]
  原施药田块: string
  施药记录: Record<string, unknown> | null
  检测项目: string[]
  待办: SamplingTodo[]
  有效待办: SamplingTodo[]
  报告: Record<string, unknown>[]
  经手: Record<string, unknown>[]
  文件: Record<string, unknown>[]
  最新文件: Record<string, unknown>[]
}

export type SamplingActionResult = {
  ok: boolean
  message: string
  [key: string]: unknown
}

async function samplingRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `接口返回 ${response.status}`)
  }
  return (await response.json()) as T
}

export function listSamplingDocuments(): Promise<{ items: Record<string, unknown>[]; total: number }> {
  return samplingRequest('/api/sampling/documents')
}

export function listSamplingBags(): Promise<{ items: Record<string, unknown>[]; total: number }> {
  return samplingRequest('/api/sampling/bags')
}

export function getSamplingBag(bag: string): Promise<SamplingBagView> {
  return samplingRequest(`/api/sampling/bags/${encodeURIComponent(bag)}`)
}

export function importSamplingHandover(payload: {
  content?: string
  rows?: Record<string, unknown>[]
  actor?: string
  remark?: string
  continue_owner?: string
}): Promise<SamplingActionResult> {
  return samplingRequest('/api/sampling/handover/import', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function acceptSampleReceipt(payload: Record<string, unknown>): Promise<SamplingActionResult> {
  return samplingRequest('/api/sampling/receipts', {
    method: 'POST',
    body: JSON.stringify({ values: payload }),
  })
}

export function updateSampleLabel(bag: string, label: string, actor?: string): Promise<SamplingActionResult> {
  return samplingRequest(`/api/sampling/bags/${encodeURIComponent(bag)}/label`, {
    method: 'POST',
    body: JSON.stringify({ values: { 标签状态: label, 经办人: actor } }),
  })
}

export function listLabTodos(params: { bag?: string; effective_only?: boolean } = {}): Promise<{
  items: SamplingTodo[]
  total: number
}> {
  const query = new URLSearchParams()
  if (params.bag) query.set('bag', params.bag)
  if (params.effective_only) query.set('effective_only', 'true')
  return samplingRequest(`/api/sampling/todos?${query}`)
}

export function startLabTodo(id: number, actor?: string, receiptNo?: string): Promise<SamplingActionResult> {
  return samplingRequest(`/api/sampling/todos/${id}/start`, {
    method: 'POST',
    body: JSON.stringify({ values: { 经办人: actor, 凭证编号: receiptNo } }),
  })
}

export function reportLabTodo(
  id: number,
  payload: { 检测项目?: string; 药剂批号?: string; 结论?: string; 经办人?: string } = {},
): Promise<SamplingActionResult> {
  return samplingRequest(`/api/sampling/todos/${id}/report`, {
    method: 'POST',
    body: JSON.stringify({ values: payload }),
  })
}

export function invalidateLabTodo(id: number, reason: string, actor?: string): Promise<SamplingActionResult> {
  return samplingRequest(`/api/sampling/todos/${id}/invalidate`, {
    method: 'POST',
    body: JSON.stringify({ values: { 原因: reason, 经办人: actor } }),
  })
}

export async function downloadSamplingHandover(params: {
  bag?: string
  document_no?: string
  pesticide_id?: number
}): Promise<void> {
  const query = new URLSearchParams()
  if (params.bag) query.set('bag', params.bag)
  if (params.document_no) query.set('document_no', params.document_no)
  if (params.pesticide_id !== undefined) query.set('pesticide_id', String(params.pesticide_id))
  const response = await request(`/api/sampling/handover/export?${query}`)
  if (!response.ok) throw new Error('抽样交割文件导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = params.bag ? `sampling-${params.bag}.csv` : 'sampling-handover.csv'
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}
