<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { createInvoice, fetchInvoices, type InvoiceInput, type InvoiceRecord } from '@/api/invoice'

const props = defineProps<{ orderId: string }>()
const items = ref<InvoiceRecord[]>([])
const title = ref('')
const loading = ref(false)
const submitting = ref(false)
const error = ref('')
const message = ref('')
const pending = ref<InvoiceInput | null>(null)
const states: Record<string, string> = { PENDING: '待处理', ISSUED: '已登记开具', REJECTED: '已驳回' }

async function load() {
  loading.value = true
  try {
    items.value = await fetchInvoices(props.orderId)
    error.value = ''
  } catch {
    error.value = '暂时无法获取发票申请记录，请重试。'
  } finally {
    loading.value = false
  }
}
async function submit() {
  if (submitting.value) return
  if (!pending.value) {
    const invoiceTitle = title.value.trim()
    if (!invoiceTitle) { message.value = '请填写发票抬头。'; return }
    pending.value = { requestId: crypto.randomUUID(), invoiceTitle }
  }
  submitting.value = true
  message.value = ''
  try {
    await createInvoice(props.orderId, pending.value)
    pending.value = null
    title.value = ''
    message.value = '发票申请已提交，等待处理。'
    await load()
  } catch {
    message.value = '提交结果暂未确认，请在当前页面重试；重试会沿用原申请编号。'
  } finally {
    submitting.value = false
  }
}
onMounted(load)
</script>

<template>
  <section class="invoice" aria-labelledby="invoice-heading">
    <h2 id="invoice-heading">发票申请</h2>
    <div class="card">
      <form @submit.prevent="submit">
        <label>发票抬头
          <input v-model="title" maxlength="200" required :disabled="submitting || !!pending" />
        </label>
        <button type="submit" :disabled="submitting">{{ submitting ? '提交中…' : pending ? '重试发票申请' : '提交发票申请' }}</button>
        <p v-if="message" role="status">{{ message }}</p>
      </form>
      <h3>发票申请记录</h3>
      <p v-if="loading">加载中…</p>
      <p v-else-if="error" role="alert">{{ error }} <button type="button" @click="load">重试</button></p>
      <p v-else-if="!items.length">暂无发票申请记录</p>
      <ul v-else>
        <li v-for="item in items" :key="item.id">
          <strong>{{ states[item.status] || item.status }}</strong>
          <span>申请编号：{{ item.id }}</span><span>发票抬头：{{ item.invoiceTitle }}</span>
          <span v-if="item.invoiceNo">登记的发票号码：{{ item.invoiceNo }}</span>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.invoice { margin-top: 18px; }
h2 { margin: 0 3px 9px; font-size: 13px; }
.card { padding: 15px; border: 1px solid #e6ebf2; border-radius: 18px; background: #fff; }
label { display: grid; gap: 5px; margin-bottom: 12px; font-size: 12px; color: #59687c; }
input { width: 100%; box-sizing: border-box; padding: 9px; border: 1px solid #dfe5ee; border-radius: 8px; font: inherit; }
button { min-height: 40px; padding: 0 14px; border: 0; border-radius: 10px; background: #316cff; color: white; font: inherit; }
button:disabled { opacity: .6; }
p, li { font-size: 12px; line-height: 1.6; }
h3 { margin-top: 18px; font-size: 13px; }
ul { padding: 0; list-style: none; }
li { display: grid; gap: 3px; padding: 10px 0; border-top: 1px solid #eef1f5; overflow-wrap: anywhere; }
</style>
