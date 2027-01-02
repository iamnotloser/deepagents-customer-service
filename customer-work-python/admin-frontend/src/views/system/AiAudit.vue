<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useAuthStore } from '@/store/auth'
import { useAuthSubmissionScope } from '@/composables/useAuthSubmissionScope'
import { getAiAudit, pageAiAudit, type AiAuditDetail, type AiAuditQuery, type AiAuditRow } from '@/api/aiAudit'
import { usePagedList } from '@/composables/usePagedList'
import CrudLoadState from '@/components/CrudLoadState.vue'

const STATUS_META: Record<string, { label: string; tag: 'success' | 'warning' | 'danger' }> = {
  SUCCEEDED: { label: '成功', tag: 'success' },
  STARTED: { label: '进行中', tag: 'warning' },
  FAILED: { label: '失败', tag: 'danger' },
}
const TICKET_STATUS_LABELS: Record<string, string> = {
  AI_SERVING: '智能处理', WAITING_AGENT: '待接单', PROCESSING: '处理中',
  ON_HOLD: '已挂起', WAITING_CONFIRM: '待确认', RESOLVED: '已解决', CLOSED: '已关闭',
}

const { loading, loadError, list, total, query, loadList, handleSearch } =
  usePagedList<AiAuditRow, AiAuditQuery>({
    page: pageAiAudit,
    initQuery: () => ({ pageNum: 1, pageSize: 10, keyword: '', sessionId: '', status: '' }),
  })

const detailVisible = ref(false)
const detail = ref<AiAuditDetail | null>(null)
const detailTarget = ref('')
const detailLoading = ref(false)
const detailFailed = ref(false)
const auth=useAuthStore(),captureIdentity=useAuthSubmissionScope()
let detailEpoch=0

/** 抽屉沿用当前行目标；失败时保留空内容并允许重试，不展示上一条记录的证据。 */
async function loadDetail(id: string) {
  const current=captureIdentity(),epoch=++detailEpoch
  const active=()=>current() && detailVisible.value && detailTarget.value===id && epoch===detailEpoch
  detailLoading.value = true
  detailFailed.value = false
  try {
    const loaded=await getAiAudit(id)
    if (active()) detail.value=loaded
  } catch {
    if (active()) { detail.value = null; detailFailed.value = true }
  } finally {
    if (active()) detailLoading.value = false
  }
}

function openDetail(row: AiAuditRow) {
  detail.value = null
  detailTarget.value = row.id
  detailVisible.value = true
  void loadDetail(row.id)
}

function statusLabel(row: AiAuditRow) {
  return TICKET_STATUS_LABELS[row.ticketStatus] ?? row.ticketStatus
}

onMounted(loadList)
watch(detailVisible,value=>{ if (!value) { detailEpoch++; detail.value=null; detailLoading.value=false } })
watch([()=>auth.token,()=>auth.loginGeneration,()=>auth.permissions.join('\0')],()=>{ detailEpoch++; detailVisible.value=false; detail.value=null })
</script>

<template>
  <div class="page">
    <CrudLoadState :error="loadError" :has-stale-data="list.length > 0" :loading="loading" @retry="loadList" />
    <el-card>
      <div class="toolbar">
        <el-input v-model="query.keyword" placeholder="按用户搜索" style="width: 180px" clearable
          @keyup.enter="handleSearch" />
        <el-input v-model="query.sessionId" placeholder="会话ID" style="width: 200px" clearable
          @keyup.enter="handleSearch" />
        <el-select v-model="query.status" placeholder="调用状态" style="width: 150px" clearable>
          <el-option label="成功" value="SUCCEEDED" />
          <el-option label="进行中" value="STARTED" />
          <el-option label="失败" value="FAILED" />
        </el-select>
        <el-button type="primary" @click="handleSearch">搜索</el-button>
      </div>

      <el-table v-if="!loadError || list.length > 0" v-loading="loading" :data="list" class="data-table"
        empty-text="暂无 AI 调用记录">
        <el-table-column prop="startTime" label="时间" width="170" />
        <el-table-column prop="username" label="用户" width="120" />
        <el-table-column prop="question" label="问题" min-width="180" show-overflow-tooltip />
        <el-table-column prop="answerPreview" label="回答预览" min-width="180" show-overflow-tooltip />
        <el-table-column prop="modelName" label="模型" width="140" show-overflow-tooltip />
        <el-table-column label="耗时" width="100" align="right">
          <template #default="{ row }">
            <span v-if="row.durationMs != null">{{ (row.durationMs / 1000).toFixed(1) }}s</span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="Token" width="100" align="right">
          <template #default="{ row }">
            <el-tooltip v-if="row.totalTokens != null" placement="top"
              :content="`输入 ${row.inputTokens ?? '-'} / 输出 ${row.outputTokens ?? '-'}`">
              <span>{{ row.totalTokens }}</span>
            </el-tooltip>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="STATUS_META[row.status]?.tag ?? 'info'">{{ STATUS_META[row.status]?.label ?? row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="工单状态" width="110">
          <template #default="{ row }">{{ statusLabel(row) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">查看证据</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-pagination v-if="!loadError || list.length > 0" v-model:current-page="query.pageNum"
        v-model:page-size="query.pageSize" :total="total" layout="total, prev, pager, next" class="pagination"
        @current-change="loadList" />
    </el-card>

    <el-drawer v-model="detailVisible" title="调用证据链" size="720px" destroy-on-close>
      <el-alert v-if="detailFailed" type="error" :closable="false" show-icon title="证据加载失败，请重试">
        <el-button size="small" @click="loadDetail(detailTarget)">重试</el-button>
      </el-alert>
      <div v-loading="detailLoading">
        <template v-if="detail">
          <el-alert v-for="warning in detail.captureWarnings" :key="warning" type="warning" :closable="false"
            show-icon :title="warning" class="chain-warning" />

          <div class="detail-block-title">对话证据</div>
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="用户">{{ detail.username || '—' }}</el-descriptions-item>
            <el-descriptions-item label="会话ID">{{ detail.sessionId }}</el-descriptions-item>
            <el-descriptions-item label="开始时间">{{ detail.startTime }}</el-descriptions-item>
            <el-descriptions-item label="结束时间">{{ detail.endTime || '—' }}</el-descriptions-item>
          </el-descriptions>
          <div class="detail-block">
            <div class="detail-block-title">问题</div>
            <div class="detail-text">{{ detail.question }}</div>
          </div>
          <div class="detail-block">
            <div class="detail-block-title">回答</div>
            <div class="detail-text">{{ detail.answer || '未找到本轮已保存的机器人回复' }}</div>
            <p v-if="detail.answerAssociation" class="muted">回复关联：{{ detail.answerAssociation.status }} · {{ detail.answerAssociation.messageId || '未保存' }}</p>
          </div>

          <div v-if="detail.turnCapture || detail.tools?.length || detail.knowledge?.length" class="detail-block">
            <div class="detail-block-title">本轮执行证据</div>
            <el-descriptions v-if="detail.turnCapture" :column="2" border size="small">
              <el-descriptions-item label="处理状态">{{ detail.turnCapture.status }}</el-descriptions-item>
              <el-descriptions-item label="智能体版本">{{ detail.turnCapture.agentRevision ?? '环境配置' }}</el-descriptions-item>
              <el-descriptions-item label="Prompt 指纹">{{ detail.turnCapture.promptFingerprint || '未采集' }}</el-descriptions-item>
              <el-descriptions-item label="工具采集">{{ detail.turnCapture.toolCaptureStatus }}</el-descriptions-item>
              <el-descriptions-item label="检索采集">{{ detail.turnCapture.knowledgeCaptureStatus }}</el-descriptions-item>
            </el-descriptions>
            <h3>工具调用</h3>
            <el-table :data="detail.tools ?? []" size="small" empty-text="本轮没有已记录工具调用">
              <el-table-column prop="name" label="工具" min-width="150"/><el-table-column prop="kind" label="类型"/>
              <el-table-column prop="status" label="状态"/><el-table-column prop="durationMs" label="耗时 ms"/>
            </el-table>
            <p v-if="detail.toolsTruncated" class="muted">共 {{ detail.toolsTotal }} 条，仅显示前 200 条。</p>
            <h3>知识检索</h3>
            <el-table :data="detail.knowledge ?? []" size="small" empty-text="本轮没有已记录检索">
              <el-table-column prop="kind" label="来源类型"/><el-table-column prop="status" label="状态"/>
              <el-table-column prop="hitCount" label="命中"/><el-table-column prop="durationMs" label="耗时 ms"/>
              <el-table-column prop="errorCode" label="原因"/>
            </el-table>
          </div>

          <div class="detail-block">
            <div class="detail-block-title">模型证据</div>
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="智能体">{{ detail.agentCode }}</el-descriptions-item>
              <el-descriptions-item label="模型">{{ detail.modelName }}</el-descriptions-item>
              <el-descriptions-item label="状态">{{ STATUS_META[detail.status]?.label ?? detail.status }}</el-descriptions-item>
              <el-descriptions-item label="耗时">{{ detail.durationMs == null ? '—' : `${detail.durationMs}ms` }}</el-descriptions-item>
              <el-descriptions-item label="输入 Token">{{ detail.inputTokens ?? '—' }}</el-descriptions-item>
              <el-descriptions-item label="输出 Token">{{ detail.outputTokens ?? '—' }}</el-descriptions-item>
              <el-descriptions-item label="总 Token" :span="2">{{ detail.totalTokens ?? '—' }}</el-descriptions-item>
            </el-descriptions>
          </div>

          <div class="detail-block">
            <div class="detail-block-title">业务结果</div>
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="工单">{{ detail.ticket.id }}</el-descriptions-item>
              <el-descriptions-item label="工单状态">{{ TICKET_STATUS_LABELS[detail.ticket.status] ?? detail.ticket.status }}</el-descriptions-item>
              <el-descriptions-item label="分类">{{ detail.ticket.category }}</el-descriptions-item>
              <el-descriptions-item label="优先级">{{ detail.ticket.priority }}</el-descriptions-item>
              <el-descriptions-item label="坐席">{{ detail.ticket.assignee || '—' }}</el-descriptions-item>
              <el-descriptions-item label="处理说明">{{ detail.ticket.resolveNote || '—' }}</el-descriptions-item>
              <el-descriptions-item label="满意度">
                {{ detail.csat?.score == null ? '未提交' : `${detail.csat.score} 分` }}
                <span v-if="detail.csat?.comment" class="muted">（{{ detail.csat.comment }}）</span>
              </el-descriptions-item>
              <el-descriptions-item label="最近更新">{{ detail.ticket.updatedAt }}</el-descriptions-item>
            </el-descriptions>
          </div>

          <div class="detail-block">
            <div class="detail-block-title">工单事件</div>
            <el-table :data="detail.events" size="small" empty-text="暂无工单事件">
              <el-table-column prop="eventType" label="事件" width="150" show-overflow-tooltip />
              <el-table-column label="状态变化" width="170">
                <template #default="{ row }">{{ row.fromStatus || '—' }} → {{ row.toStatus }}</template>
              </el-table-column>
              <el-table-column label="操作方" width="110">
                <template #default="{ row }">{{ row.actorType }}<span v-if="row.actorId" class="muted"> / {{ row.actorId }}</span></template>
              </el-table-column>
              <el-table-column prop="createdAt" label="时间" width="160" />
              <el-table-column prop="note" label="备注" min-width="140" show-overflow-tooltip />
            </el-table>
            <div v-if="!detail.turnCapture && !detail.knowledge?.length" class="muted note-line">工具与知识检索调用未采集，事件表只记录已提交的工单事实。</div>
          </div>

          <div class="detail-block">
            <div class="detail-block-title">退款审批</div>
            <el-table :data="detail.approvals" size="small" empty-text="本次会话没有退款审批">
              <el-table-column prop="id" label="审批单" width="150" show-overflow-tooltip />
              <el-table-column prop="status" label="状态" width="100" />
              <el-table-column prop="reason" label="原因" min-width="140" show-overflow-tooltip />
              <el-table-column prop="decidedBy" label="审批人" width="110" />
              <el-table-column prop="executionStatus" label="执行" width="140" />
              <el-table-column prop="decidedAt" label="审批时间" width="160" />
            </el-table>
          </div>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 16px;
}

.data-table {
  min-width: 0;
  max-width: 100%;
}

.muted {
  color: var(--el-text-color-placeholder);
}

.chain-warning {
  margin-bottom: 10px;
}

.detail-block {
  margin-top: 16px;
}

.detail-block-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--cw-text);
  margin-bottom: 8px;
}

.detail-text {
  white-space: pre-wrap;
  word-break: break-word;
  border: 1px solid var(--cw-line);
  background: var(--cw-canvas);
  border-radius: var(--cw-radius-sm);
  padding: 10px 12px;
  font-size: 13px;
  color: var(--cw-text);
  max-height: 220px;
  overflow-y: auto;
}

.note-line {
  margin-top: 8px;
  font-size: 12px;
}
</style>
