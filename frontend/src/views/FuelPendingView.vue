<template>
  <section class="page" data-module="fuel_pending">
    <header class="page-head">
      <div>
        <h2>停用船舶补给待核</h2>
        <p class="page-desc">
          船舶撤回登记后，补给站按船核对还未出库的预约和已到岸待签的油车；原船停用时改配给同港合格船，并交接补给保留单。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="refresh-pending" type="button" @click="reload">
          刷新待核
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">停用船舶</span>
        <strong class="stat-value">{{ summary.deactivated_vessel_count }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">未出库预约</span>
        <strong class="stat-value">{{ summary.unshipped_count }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已到岸待签</span>
        <strong class="stat-value">{{ summary.arrived_pending_count }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待交接保留单</span>
        <strong class="stat-value">{{ summary.handover_pending_count }}</strong>
      </article>
    </div>

    <p v-if="errorMessage" class="error-text" data-testid="pending-error">{{ errorMessage }}</p>
    <p v-if="successMessage" class="success-text" data-testid="pending-success">{{ successMessage }}</p>

    <article v-for="card in vessels" :key="card.vessel_id" class="vessel-card" :data-testid="`vessel-${card.vessel_id}`">
      <header class="vessel-head">
        <div>
          <strong>{{ card.vessel_name }}</strong>
          <span class="badge">{{ card.vessel_status }}</span>
          <span class="hint">{{ card.eligible ? '仍可正常取用' : '已停用，不能确认新的补给' }}</span>
        </div>
      </header>

      <div class="grade-row">
        <span class="hint">未出库油品：</span>
        <span v-for="item in card.unshipped_by_grade" :key="`u-${item.grade}`" class="pill">
          {{ item.grade }} {{ item.quantity }} 升 / {{ item.reservation_count }} 单
        </span>
        <span v-if="!card.unshipped_by_grade.length" class="hint">无</span>
      </div>
      <div class="grade-row">
        <span class="hint">已到岸待签：</span>
        <span v-for="item in card.arrived_by_grade" :key="`a-${item.grade}`" class="pill warn">
          {{ item.grade }} {{ item.quantity }} 升 / {{ item.outbound_count }} 车
        </span>
        <span v-if="!card.arrived_by_grade.length" class="hint">无</span>
      </div>

      <h4>补给保留单</h4>
      <table class="data-table">
        <thead>
          <tr>
            <th>保留单号</th><th>油品</th><th>数量(升)</th><th>预约时段</th>
            <th>状态</th><th>出库状态</th><th>接收船</th><th>可执行动作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in card.reservations" :key="`r-${row.id}`" :data-testid="`reservation-${row.reservation_no}`">
            <td>{{ row.reservation_no }}</td>
            <td>{{ row.grade }}</td>
            <td>{{ row.quantity }}</td>
            <td>{{ row.delivery_window ?? '—' }}</td>
            <td>{{ row.status }}</td>
            <td>{{ row.outbound_status }}</td>
            <td>{{ row.receiving_vessel_name ?? '—' }}</td>
            <td class="row-actions">
              <button
                class="link" type="button"
                :data-testid="`review-${row.reservation_no}`"
                @click="reviewReservation(row)"
              >预约复核</button>
              <button
                class="link" type="button"
                :data-testid="`handover-reservation-${row.reservation_no}`"
                @click="handoverReservation(row)"
              >交接保留单</button>
            </td>
          </tr>
          <tr v-if="!card.reservations.length">
            <td colspan="8" class="empty-state">没有待处理的保留单</td>
          </tr>
        </tbody>
      </table>

      <h4>出库单 / 到岸油车</h4>
      <table class="data-table">
        <thead>
          <tr>
            <th>出库单号</th><th>油品</th><th>出库量(升)</th><th>运输批次</th>
            <th>状态</th><th>到岸时间</th><th>实际核给</th><th>可执行动作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in card.outbounds" :key="`o-${row.id}`" :data-testid="`outbound-${row.outbound_no}`">
            <td>{{ row.outbound_no }}</td>
            <td>{{ row.grade }}</td>
            <td>{{ row.quantity }}</td>
            <td>{{ row.batch }}</td>
            <td>{{ row.status }}</td>
            <td>{{ row.arrived_at ?? '—' }}</td>
            <td>{{ row.assigned_vessel_name ?? '—' }}</td>
            <td class="row-actions">
              <button
                class="link" type="button"
                :data-testid="`handover-outbound-${row.outbound_no}`"
                @click="handoverOutbound(row)"
              >到岸交接</button>
              <button
                class="link" type="button"
                :data-testid="`retry-outbound-${row.outbound_no}`"
                @click="retryOutbound(row)"
              >补齐材料重试</button>
              <button
                class="link" type="button"
                :data-testid="`trace-outbound-${row.outbound_no}`"
                @click="traceOutbound(row)"
              >追溯</button>
            </td>
          </tr>
          <tr v-if="!card.outbounds.length">
            <td colspan="8" class="empty-state">没有出库单</td>
          </tr>
        </tbody>
      </table>

      <p v-if="card.lastResult" class="result-line" :data-testid="`result-${card.vessel_id}`">
        {{ card.lastResult }}
      </p>
    </article>

    <p v-if="!vessels.length" class="empty-state">当前没有停用船舶的补给遗留</p>

    <section v-if="trace" class="trace-panel" data-testid="trace-panel">
      <h3>出库单追溯：{{ trace.outbound_no }}</h3>
      <dl class="dag-detail">
        <div><dt>油品</dt><dd>{{ trace.grade }}</dd></div>
        <div><dt>出库量</dt><dd>{{ trace.outbound_quantity }} 升</dd></div>
        <div><dt>运输批次</dt><dd>{{ trace.batch }}</dd></div>
        <div><dt>原登记船舶</dt><dd>{{ trace.original_vessel_name }}</dd></div>
        <div><dt>实际核给</dt><dd>{{ trace.assigned_vessel_name ?? '—' }}</dd></div>
        <div><dt>保留单</dt><dd>{{ trace.reservation_no }}</dd></div>
      </dl>
      <ol class="chain-list">
        <li v-for="(step, index) in trace.chain" :key="index">
          {{ step.step }}：{{ step.value ?? step.no ?? '—' }}
        </li>
      </ol>
      <button class="btn ghost" type="button" @click="trace = null">关闭</button>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { fetchJson, request } from '@/api/client'

type ReservationRow = {
  id: number
  reservation_no: string
  grade: string
  quantity: number
  delivery_window?: string
  status: string
  outbound_status: string
  outbound_no?: string
  receiving_vessel_name?: string | null
  vessel_id: number
}

type OutboundRow = {
  id: number
  outbound_no: string
  grade: string
  quantity: number
  batch?: string
  status: string
  arrived_at?: string
  assigned_vessel_name?: string | null
  assigned_vessel_id?: number | null
  vessel_id: number
}

type VesselCard = {
  vessel_id: number
  vessel_name: string
  vessel_status: string
  eligible: boolean
  unshipped_by_grade: { grade: string; quantity: number; reservation_count: number }[]
  arrived_by_grade: { grade: string; quantity: number; outbound_count: number }[]
  reservations: ReservationRow[]
  outbounds: OutboundRow[]
  lastResult?: string
}

type PendingResult = {
  summary: {
    deactivated_vessel_count: number
    unshipped_count: number
    arrived_pending_count: number
    handover_pending_count: number
  }
  deactivated_vessels: VesselCard[]
}

type Trace = {
  outbound_no: string
  grade: string
  outbound_quantity: number
  arrived_quantity?: number | null
  batch?: string
  original_vessel_name: string
  assigned_vessel_name?: string | null
  reservation_no?: string
  chain: { step: string; value?: unknown; no?: unknown }[]
}

type ActionResponse = {
  ok: boolean
  message: string
  details?: { conflicts?: { reason: string }[]; missing_materials?: string[] }
}

const summary = ref<PendingResult['summary']>({
  deactivated_vessel_count: 0,
  unshipped_count: 0,
  arrived_pending_count: 0,
  handover_pending_count: 0,
})
const vessels = ref<VesselCard[]>([])
const trace = ref<Trace | null>(null)
const errorMessage = ref('')
const successMessage = ref('')

async function postAction(path: string, body: Record<string, unknown>): Promise<ActionResponse> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as ActionResponse
}

function report(result: ActionResponse, vesselId?: number) {
  if (!result.ok) {
    const detail = result.details?.conflicts?.[0]?.reason
      ?? (result.details?.missing_materials?.length
        ? `缺少材料：${result.details.missing_materials.join('、')}`
        : '')
    errorMessage.value = detail ? `${result.message}（${detail}）` : result.message
    successMessage.value = ''
    return
  }
  errorMessage.value = ''
  successMessage.value = result.message
  if (vesselId !== undefined) {
    const card = vessels.value.find((item) => item.vessel_id === vesselId)
    if (card) card.lastResult = result.message
  }
}

async function reviewReservation(row: ReservationRow) {
  try {
    const result = await postAction(`/api/fuel/reservation/${row.reservation_no}/review`, {})
    report(result, row.vessel_id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '预约复核失败'
  }
}

async function handoverReservation(row: ReservationRow) {
  try {
    const result = await postAction(`/api/fuel/reservation/${row.reservation_no}/handover`, {
      operator: '补给站值班员',
    })
    report(result, row.vessel_id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交接保留单失败'
  }
}

async function handoverOutbound(row: OutboundRow) {
  try {
    // 先按现场材料申报；缺什么由后端说明，补齐后用同一个出库单号重试。
    const result = await postAction(`/api/fuel/outbound/${row.outbound_no}/handover`, {
      materials: [],
    })
    report(result, row.vessel_id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '到岸交接失败'
  }
}

async function retryOutbound(row: OutboundRow) {
  try {
    // 签收材料没齐时保留原出库单号，补齐后用同一张单重试。
    const result = await postAction(`/api/fuel/outbound/${row.outbound_no}/handover`, {
      materials: ['出库单', '签收单'],
      receiving_vessel_id: row.assigned_vessel_id ?? undefined,
    })
    report(result, row.vessel_id)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '原单重试失败'
  }
}

async function traceOutbound(row: OutboundRow) {
  try {
    trace.value = await fetchJson<Trace>(`/api/fuel/outbound/${row.outbound_no}/trace`)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '出库追溯失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await fetchJson<PendingResult>('/api/pipeline/fuel/pending')
    summary.value = payload.summary
    const previous = new Map(vessels.value.map((card) => [card.vessel_id, card.lastResult]))
    vessels.value = payload.deactivated_vessels.map((base) => ({
      ...base,
      lastResult: previous.get(base.vessel_id),
    }))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '补给待核读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.vessel-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px;
  margin-bottom: 14px;
}
.vessel-head { display: flex; justify-content: space-between; align-items: center; }
.vessel-card h4 { margin: 14px 0 6px; font-size: 13px; color: var(--muted); }
.badge { margin-left: 8px; padding: 1px 8px; border-radius: 10px; background: #fee4e2; color: #b42318; font-size: 12px; }
.hint { color: var(--muted); font-size: 12px; margin-left: 8px; }
.grade-row { margin-top: 8px; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.pill { background: #eef2ff; color: #3538cd; border-radius: 10px; padding: 2px 8px; font-size: 12px; }
.pill.warn { background: #fff4e5; color: #b54708; }
.result-line { color: #067647; font-size: 12px; margin-top: 8px; }
.success-text { color: #067647; font-size: 13px; }
.trace-panel { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 14px; margin-top: 14px; }
.chain-list { font-size: 13px; color: #1f2937; }
</style>
