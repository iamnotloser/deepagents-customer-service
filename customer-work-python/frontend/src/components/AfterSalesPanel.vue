<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { createAfterSales, fetchAfterSales, type AfterSalesInput, type AfterSalesRecord } from '@/api/afterSales'

const props = defineProps<{ orderId: string }>()
const records = ref<AfterSalesRecord[]>([])
const type = ref<'RETURN' | 'EXCHANGE'>('RETURN')
const reason = ref('')
const spec = ref('')
const loading = ref(false)
const submitting = ref(false)
const error = ref('')
const message = ref('')
// Keep the same request ID and payload after an uncertain network result.
const pending = ref<AfterSalesInput | null>(null)

const labels: Record<string, string> = { RETURN: '退货', EXCHANGE: '换货', REFUND: '退款' }
const states: Record<string, string> = { PENDING: '待处理', APPROVED: '已同意，处理中', DENIED: '已拒绝', COMPLETED: '已完成' }
async function load() {
  loading.value = true
  try {
    records.value = await fetchAfterSales(props.orderId)
    error.value = ''
  } catch {
    error.value = '暂时无法获取售后记录，请重试。'
  } finally {
    loading.value = false
  }
}
async function submit() {
  if (submitting.value) return
  if (!pending.value) {
    const trimmedReason = reason.value.trim()
    const trimmedSpec = spec.value.trim()
    if (!trimmedReason || (type.value === 'EXCHANGE' && !trimmedSpec)) {
      message.value = '请填写申请原因和所需换货规格。'
      return
    }
    pending.value = { requestId: crypto.randomUUID(), type: type.value, reason: trimmedReason,
      ...(type.value === 'EXCHANGE' ? { newSpec: trimmedSpec } : {}) }
  }
  submitting.value = true
  message.value = ''
  try {
    await createAfterSales(props.orderId, pending.value)
    pending.value = null
    reason.value = ''
    spec.value = ''
    message.value = '申请已提交，等待处理。'
    await load()
  } catch {
    message.value = '提交结果暂未确认，请点击重试；重试不会重复提交。'
  } finally {
    submitting.value = false
  }
}
onMounted(load)
</script>

<template>
  <section class="after-sales" aria-labelledby="after-sales-heading">
    <h2 id="after-sales-heading">退换货服务</h2>
    <div class="card">
      <form @submit.prevent="submit">
        <fieldset :disabled="submitting || !!pending">
          <label>申请类型
            <select v-model="type"><option value="RETURN">退货</option><option value="EXCHANGE">换货</option></select>
          </label>
          <label>申请原因<textarea v-model="reason" maxlength="1000" rows="3" required /></label>
          <label v-if="type === 'EXCHANGE'">换货规格<input v-model="spec" maxlength="200" required /></label>
        </fieldset>
        <button type="submit" :disabled="submitting">{{ submitting ? '提交中…' : pending ? '重试提交' : '提交申请' }}</button>
        <p v-if="message" role="status">{{ message }}</p>
      </form>
      <h3>申请记录</h3>
      <p v-if="loading">加载中…</p>
      <p v-else-if="error" role="alert">{{ error }} <button type="button" @click="load">重试</button></p>
      <p v-else-if="!records.length">暂无申请记录</p>
      <ul v-else>
        <li v-for="item in records" :key="item.requestNo">
          <strong>{{ labels[item.type] || item.type }} · {{ states[item.status] || item.status }}</strong>
          <span>申请编号：{{ item.requestNo }}</span>
          <span v-if="item.reason">原因：{{ item.reason }}</span>
          <span v-if="item.newSpec">规格：{{ item.newSpec }}</span>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.after-sales { margin-top: 18px; }
h2 { margin: 0 3px 9px; font-size: 13px; }
.card { padding: 15px; border: 1px solid #e6ebf2; border-radius: 18px; background: #fff; }
fieldset { display: grid; gap: 10px; border: 0; padding: 0; margin: 0 0 12px; }
label { display: grid; gap: 5px; font-size: 12px; color: #59687c; }
input, select, textarea { width: 100%; box-sizing: border-box; padding: 9px; border: 1px solid #dfe5ee; border-radius: 8px; font: inherit; }
button { min-height: 40px; padding: 0 14px; border: 0; border-radius: 10px; background: #316cff; color: white; font: inherit; }
button:disabled { opacity: .6; }
p, li { font-size: 12px; line-height: 1.6; }
h3 { margin-top: 18px; font-size: 13px; }
ul { padding: 0; list-style: none; }
li { display: grid; gap: 3px; padding: 10px 0; border-top: 1px solid #eef1f5; overflow-wrap: anywhere; }
</style>
