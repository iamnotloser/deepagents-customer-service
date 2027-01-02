<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { request } from '@/api/request'
import { useAuthStore } from '@/store/auth'
import { useAuthSubmissionScope } from '@/composables/useAuthSubmissionScope'

interface KnowledgeBase { id: number; name: string; status: number; revision: number;
  createdAtMs: number; updatedAtMs: number }
interface Acl { mode: 'PUBLIC' | 'RESTRICTED'; allowedSubjectTypes: string[]; allowedSubjectIds: string[];
  allowedChannels: string[] }
interface KnowledgeSource { id: number; knowledgeBaseId: number; sourceCode: string; sourceName: string;
  sourceType: string; status: number; defaultAcl: Acl; freshnessSlaMinutes: number; qualityThreshold: string;
  currentCheckpoint: string | null; lastSuccessfulSyncAtMs: number | null; revision: number }
interface KnowledgeVersion { id: number; versionNo: number; documentCount: number; snapshotHash: string;
  createdAtMs: number; published: boolean; retrievalMode?: string;
  vectorIndex?: { id: number; status: string; chunkCount: number; errorCode: string | null } | null }
interface SyncRun { id: number; sourceId: number; requestId: string; syncMode: string; status: string;
  checkpointBefore: string | null; checkpointAfter: string; receivedCount: number; upsertedCount: number;
  deletedCount: number; unchangedCount: number; activeDocumentCount: number; duplicateContentCount: number;
  qualityScore: string; knowledgeBaseVersionId: number; snapshotHash: string; published: boolean;
  createdAtMs: number }
interface PublishCheck { versionId: number; versionNo: number; searchableDocumentCount: number;
  skippedDocumentCount: number; ready: boolean }
interface Projection { id: number; baseId: number; versionId: number; versionNo: number | null;
  projectedDocumentCount: number; skippedDocumentCount: number; projectedBy: string; projectedAtMs: number;
  revision: number }
interface VersionDocument { documentId: number; sourceId: number; externalId: string; revisionId: number;
  operation: string; title: string | null; contentHash: string | null; sourceUri: string | null;
  sourceVersion: string | null; aclMode: string | null; projectable: boolean }
interface DocumentPreview extends VersionDocument { versionId: number; title: string; content: string;
  truncated: boolean }

const root = '/ops/managed-knowledge'
const auth = useAuthStore()
const captureIdentity = useAuthSubmissionScope()
const loadError = ref('')
const loading = ref(false)
const submitting = ref(false)
const bases = ref<KnowledgeBase[]>([])
const selectedBaseId = ref<number | null>(null)
const sources = ref<KnowledgeSource[]>([])
const versions = ref<KnowledgeVersion[]>([])
const projections = ref<Projection[]>([])
const selectedSourceId = ref<number | null>(null)
const runs = ref<SyncRun[]>([])
const message = ref('')
const publishCheckVisible = ref(false)
const publishCheck = ref<PublishCheck | null>(null)
const publishCheckLoading = ref(false)
const publishCheckTarget = ref<KnowledgeVersion | null>(null)
const publishingId = ref<number | null>(null)
const indexingId = ref<number | null>(null)
const docsDialogVisible = ref(false)
const docsVersion = ref<KnowledgeVersion | null>(null)
const docs = ref<VersionDocument[]>([])
const docsTotal = ref(0)
const docsPage = ref(1)
const docsLoading = ref(false)
const previewVisible = ref(false)
const previewLoading = ref(false)
const preview = ref<DocumentPreview | null>(null)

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

async function buildVectorIndex(version: KnowledgeVersion) {
  if (!canSync.value || !selectedBase.value?.status || indexingId.value !== null) return
  const current = captureIdentity(), baseId = selectedBaseId.value
  try { await ElMessageBox.confirm('将该版本文档发送到已配置的向量服务，可能产生费用。构建不会改变智能体已有绑定，是否继续？', '构建向量索引') }
  catch { return }
  if (!current() || baseId !== selectedBaseId.value) return
  indexingId.value = version.id
  try {
    await request({ url: `${root}/bases/${baseId}/versions/${version.id}/vector-index`, method: 'post', timeout: 150000 })
    if (current() && baseId === selectedBaseId.value) {
      message.value = '向量索引构建完成，重新保存或发布智能体后才会绑定此索引'
      await loadBaseDetail()
    }
  } catch {
    if (current() && baseId === selectedBaseId.value) { message.value = '构建未确认成功，请刷新版本状态后再决定是否重试'; await loadBaseDetail() }
  } finally { if (current()) indexingId.value = null }
}

async function toggleStatus(source?: KnowledgeSource) {
  const base = selectedBase.value
  if (!base || submitting.value || !canEdit.value) return
  const current = captureIdentity(), baseId = base.id
  const row = source ?? base, status = row.status === 1 ? 0 : 1
  submitting.value = true
  try {
    await ElMessageBox.confirm(`${status ? '启用' : '停用'}${source ? '知识源' : '知识库'}「${source?.sourceName ?? base.name}」？停用后已有智能体也不能读取其中资料。`, '变更知识状态')
    if (!current() || baseId !== selectedBaseId.value) return
    await request({ url: `${root}/bases/${baseId}${source ? `/sources/${source.id}` : ''}/status`, method: 'patch',
      data: { expectedRevision: row.revision, status } })
    if (current() && baseId === selectedBaseId.value) { message.value = status ? '已启用' : '已停用，实时检索已受限'; await loadBases() }
  } catch { /* 用户取消或全局请求层已提示；不改变旧数据。 */ }
  finally { if (current()) submitting.value = false }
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
  projections.value = []
  selectedSourceId.value = null
  runs.value = []
  if (selectedBaseId.value === null) return
  const baseId = selectedBaseId.value
  const [sourceList, versionList, projectionList] = await Promise.all([
    request<KnowledgeSource[]>({ url: `${root}/bases/${baseId}/sources`, method: 'get' }),
    request<KnowledgeVersion[]>({ url: `${root}/bases/${baseId}/versions`, method: 'get' }),
    request<Projection[]>({ url: `${root}/bases/${baseId}/projections`, method: 'get' }),
  ])
  if (baseId !== selectedBaseId.value) return
  sources.value = sourceList
  versions.value = versionList
  projections.value = projectionList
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
    message.value = '同步完成，已生成新的知识库版本快照（尚未全局发布，可在智能体中独立绑定）'
    await loadBaseDetail()
    selectedSourceId.value = source.id
    await loadRuns()
  } catch {
    // 全局拦截器已提示；保留对话框与请求编号便于重试
  } finally {
    submitting.value = false
  }
}

async function openPublishCheck(version: KnowledgeVersion) {
  publishCheckTarget.value = version
  publishCheck.value = null
  publishCheckVisible.value = true
  publishCheckLoading.value = true
  try {
    publishCheck.value = await request<PublishCheck>({
      url: `${root}/bases/${selectedBaseId.value}/versions/${version.id}/publish-check`, method: 'get',
    })
  } catch {
    publishCheckVisible.value = false
    message.value = '加载发布前检查失败，请重试'
  } finally {
    publishCheckLoading.value = false
  }
}

async function publishVersion(version: KnowledgeVersion) {
  try {
    await ElMessageBox.confirm(
      `发布会用版本 ${version.versionNo} 的公开文档替换当前客服检索副本，受限或已删除的文档不会进入检索。确认发布？`,
      '确认发布知识库版本', { type: 'warning', confirmButtonText: '确认发布', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  publishingId.value = version.id
  try {
    const result = await request<Projection>({
      url: `${root}/bases/${selectedBaseId.value}/versions/${version.id}/publish`, method: 'post',
    })
    message.value = `发布完成：进入检索 ${result.projectedDocumentCount} 篇，跳过 ${result.skippedDocumentCount} 篇`
    await loadBaseDetail()
  } catch {
    // 全局拦截器已提示
  } finally {
    publishingId.value = null
  }
}

async function loadVersionDocuments() {
  if (selectedBaseId.value === null || !docsVersion.value) return
  docsLoading.value = true
  try {
    const result = await request<{ pageNum: number; pageSize: number; total: number; list: VersionDocument[] }>({
      url: `${root}/bases/${selectedBaseId.value}/versions/${docsVersion.value.id}/documents`, method: 'get',
      params: { pageNum: docsPage.value, pageSize: 10 },
    })
    docs.value = result.list
    docsTotal.value = result.total
  } catch {
    message.value = '加载版本文档失败，请重试'
  } finally {
    docsLoading.value = false
  }
}

async function openVersionDocuments(version: KnowledgeVersion) {
  docsVersion.value = version
  docsPage.value = 1
  docsDialogVisible.value = true
  await loadVersionDocuments()
}

async function openPreview(row: VersionDocument) {
  if (!docsVersion.value) return
  preview.value = null
  previewVisible.value = true
  previewLoading.value = true
  try {
    preview.value = await request<DocumentPreview>({
      url: `${root}/bases/${selectedBaseId.value}/versions/${docsVersion.value.id}/documents/${row.revisionId}/preview`,
      method: 'get',
    })
  } catch {
    previewVisible.value = false
    message.value = '加载文档原文失败，请重试'
  } finally {
    previewLoading.value = false
  }
}

onMounted(loadBases)
</script>

<template>
  <div class="page managed-knowledge-page">
    <el-card>
      <h1>知识库（本地同步）</h1>
      <el-alert type="warning" :closable="false" show-icon
        title="本地 PUSH 同步保存不可变版本。全局发布仅包含公开文档；智能体可独立绑定固定版本并按客户身份校验文档权限。当前为字面检索，未接向量库或外部知识服务。" />
      <div class="toolbar">
        <el-select v-model="selectedBaseId" aria-label="选择知识库" placeholder="选择知识库" style="width: 240px"
          @change="changeBase">
          <el-option v-for="item in bases" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
        <el-button @click="loadBases">刷新</el-button>
        <el-button v-if="canEdit" type="primary" @click="openBaseDialog">新建知识库</el-button>
        <el-button v-if="canEdit && selectedBase" :disabled="submitting" @click="toggleStatus()">{{ selectedBase.status === 1 ? '停用知识库' : '启用知识库' }}</el-button>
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
        <el-table-column label="操作" width="230" fixed="right">
          <template #default="{ row }: { row: KnowledgeSource }">
            <el-button link type="primary" @click="selectedSourceId = row.id; changeSource()">同步记录</el-button>
            <el-button v-if="canSync" link type="primary" :disabled="row.status !== 1 || selectedBase?.status !== 1 || submitting" @click="openSyncDialog(row)">同步</el-button>
            <el-button v-if="canEdit" link :disabled="submitting" @click="toggleStatus(row)">{{ row.status === 1 ? '停用知识源' : '启用知识源' }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="canEdit && selectedBase" class="toolbar">
        <el-button :disabled="selectedBase.status !== 1 || submitting" @click="openSourceDialog">新增知识源</el-button>
      </div>

      <h2>版本快照</h2>
      <p class="hint">向量检索需单独配置知识 Embedding、构建版本索引，再保存或发布智能体。未启用时保留字面检索；构建中和失败的索引不能用于发布。</p>
      <p v-if="projections.length" class="hint">
        当前全局公开检索版本：版本 {{ projections[0].versionNo }}，公开文档 {{ projections[0].projectedDocumentCount }} 篇，
        跳过 {{ projections[0].skippedDocumentCount }} 篇，发布于 {{ formatTime(projections[0].projectedAtMs) }}。
      </p>
      <el-table :data="versions" empty-text="暂无版本快照">
        <el-table-column prop="versionNo" label="版本号" width="90" />
        <el-table-column prop="documentCount" label="文档数" width="90" />
        <el-table-column prop="snapshotHash" label="快照摘要" min-width="220" show-overflow-tooltip />
        <el-table-column label="创建时间" min-width="170">
          <template #default="{ row }: { row: KnowledgeVersion }">{{ formatTime(row.createdAtMs) }}</template>
        </el-table-column>
        <el-table-column label="发布状态" width="100">
          <template #default="{ row }: { row: KnowledgeVersion }">
            <el-tag :type="row.published ? 'success' : 'info'">{{ row.published ? '已发布' : '未发布' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="向量索引" min-width="130"><template #default="{ row }: { row: KnowledgeVersion }">{{ row.retrievalMode === 'LITERAL' || !row.retrievalMode ? '未启用' : row.retrievalMode === 'CONFIG_REQUIRED' ? '待配置' : row.vectorIndex?.status === 'READY' ? `就绪 · ${row.vectorIndex.chunkCount} 块` : row.vectorIndex?.status === 'BUILDING' ? '构建中' : row.vectorIndex?.status === 'FAILED' ? '构建失败' : '未构建' }}</template></el-table-column>
        <el-table-column label="操作" width="330" fixed="right">
          <template #default="{ row }: { row: KnowledgeVersion }">
            <el-button v-if="canSync && row.retrievalMode === 'VECTOR'" link :loading="indexingId === row.id" :disabled="indexingId !== null || !selectedBase?.status || row.vectorIndex?.status === 'READY'" @click="buildVectorIndex(row)">{{ row.vectorIndex?.status === 'FAILED' ? '重试构建' : '构建索引' }}</el-button>
            <el-button link type="primary" @click="openVersionDocuments(row)">文档</el-button>
            <el-button link type="primary" @click="openPublishCheck(row)">发布前检查</el-button>
            <el-button v-if="canEdit" link type="primary" :loading="publishingId === row.id"
              @click="publishVersion(row)">发布</el-button>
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
    <el-dialog v-model="publishCheckVisible" title="发布前检查" width="min(90vw, 520px)">
      <p v-if="publishCheckLoading">正在核对版本文档...</p>
      <template v-else-if="publishCheck">
        <p>版本 {{ publishCheck.versionNo }}：可进入客服检索 {{ publishCheck.searchableDocumentCount }} 篇，
          跳过 {{ publishCheck.skippedDocumentCount }} 篇（受限、已删除或当前修订不可用）。</p>
        <el-alert v-if="publishCheck.ready" type="success" :closable="false"
          title="存在可检索的公开文档，可以发布。" />
        <el-alert v-else type="warning" :closable="false"
          title="没有可进入客服检索的公开文档，发布后检索副本将为空。" />
      </template>
      <template #footer>
        <el-button @click="publishCheckVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="docsDialogVisible"
      :title="`版本文档${docsVersion ? `（版本 ${docsVersion.versionNo}）` : ''}`" width="min(94vw, 820px)">
      <el-table v-loading="docsLoading" :data="docs" empty-text="该版本没有文档">
        <el-table-column prop="externalId" label="外部编号" min-width="120" show-overflow-tooltip />
        <el-table-column prop="title" label="标题" min-width="180" show-overflow-tooltip />
        <el-table-column prop="aclMode" label="访问控制" width="100" />
        <el-table-column label="可投影" width="90">
          <template #default="{ row }: { row: VersionDocument }">
            <el-tag :type="row.projectable ? 'success' : 'info'">{{ row.projectable ? '可检索' : '跳过' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="110">
          <template #default="{ row }: { row: VersionDocument }">
            <el-button link type="primary" @click="openPreview(row)">查看原文</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="docsPage" :page-size="10" :total="docsTotal"
        layout="total, prev, pager, next" @current-change="loadVersionDocuments" />
      <template #footer>
        <el-button @click="docsDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewVisible" :title="preview?.title || '文档原文'" width="min(92vw, 720px)">
      <p v-if="previewLoading">正在加载原文...</p>
      <template v-else-if="preview">
        <p class="hint">外部编号：{{ preview.externalId }}；访问控制：{{ preview.aclMode }}；
          来源版本：{{ preview.sourceVersion ?? '-' }}</p>
        <pre class="preview-content">{{ preview.content }}</pre>
        <p v-if="preview.truncated" class="hint">内容超过预览上限，仅展示前 4000 个字符。</p>
      </template>
      <template #footer>
        <el-button @click="previewVisible = false">关闭</el-button>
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
.preview-content { white-space: pre-wrap; word-break: break-word; max-height: 50vh; overflow: auto;
  background: #f6f8fa; padding: 12px; border-radius: 6px; }
</style>
