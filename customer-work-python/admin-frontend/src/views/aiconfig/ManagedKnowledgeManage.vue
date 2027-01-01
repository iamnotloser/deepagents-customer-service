<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { request } from '@/api/request'
import { useAuthStore } from '@/store/auth'

interface KnowledgeBase { id: number; name: string; status: number; revision: number;
  createdAtMs: number; updatedAtMs: number }
interface Acl { mode: 'PUBLIC' | 'RESTRICTED'; allowedSubjectTypes: string[]; allowedSubjectIds: string[];
  allowedChannels: string[] }
interface KnowledgeSource { id: number; knowledgeBaseId: number; sourceCode: string; sourceName: string;
  sourceType: string; status: number; defaultAcl: Acl; freshnessSlaMinutes: number; qualityThreshold: string;
  currentCheckpoint: string | null; lastSuccessfulSyncAtMs: number | null; revision: number }
interface KnowledgeVersion { id: number; versionNo: number; documentCount: number; snapshotHash: string;
  createdAtMs: number; published: boolean }
interface SyncRun { id: number; sourceId: number; requestId: string; syncMode: string; status: string;
  checkpointBefore: string | null; checkpointAfter: string; receivedCount: number; upsertedCount: number;
  deletedCount: number; unchangedCount: number; activeDocumentCount: number; duplicateContentCount: number;
  qualityScore: string; knowledgeBaseVersionId: number; snapshotHash: string; published: boolean;
  createdAtMs: number }

const root = '/ops/managed-knowledge'
const auth = useAuthStore()
const loadError = ref('')
const loading = ref(false)
const submitting = ref(false)
const bases = ref<KnowledgeBase[]>([])
const selectedBaseId = ref<number | null>(null)
const sources = ref<KnowledgeSource[]>([])
const versions = ref<KnowledgeVersion[]>([])
const selectedSourceId = ref<number | null>(null)
const runs = ref<SyncRun[]>([])
const message = ref('')

const baseDialogVisible = ref(false)
const baseForm = ref({ name: '', requestId: '' })
const sourceDialogVisible = ref(false)
const sourceForm = ref({ sourceCode: '', sourceName: '', requestId: '',
  aclMode: 'PUBLIC' as Acl['mode'], allowedSubjectIds: '', allowedChannels: '' })
const syncDialogVisible = ref(false)
const syncForm = ref({ checkpoint: '', fullSnapshot: true, expectedDocumentCount: '' as string | number,
  documentsText: '', requestId: '' })
const syncSource = ref<KnowledgeSource | null>(null)

const selectedBase = computed(() => bases.value.find((item) => item.id === selectedBaseId.value) ?? null)
const canEdit = computed(() => auth.hasPermission('knowledge-base:edit'))
const canSync = computed(() => auth.hasPermission('knowledge-base:source-sync'))

function formatTime(value: number | null) {
  return value ? new Date(value).toLocaleString() : '-'
}

async function loadBases() {
  loading.value = true
  loadError.value = ''
  try {
    bases.value = await request<KnowledgeBase[]>({ url: `${root}/bases`, method: 'get' })
    if (!bases.value.some((item) => item.id === selectedBaseId.value)) {
      selectedBaseId.value = bases.value[0]?.id ?? null
    }
    await loadBaseDetail()
  } catch {
    loadError.value = '加载知识库失败，请重试'
  } finally {
    loading.value = false
  }
}

async function loadBaseDetail() {
  sources.value = []
  versions.value = []
  selectedSourceId.value = null
  runs.value = []
  if (selectedBaseId.value === null) return
  const baseId = selectedBaseId.value
  const [sourceList, versionList] = await Promise.all([
    request<KnowledgeSource[]>({ url: `${root}/bases/${baseId}/sources`, method: 'get' }),
    request<KnowledgeVersion[]>({ url: `${root}/bases/${baseId}/versions`, method: 'get' }),
  ])
  if (baseId !== selectedBaseId.value) return
  sources.value = sourceList
  versions.value = versionList
  selectedSourceId.value = sourceList[0]?.id ?? null
  await loadRuns()
}

async function loadRuns() {
  runs.value = []
  const baseId = selectedBaseId.value
  const sourceId = selectedSourceId.value
  if (baseId === null || sourceId === null) return
  const list = await request<SyncRun[]>({
    url: `${root}/bases/${baseId}/sources/${sourceId}/runs`, method: 'get',
  })
  if (baseId !== selectedBaseId.value || sourceId !== selectedSourceId.value) return
  runs.value = list
}

async function changeBase() {
  message.value = ''
  try {
    await loadBaseDetail()
  } catch {
    message.value = '加载知识库详情失败，请重试'
  }
}

async function changeSource() {
  message.value = ''
  try {
    await loadRuns()
  } catch {
    message.value = '加载同步记录失败，请重试'
  }
}

function openBaseDialog() {
  baseForm.value = { name: '', requestId: crypto.randomUUID() }
  baseDialogVisible.value = true
}

async function submitBase() {
  const name = baseForm.value.name.trim()
  if (!name) {
    message.value = '请填写知识库名称'
    return
  }
  submitting.value = true
  try {
    const created = await request<KnowledgeBase>({
      url: `${root}/bases`, method: 'post',
      data: { requestId: baseForm.value.requestId, name },
    })
    baseDialogVisible.value = false
    await loadBases()
    selectedBaseId.value = created.id
    await loadBaseDetail()
  } catch {
    // 全局拦截器已提示；保留对话框与请求编号便于重试
  } finally {
    submitting.value = false
  }
}

function openSourceDialog() {
  sourceForm.value = { sourceCode: '', sourceName: '', requestId: crypto.randomUUID(),
    aclMode: 'PUBLIC', allowedSubjectIds: '', allowedChannels: '' }
  sourceDialogVisible.value = true
}

function splitList(value: string) {
  return value.split(/[\n,，]/).map((item) => item.trim()).filter(Boolean)
}

async function submitSource() {
  if (selectedBaseId.value === null) return
  const form = sourceForm.value
  if (!form.sourceCode.trim() || !form.sourceName.trim()) {
    message.value = '请填写知识源编码和名称'
    return
  }
  const restricted = form.aclMode === 'RESTRICTED'
  const defaultAcl: Acl = {
    mode: form.aclMode,
    allowedSubjectTypes: restricted ? ['USER'] : [],
    allowedSubjectIds: restricted ? splitList(form.allowedSubjectIds) : [],
    allowedChannels: restricted ? splitList(form.allowedChannels) : [],
  }
  submitting.value = true
  try {
    await request({
      url: `${root}/bases/${selectedBaseId.value}/sources`, method: 'post',
      data: { requestId: form.requestId, sourceCode: form.sourceCode.trim(), sourceName: form.sourceName.trim(),
        status: 1, freshnessSlaMinutes: 1440, qualityThreshold: '0.8000', defaultAcl },
    })
    sourceDialogVisible.value = false
    await loadBaseDetail()
  } catch {
    // 全局拦截器已提示；保留对话框与请求编号便于重试
  } finally {
    submitting.value = false
  }
}

const sampleDocuments = JSON.stringify([
  { operation: 'UPSERT', externalId: 'doc-1', title: '退货政策', content: '签收后 7 天内可申请退货。' },
], null, 2)

function openSyncDialog(source: KnowledgeSource) {
  syncSource.value = source
  syncForm.value = { checkpoint: '', fullSnapshot: true, expectedDocumentCount: '', documentsText: sampleDocuments,
    requestId: crypto.randomUUID() }
  syncDialogVisible.value = true
}

async function submitSync() {
  const baseId = selectedBaseId.value
  const source = syncSource.value
  if (baseId === null || !source) return
  const form = syncForm.value
  const checkpoint = form.checkpoint.trim()
  if (!checkpoint) {
    message.value = '请填写 checkpoint'
    return
  }
  let documents: unknown
  try {
    documents = JSON.parse(form.documentsText)
  } catch {
    message.value = '文档列表不是有效的 JSON'
    return
  }
  if (!Array.isArray(documents)) {
    message.value = '文档列表必须是 JSON 数组'
    return
  }
  const expectedCount = form.expectedDocumentCount === '' ? null : Number(form.expectedDocumentCount)
  submitting.value = true
  try {
    await request<SyncRun>({
      url: `${root}/bases/${baseId}/sources/${source.id}/sync`, method: 'post',
      data: { requestId: form.requestId, expectedCheckpoint: source.currentCheckpoint, checkpoint,
        fullSnapshot: form.fullSnapshot, expectedDocumentCount: expectedCount, documents },
    })
    syncDialogVisible.value = false
    message.value = '同步完成，已生成新的知识库版本快照（尚未发布到客服检索）'
    await loadBaseDetail()
    selectedSourceId.value = source.id
    await loadRuns()
  } catch {
    // 全局拦截器已提示；保留对话框与请求编号便于重试
  } finally {
    submitting.value = false
  }
}

onMounted(loadBases)
</script>

<template>
  <div class="page managed-knowledge-page">
    <el-card>
      <h1>知识库（本地同步）</h1>
      <el-alert type="warning" :closable="false" show-icon
        title="本地 PUSH 同步只保存不可变文档快照和版本记录，尚未发布到客服检索，也不连接向量库、百炼或 Dify。" />
      <div class="toolbar">
        <el-select v-model="selectedBaseId" aria-label="选择知识库" placeholder="选择知识库" style="width: 240px"
          @change="changeBase">
          <el-option v-for="item in bases" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
        <el-button @click="loadBases">刷新</el-button>
        <el-button v-if="canEdit" type="primary" @click="openBaseDialog">新建知识库</el-button>
      </div>
      <p v-if="message" class="notice" role="status">{{ message }}</p>
      <p v-if="loadError" class="error" role="alert">{{ loadError }}</p>

      <h2>知识源</h2>
      <el-table v-loading="loading" :data="sources" :empty-text="selectedBase ? '该知识库暂无知识源' : '请先新建知识库'">
        <el-table-column prop="sourceCode" label="编码" min-width="120" />
        <el-table-column prop="sourceName" label="名称" min-width="160" show-overflow-tooltip />
        <el-table-column label="状态" width="90">
          <template #default="{ row }: { row: KnowledgeSource }">
            <el-tag :type="row.status === 1 ? 'success' : 'info'">{{ row.status === 1 ? '启用' : '停用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="默认访问控制" min-width="160">
          <template #default="{ row }: { row: KnowledgeSource }">
            {{ row.defaultAcl.mode === 'PUBLIC' ? '公开' : `受限（${row.defaultAcl.allowedSubjectIds.length} 个主体）` }}
          </template>
        </el-table-column>
        <el-table-column prop="qualityThreshold" label="质量门槛" width="100" />
        <el-table-column prop="currentCheckpoint" label="当前检查点" min-width="120">
          <template #default="{ row }: { row: KnowledgeSource }">{{ row.currentCheckpoint ?? '-' }}</template>
        </el-table-column>
        <el-table-column label="最近成功同步" min-width="170">
          <template #default="{ row }: { row: KnowledgeSource }">
            {{ formatTime(row.lastSuccessfulSyncAtMs) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }: { row: KnowledgeSource }">
            <el-button link type="primary" @click="selectedSourceId = row.id; changeSource()">同步记录</el-button>
            <el-button v-if="canSync" link type="primary" @click="openSyncDialog(row)">同步</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="canEdit && selectedBase" class="toolbar">
        <el-button @click="openSourceDialog">新增知识源</el-button>
      </div>

      <h2>版本快照</h2>
      <el-table :data="versions" empty-text="暂无版本快照">
        <el-table-column prop="versionNo" label="版本号" width="100" />
        <el-table-column prop="documentCount" label="文档数" width="100" />
        <el-table-column prop="snapshotHash" label="快照摘要" min-width="240" show-overflow-tooltip />
        <el-table-column label="创建时间" min-width="170">
          <template #default="{ row }: { row: KnowledgeVersion }">{{ formatTime(row.createdAtMs) }}</template>
        </el-table-column>
        <el-table-column label="发布状态" width="110">
          <template #default="{ row }: { row: KnowledgeVersion }">
            <el-tag :type="row.published ? 'success' : 'info'">{{ row.published ? '已发布' : '未发布' }}</el-tag>
          </template>
        </el-table-column>
      </el-table>

      <h2>同步记录</h2>
      <el-table :data="runs" empty-text="暂无同步记录">
        <el-table-column prop="requestId" label="请求编号" min-width="140" show-overflow-tooltip />
        <el-table-column prop="syncMode" label="模式" width="110" />
        <el-table-column prop="checkpointAfter" label="检查点" min-width="110" />
        <el-table-column prop="receivedCount" label="收到" width="80" />
        <el-table-column prop="upsertedCount" label="新增更新" width="95" />
        <el-table-column prop="deletedCount" label="删除" width="80" />
        <el-table-column prop="unchangedCount" label="未变化" width="90" />
        <el-table-column prop="qualityScore" label="质量分" width="90" />
        <el-table-column label="时间" min-width="170">
          <template #default="{ row }: { row: SyncRun }">{{ formatTime(row.createdAtMs) }}</template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="baseDialogVisible" title="新建知识库" width="min(90vw, 480px)"
      :show-close="!submitting" :close-on-click-modal="!submitting" :close-on-press-escape="!submitting">
      <el-form label-position="top" :disabled="submitting" @submit.prevent>
        <el-form-item label="知识库名称">
          <el-input v-model="baseForm.name" maxlength="128" placeholder="例如：售后知识" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="submitting" @click="baseDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitBase">保存知识库</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="sourceDialogVisible" title="新增知识源" width="min(92vw, 620px)"
      :show-close="!submitting" :close-on-click-modal="!submitting" :close-on-press-escape="!submitting">
      <el-form label-position="top" :disabled="submitting" @submit.prevent>
        <el-form-item label="知识源编码">
          <el-input v-model="sourceForm.sourceCode" maxlength="128" placeholder="字母、数字、点、下划线和短横线" />
        </el-form-item>
        <el-form-item label="知识源名称">
          <el-input v-model="sourceForm.sourceName" maxlength="128" />
        </el-form-item>
        <el-form-item label="默认访问控制">
          <el-select v-model="sourceForm.aclMode" aria-label="默认访问控制" style="width: 100%">
            <el-option label="公开" value="PUBLIC" />
            <el-option label="受限" value="RESTRICTED" />
          </el-select>
        </el-form-item>
        <template v-if="sourceForm.aclMode === 'RESTRICTED'">
          <el-form-item label="受限主体编号">
            <el-input v-model="sourceForm.allowedSubjectIds" placeholder="多个用逗号分隔，例如：U-1001" />
          </el-form-item>
          <el-form-item label="受限渠道">
            <el-input v-model="sourceForm.allowedChannels" placeholder="多个用逗号分隔，例如：app" />
          </el-form-item>
        </template>
      </el-form>
      <template #footer>
        <el-button :disabled="submitting" @click="sourceDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitSource">保存知识源</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="syncDialogVisible" title="同步知识源" width="min(94vw, 720px)"
      :show-close="!submitting" :close-on-click-modal="!submitting" :close-on-press-escape="!submitting">
      <p class="hint">同步会校验检查点与质量门槛；失败时文档和检查点不变。重试请保持同一请求编号。</p>
      <el-form label-position="top" :disabled="submitting" @submit.prevent>
        <el-form-item label="当前检查点">
          <el-input :model-value="syncSource?.currentCheckpoint ?? '（首次同步为空）'" disabled />
        </el-form-item>
        <el-form-item label="新检查点">
          <el-input v-model="syncForm.checkpoint" maxlength="512" placeholder="必须与当前检查点不同" />
        </el-form-item>
        <el-form-item label="同步模式">
          <el-switch v-model="syncForm.fullSnapshot" active-text="全量快照" inactive-text="增量" />
        </el-form-item>
        <el-form-item label="预期文档总数（可选）">
          <el-input v-model="syncForm.expectedDocumentCount" type="number" min="0" max="10000" />
        </el-form-item>
        <el-form-item label="文档列表 JSON">
          <el-input v-model="syncForm.documentsText" type="textarea" :rows="10" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="submitting" @click="syncDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitSync">开始同步</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.managed-knowledge-page h1 { font-size: 20px; margin: 0 0 14px; }
.managed-knowledge-page h2 { font-size: 16px; margin: 22px 0 10px; }
.toolbar { display: flex; gap: 10px; margin: 16px 0; flex-wrap: wrap; }
.notice { color: #1f6f43; margin: 8px 0; }
.error { color: #b42318; margin: 8px 0; }
.hint { line-height: 1.5; color: #596577; }
</style>
