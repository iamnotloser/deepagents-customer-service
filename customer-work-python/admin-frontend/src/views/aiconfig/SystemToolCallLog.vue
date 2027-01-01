<script setup lang="ts">
import { ref, watch } from 'vue'
import { request } from '@/api/request'
import { useAuthStore } from '@/store/auth'
import { useAuthSubmissionScope } from '@/composables/useAuthSubmissionScope'
import type { SystemToolVO } from '@/types/api'
interface Call { id: string; agentId: number; agentRevision: number; userId: string; sessionId: string;
  toolName: string; status: string; errorCode: string | null; startedAtMs: number; finishedAtMs: number }
const props = defineProps<{ source?: SystemToolVO; openSeq: number }>()
const auth = useAuthStore()
const captureIdentity = useAuthSubmissionScope()
const visible = ref(false), loading = ref(false), error = ref('')
const rows = ref<Call[]>([]), total = ref(0), page = ref(1)
let epoch = 0
async function load() {
  if (!props.source || !auth.hasPermission('system-tool:view')) return
  const identity = props.source.id, current = captureIdentity(), requestEpoch = ++epoch
  loading.value = true; error.value = ''
  const active = () => current() && visible.value && epoch === requestEpoch && props.source?.id === identity
  try {
    const data = await request<{ list: Call[]; total: number }>({ url: `/aiconfig/system-tool/${identity}/calls`,
      method: 'get', params: { pageNum: page.value, pageSize: 20 } })
    if (active()) { rows.value = data.list; total.value = data.total }
  } catch { if (active()) error.value = '调用记录加载失败，请重试' }
  finally { if (active()) loading.value = false }
}
watch(() => props.openSeq, value => {
  if (!value) return
  rows.value = []; total.value = 0; page.value = 1; visible.value = true; void load()
})
watch(visible, value => { if (!value) { epoch++; loading.value = false; rows.value = [] } })
watch([() => auth.token, () => auth.loginGeneration, () => auth.permissions.join('\0')], () => {
  epoch++; visible.value = loading.value = false; rows.value = []; total.value = 0; error.value = ''
})
</script>
<template>
  <el-drawer v-model="visible" title="系统工具调用记录" size="min(96vw, 980px)">
    <p>{{ source?.toolName }} · 仅记录执行状态与主体，不保存参数、密钥、URL 或结果正文。UNCERTAIN 表示远端写入结果待核实。</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" /><el-button v-if="error" @click="load">重试</el-button>
    <el-table v-loading="loading" :data="rows" empty-text="暂无调用记录">
      <el-table-column prop="toolName" label="操作" min-width="150" />
      <el-table-column prop="status" label="状态" min-width="110" />
      <el-table-column prop="agentId" label="智能体" width="90" />
      <el-table-column prop="agentRevision" label="版本" width="70" />
      <el-table-column prop="userId" label="客户" min-width="120" show-overflow-tooltip />
      <el-table-column prop="sessionId" label="会话" min-width="120" show-overflow-tooltip />
      <el-table-column prop="errorCode" label="原因" min-width="150" />
      <el-table-column label="耗时"><template #default="{ row }">{{ Math.max(0, row.finishedAtMs - row.startedAtMs) }}ms</template></el-table-column>
    </el-table>
    <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next" @current-change="load" />
  </el-drawer>
</template>
