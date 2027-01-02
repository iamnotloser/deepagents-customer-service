<script setup lang="ts">
import { ref, watch } from 'vue'
import { request } from '@/api/request'
import { useAuthStore } from '@/store/auth'
import { useAuthSubmissionScope } from '@/composables/useAuthSubmissionScope'
interface Entry { id: string; agentRevision: number; sessionId: string; messageId: string; status: string;
  hitCount: number; targetCount: number; errorCode: string | null; startedAtMs: number; finishedAtMs: number }
const props = defineProps<{ agentId?: number; openSeq: number }>()
const auth = useAuthStore(), captureIdentity = useAuthSubmissionScope()
const visible = ref(false), loading = ref(false), error = ref('')
const rows = ref<Entry[]>([]), page = ref(1), total = ref(0)
let epoch = 0
async function load() {
  if (!props.agentId) return
  const current = captureIdentity(), agentId = props.agentId, requestEpoch = ++epoch
  const active = () => current() && visible.value && requestEpoch === epoch && agentId === props.agentId
  loading.value = true; error.value = ''
  try {
    const data = await request<{ list: Entry[]; total: number }>({ url: '/aiconfig/knowledge-retrievals', method: 'get',
      params: { agentId, pageNum: page.value, pageSize: 20 } })
    if (active()) { rows.value = data.list; total.value = data.total }
  } catch { if (active()) error.value = '检索记录加载失败，请重试' }
  finally { if (active()) loading.value = false }
}
watch(() => props.openSeq, value => { if (value) { visible.value = true; page.value = 1; rows.value = []; total.value = 0; void load() } })
watch(visible, value => { if (!value) { epoch++; rows.value = []; loading.value = false } })
watch([() => auth.token, () => auth.loginGeneration, () => auth.permissions.join('\0')], () => {
  epoch++; visible.value = loading.value = false; rows.value = []; total.value = 0
})
</script>
<template>
  <el-drawer v-model="visible" title="智能体知识检索记录" size="min(96vw, 980px)">
    <p>HIT 为命中，MISS 为未命中，SKIPPED 为未执行，BLOCKED 为身份或版本受限，DEGRADED 为检索故障。仅存执行元数据，不保存问题与资料正文。</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" /><el-button v-if="error" @click="load">重试</el-button>
    <el-table :data="rows" v-loading="loading" empty-text="暂无检索记录">
      <el-table-column prop="status" label="状态" min-width="100" /><el-table-column prop="agentRevision" label="智能体版本" width="100" />
      <el-table-column prop="hitCount" label="命中文档" width="90" /><el-table-column prop="targetCount" label="可用知识库" width="100" />
      <el-table-column prop="sessionId" label="会话" min-width="140" show-overflow-tooltip /><el-table-column prop="messageId" label="消息" min-width="140" show-overflow-tooltip />
      <el-table-column prop="errorCode" label="原因" min-width="130" />
      <el-table-column label="耗时"><template #default="{ row }">{{ Math.max(0, row.finishedAtMs - row.startedAtMs) }}ms</template></el-table-column>
    </el-table>
    <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next" @current-change="load" />
  </el-drawer>
</template>
