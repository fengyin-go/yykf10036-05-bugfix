<template>
  <section class="risk-panel" data-testid="risk-orders-panel">
    <header class="risk-panel-head">
      <div>
        <h3>环境风险办理单</h3>
        <p class="page-desc">
          同一区域的一次连续超限过程只登记一张办理单；重放观测会找回原单。复测与忽略原因从这里登记，
          监测清单与防控待办同步更新。
        </p>
      </div>
      <div class="page-actions">
        <label class="risk-filter">
          <span>区域</span>
          <input v-model="zoneFilter" data-testid="risk-filter-zone" placeholder="全部区域" />
        </label>
        <button class="btn" data-testid="risk-refresh" type="button" @click="reload">刷新办理单</button>
        <button class="btn primary" data-testid="risk-trigger" type="button" :disabled="loading" @click="trigger">
          触发 / 重放当前区域
        </button>
      </div>
    </header>

    <p v-if="notice" class="risk-notice" data-testid="risk-notice">{{ notice }}</p>
    <p v-if="error" class="error-text" data-testid="risk-error">{{ error }}</p>

    <table class="data-table">
      <thead>
        <tr>
          <th>办理单</th>
          <th>监测区域</th>
          <th>覆盖观测</th>
          <th>当前状态</th>
          <th>复测结论</th>
          <th>历史确认人</th>
          <th>责任人</th>
          <th>忽略原因</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="order in orders"
          :key="order.id"
          :data-testid="`risk-order-${order.id}`"
          :data-status="order.status"
          :data-actionable="order.可办理 ? 'true' : 'false'"
        >
          <td>{{ order.办理单号 }}</td>
          <td>{{ order.zone }}</td>
          <td>{{ formatIds(order.历史覆盖观测) }}</td>
          <td>{{ order.status }}</td>
          <td>{{ order.复测结论 }}</td>
          <td>{{ order.历史确认人 || '—' }}</td>
          <td>{{ order.责任人 || '—' }}</td>
          <td>{{ order.忽略原因 || '—' }}</td>
          <td class="row-actions">
            <button
              class="link"
              type="button"
              :data-testid="`risk-${order.id}-确认措施`"
              @click="submit(order, '确认措施', confirmValues(order), '确认措施')"
            >
              确认措施
            </button>
            <button
              class="link"
              type="button"
              :data-testid="`risk-${order.id}-登记复测`"
              @click="submit(order, '登记复测', retestValues(), '复测')"
            >
              登记复测
            </button>
            <button
              class="link"
              type="button"
              :data-testid="`risk-${order.id}-忽略波动`"
              @click="submit(order, '忽略波动', ignoreValues(), '忽略')"
            >
              登记忽略原因
            </button>
            <button
              class="link"
              type="button"
              :data-testid="`risk-${order.id}-解除风险`"
              @click="submit(order, '解除风险', {}, '解除风险')"
            >
              解除风险
            </button>
          </td>
        </tr>
        <tr v-if="!orders.length">
          <td colspan="9" class="empty-state">当前没有环境风险办理单</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'

import { listRiskOrders, runAction, triggerEnvironmentRisk } from '@/api/backend-service'
import type { RiskOrder } from '@/data/types'

const props = defineProps<{ zone?: string }>()
const emit = defineEmits<{ (event: 'updated'): void }>()

const orders = ref<RiskOrder[]>([])
const zoneFilter = ref(props.zone ?? '')
const notice = ref('')
const error = ref('')
const loading = ref(false)

watch(
  () => props.zone,
  (zone) => {
    if (zone) zoneFilter.value = zone
  },
)

function formatIds(ids: number[] | undefined): string {
  if (!ids || !ids.length) return '—'
  return ids.map((id) => `#${id}`).join('、')
}

function retestValues(): Record<string, string> {
  return {
    '温度': window.prompt('复测温度（°C）', '21') ?? '',
    '湿度': window.prompt('复测湿度（%）', '55') ?? '',
    '监测日期': window.prompt('复测日期（YYYY-MM-DD）', new Date().toISOString().slice(0, 10)) ?? '',
    '操作人': window.prompt('复测人', '值班员') ?? '',
  }
}

function ignoreValues(): Record<string, string> {
  return {
    '忽略原因': window.prompt('请填写忽略原因', '开门作业瞬时波动') ?? '',
    '操作人': window.prompt('登记人', '值班员') ?? '',
  }
}

function confirmValues(order: RiskOrder): Record<string, string> {
  return {
    '防控措施': window.prompt('防控措施', order.防控措施 || '调整温湿度至正常范围') ?? '',
    '确认人': window.prompt('确认人', '值班员') ?? '',
  }
}

async function submit(
  order: RiskOrder,
  action: string,
  values: Record<string, string>,
  label: string,
) {
  error.value = ''
  notice.value = ''
  if (action === '忽略波动' && !values['忽略原因']) {
    error.value = '请填写忽略原因'
    return
  }
  if (action === '登记复测' && (!values['湿度'] || !values['监测日期'])) {
    error.value = '请填写完整的复测湿度和日期'
    return
  }
  try {
    const result = await runAction('risk_control', order.id, action, values)
    if (!result.ok) {
      error.value = result.message
      return
    }
    notice.value = result.message || `${label}已登记`
    await reload()
    emit('updated')
  } catch (err) {
    error.value = err instanceof Error ? err.message : '办理动作失败'
  }
}

async function trigger() {
  error.value = ''
  notice.value = ''
  loading.value = true
  try {
    const result = await triggerEnvironmentRisk({
      zone: zoneFilter.value || undefined,
    })
    const ids = result.risk_ids.map((id) => `#${id}`).join('、') || '无'
    notice.value = result.created
      ? `已登记新的环境风险办理单：${ids}`
      : `已找回既有办理单：${ids}（未重复登记）`
    await reload()
    emit('updated')
  } catch (err) {
    error.value = err instanceof Error ? err.message : '触发失败'
  } finally {
    loading.value = false
  }
}

async function reload() {
  error.value = ''
  try {
    const payload = await listRiskOrders({ zone: zoneFilter.value || undefined })
    orders.value = payload.items
  } catch (err) {
    error.value = err instanceof Error ? err.message : '办理单读取失败'
  }
}

// 父页面登记/办理后调用，保证监测清单与办理单同时刷新，回显不错位。
defineExpose({ reload })

reload()
</script>

<style scoped>
.risk-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 14px;
  margin-bottom: 16px;
}
.risk-panel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 8px;
}
.risk-panel-head h3 { margin: 0; font-size: 15px; }
.risk-filter span { display: block; font-size: 12px; color: var(--muted); }
.risk-filter input { padding: 6px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.risk-notice { color: #1a7f37; font-size: 13px; margin: 6px 0; }
</style>
