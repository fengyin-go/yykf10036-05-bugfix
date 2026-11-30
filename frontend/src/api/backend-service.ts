import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  EntryRow,
  OverviewResult,
  PageResult,
  RiskOrderList,
  RiskTriggerResult,
} from '@/data/types'

export { moduleMeta }

function queryString(filters: Record<string, string> = {}): string {
  const params = new URLSearchParams()
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined && value !== null && String(value).trim() !== '') {
      params.set(key, String(value))
    }
  })
  return params.toString()
}

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = queryString(filters)
  const response = await request(`/api/${key}${query ? `?${query}` : ''}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult & { entry?: EntryRow }> {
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
  values: Record<string, string> = {},
): Promise<ActionResult & { entry?: EntryRow }> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = queryString(filters)
  const response = await request(`/api/${key}/export${query ? `?${query}` : ''}`)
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

/** 环境风险办理单清单：监测页面据此回查复核结论与历史确认人。 */
export async function listRiskOrders(
  params: { zone?: string; status?: string; actionable?: boolean } = {},
): Promise<RiskOrderList> {
  const search = new URLSearchParams()
  if (params.zone) search.set('zone', params.zone)
  if (params.status) search.set('status', params.status)
  if (params.actionable) search.set('actionable', 'true')
  const suffix = search.toString()
  const response = await request(`/api/cross/risk-orders${suffix ? `?${suffix}` : ''}`)
  if (!response.ok) throw new Error('环境风险办理单读取失败')
  return await response.json()
}

/** 触发（或重放）环境风险：同一批观测重复提交只返回已登记的那张单。 */
export async function triggerEnvironmentRisk(payload: {
  zone?: string
  observation_ids?: number[]
}): Promise<RiskTriggerResult> {
  const response = await request('/api/cross/env-to-risk', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (!response.ok) throw new Error('环境风险触发失败')
  return await response.json()
}
