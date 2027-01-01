<script setup lang="ts">
import { onScopeDispose, ref, watch } from 'vue'
import { request } from '@/api/request'
import { useAuthStore } from '@/store/auth'

interface Membership {
  level: string
  points: number
  pointsExpiring: number
  benefits: string
  nextLevel: string | null
  upgradeGap: string | null
}
interface MembershipResult { member: Membership | null; note: string }
const auth = useAuthStore()
const result = ref<MembershipResult | null>(null)
const loading = ref(false)
const failed = ref(false)
let sequence = 0

async function load() {
  const requestId = ++sequence
  const token = auth.token
  const userId = auth.userId
  result.value = null
  failed.value = false
  if (!token || !userId) { loading.value = false; return }
  loading.value = true
  const current = () => requestId === sequence && auth.token === token && auth.userId === userId
  try {
    const data = await request<MembershipResult>({ url: '/customer/user/membership', method: 'get', silentError: true })
    if (current()) result.value = data
  } catch {
    if (current()) failed.value = true
  } finally {
    if (current()) loading.value = false
  }
}
watch([() => auth.token, () => auth.userId], () => { void load() }, { immediate: true })
onScopeDispose(() => { sequence += 1 })
</script>

<template>
  <section class="membership" aria-label="演示会员信息" aria-live="polite">
    <p v-if="loading">正在加载会员信息…</p>
    <div v-else-if="failed" role="alert">
      <p>会员信息加载失败。</p><button type="button" @click="load">重试</button>
    </div>
    <template v-else-if="result">
      <p class="note">{{ result.note }}</p>
      <template v-if="result.member">
        <p><strong>{{ result.member.level }}</strong> · 积分 {{ result.member.points }}</p>
        <p>记录中的到期积分：{{ result.member.pointsExpiring }}</p>
        <p>权益：{{ result.member.benefits }}</p>
        <p v-if="result.member.nextLevel && result.member.upgradeGap !== null">
          记录中的下一等级：{{ result.member.nextLevel }}，升级差额 {{ result.member.upgradeGap }} 元
        </p>
      </template>
    </template>
  </section>
</template>

<style scoped>
.membership { padding: 12px 16px; color: var(--cw-text, #344052); line-height: 1.5; overflow-wrap: anywhere; }
.membership p { margin: 5px 0; }
.membership .note { color: #596577; font-size: 12px; }
.membership button { border: 0; background: transparent; color: #2266bb; padding: 4px 0; }
</style>
