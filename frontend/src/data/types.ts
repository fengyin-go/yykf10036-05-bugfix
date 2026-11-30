/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  /** 环境监测：这条观测归入的环境风险办理单与复测结论 */
  关联办理单?: number | string
  环境风险办理单?: number | string
  复测结论?: string
  忽略原因?: string
  [field: string]: string | number | boolean | number[] | undefined
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

/** 环境风险办理单快照：后端按「监测区域 + 连续超限过程」生成。 */
export type RiskOrder = {
  id: number
  risk_id: number
  zone: string
  办理单号: string
  status: string
  防控状态: string
  覆盖观测: number[]
  历史覆盖观测: number[]
  复测结论: string
  历史确认人: string
  最后确认人: string
  责任人: string
  防控措施: string
  忽略原因: string
  可办理: boolean
  确认记录: { 动作?: string; 确认人?: string; 防控措施?: string; 时间?: string }[]
  [key: string]: unknown
}

export type RiskOrderList = {
  items: RiskOrder[]
  total: number
}

export type RiskTriggerResult = {
  triggered: boolean
  created: boolean
  reused: boolean
  anomaly_count: number
  new_risk_id: number | null
  risk_id: number | null
  risk_ids: number[]
  created_risk_ids: number[]
  reused_risk_ids: number[]
  orders: RiskOrder[]
  zones: string[]
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
