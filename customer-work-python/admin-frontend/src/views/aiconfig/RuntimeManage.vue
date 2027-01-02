<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox, type FormInstance } from 'element-plus'
import AgentDraftManager from './AgentDraftManager.vue'
import KnowledgeRetrievalLog from './KnowledgeRetrievalLog.vue'
import CrudLoadState from '@/components/CrudLoadState.vue'
import { useCrudPage } from '@/composables/useCrudPage'
import { useAuthSubmissionScope } from '@/composables/useAuthSubmissionScope'
import { useAuthStore } from '@/store/auth'
import { request } from '@/api/request'
import { emptyRuntimeForm, getSelection, pageRuntime, runtimeEditForm, runtimePayload, knowledgeOptionDisabled,
  type ConfigEvent, type SkillOption, type SystemToolOption, type KnowledgeOption, type RuntimeForm, type RuntimeItem, type RuntimeKind, type Selection } from '@/api/runtimeConfig'
import type { PageQuery } from '@/types/api'

const props = defineProps<{ kind: RuntimeKind }>()
const isModel = computed(() => props.kind === 'model')
const title = computed(() => isModel.value ? '模型' : '智能体')
const auth = useAuthStore()
const captureSubmission = useAuthSubmissionScope()
const canEdit = computed(() => auth.hasPermission(`${props.kind}:edit`))
const selection = ref<Selection>()
const selectionError = ref('')
const modelOptions = ref<RuntimeItem[]>([])
const mcpOptions = ref<{ id: number; mcpName: string; status: number; approvedTools: string[] }[]>([])
const skillOptions = ref<SkillOption[]>([])
const systemToolOptions = ref<SystemToolOption[]>([])
const knowledgeOptions = ref<KnowledgeOption[]>([])
const draftSource = ref<RuntimeItem>()
const draftOpenSeq = ref(0)
const retrievalAgent = ref<number>()
const retrievalOpenSeq = ref(0)
function showRetrievals(row: RuntimeItem) { retrievalAgent.value = row.id; retrievalOpenSeq.value++ }
const publications = ref<{ id: number; publishedRevision: number; configuration: unknown; publishedAtMs: number }[]>([])
const publicationsVisible = ref(false)
const optionsError = ref('')
const actionBusy = ref(false)
const actionMessage = ref('')
const eventsVisible = ref(false)
const events = ref<ConfigEvent[]>([])
const formRef = ref<FormInstance>()
const { loading, loadError, submitting, deletingId, list, total, query, dialogVisible, dialogMode, form,
  loadList, handleSearch, openCreate, openEdit, handleSubmit, handleDelete } = useCrudPage<RuntimeItem, PageQuery, RuntimeForm>({
  page: (params) => pageRuntime(props.kind, params),
  create: (data) => request({ url: `/aiconfig/${props.kind}`, method: 'post', data: runtimePayload(props.kind, data) }),
  update: (id, data) => request({ url: `/aiconfig/${props.kind}/${id}`, method: 'put', data: runtimePayload(props.kind, data) }),
  remove: (row) => request({ url: `/aiconfig/${props.kind}/${row.id}`, method: 'delete', params: { revision: row.revision } }),
  initQuery: () => ({ pageNum: 1, pageSize: 10, keyword: '' }),
  initForm: emptyRuntimeForm, toForm: runtimeEditForm, formRef,
  deleteConfirm: (row) => `确认删除「${row.agentName ?? row.modelName}」？默认配置或仍被引用的模型不能删除。`,
  beforeSubmit: (mode, data) => {
    if (!canEdit.value) return false
    if (isModel.value && mode === 'create' && !data.apiKey.trim()) {
      ElMessage.warning('请填写 API Key，或使用导入环境模型'); return false
    }
    return true
  },
})
async function loadContext() {
  const isCurrent = captureSubmission()
  try { const result = await getSelection(); if (isCurrent()) { selection.value = result; selectionError.value = '' } }
  catch { if (isCurrent()) selectionError.value = '运行配置加载失败，请刷新重试' }
  if (!isModel.value) {
    try {
      const [options, mcps, skills, systemTools, knowledge] = await Promise.all([request<RuntimeItem[]>({ url: '/aiconfig/model-options', method: 'get' }),
        request<typeof mcpOptions.value>({ url: '/aiconfig/mcp-options', method: 'get' }),
        request<SkillOption[]>({ url: '/aiconfig/skill-options', method: 'get' }),
        request<SystemToolOption[]>({ url: '/aiconfig/system-tool-options', method: 'get' }),
        request<KnowledgeOption[]>({ url: '/aiconfig/knowledge-base-options', method: 'get' })])
      if (isCurrent()) { modelOptions.value = options; mcpOptions.value = mcps; skillOptions.value = skills; systemToolOptions.value = systemTools; knowledgeOptions.value = knowledge; optionsError.value = '' }
    } catch { if (isCurrent()) optionsError.value = '模型、知识或工具选项加载失败，请刷新重试' }
  }
}
async function refresh() { await Promise.all([loadList(), loadContext()]) }
async function action(run: () => Promise<unknown>, success = '') {
  if (actionBusy.value) return
  const isCurrent = captureSubmission()
  actionBusy.value = true
  try { await run(); if (isCurrent()) { if (success) ElMessage.success(success); await refresh() } }
  catch { /* API 拦截器显示错误，保留当前数据供重试。 */ }
  finally { if (isCurrent()) actionBusy.value = false }
}
async function setDefault(row: RuntimeItem) {
  await action(() => request({ url: `/aiconfig/${props.kind}/${row.id}/default`, method: 'post', params: { revision: row.revision } }), '默认配置已更新')
}
async function restoreEnvironment() {
  if (!selection.value) return
  const revision = selection.value.revision
  const isCurrent = captureSubmission()
  try { await ElMessageBox.confirm('恢复 .env 配置后，将取消默认模型及默认客服智能体，从下次提问起生效。', '恢复环境配置') }
  catch { return }
  if (!isCurrent()) return
  await action(() => request({ url: '/aiconfig/runtime/environment', method: 'post', params: { revision } }), '已恢复环境配置')
}
async function testConnection(row: RuntimeItem) {
  const isCurrent = captureSubmission()
  try { await ElMessageBox.confirm('连接测试会发送一次小型模型请求，服务商可能计费。是否继续？', '测试连接') }
  catch { return }
  if (!isCurrent()) return
  await action(async () => {
    const result = await request<{ message: string }>({ url: `/aiconfig/model/${row.id}/test-connectivity`, method: 'post',
      params: { revision: row.revision }, timeout: 25000 })
    if (isCurrent()) actionMessage.value = result.message
  })
}
async function showEvents(row: RuntimeItem) {
  const isCurrent = captureSubmission()
  await action(async () => {
    const result = await request<ConfigEvent[]>({ url: `/aiconfig/${props.kind}/${row.id}/events`, method: 'get' })
    if (isCurrent()) { events.value = result; eventsVisible.value = true }
  })
}
async function showPublications(row: RuntimeItem) {
  const current = captureSubmission()
  await action(async () => {
    const value = await request<typeof publications.value>({ url: `/aiconfig/agent/${row.id}/publications`, method: 'get' })
    if (current()) { publications.value = value; publicationsVisible.value = true }
  })
}
function openDraft(row: RuntimeItem) { draftSource.value = row; draftOpenSeq.value++ }
watch(dialogVisible, (open) => { if (!open) form.apiKey = '' })
watch([() => auth.token, () => auth.loginGeneration, () => auth.permissions.join('\0')], () => {
  form.apiKey = ''; eventsVisible.value = false; events.value = []; selection.value = undefined
  modelOptions.value = []; mcpOptions.value = []; skillOptions.value = []; publications.value = []; publicationsVisible.value = false; actionMessage.value = ''; actionBusy.value = false
  systemToolOptions.value = []
  knowledgeOptions.value = []
})
onMounted(refresh)
</script>

<template>
  <div class="page runtime-manage-page">
    <KnowledgeRetrievalLog v-if="!isModel && auth.hasPermission('knowledge-base:view')" :agent-id="retrievalAgent" :open-seq="retrievalOpenSeq" />
    <el-card>
      <h1>{{ title }}管理</h1>
      <el-alert v-if="isModel" type="info" :closable="false" show-icon
        title="支持 OpenAI 兼容接口。API Key 加密保存，编辑留空保留原密钥。连接测试仅验证回复，不能证明工具调用能力。" />
      <el-alert v-else type="info" :closable="false" show-icon
        title="默认客服智能体的模型、补充指令和参数从下次提问起生效；订单、售后等工具沿用当前客服能力与用户权限。" />
      <p v-if="selection" class="selection" data-testid="runtime-selection">
        当前默认客服：{{ selection.agentId ? `智能体 #${selection.agentId}` : selection.modelId ? `默认模型 #${selection.modelId}` : '.env 环境模型' }}。
        <span v-if="selection.agentId">默认模型用于未指定智能体的场景。</span>
        <span v-if="!selection.agentId && !selection.modelId && !selection.environmentConfigured">环境模型尚未配置。</span>
      </p>
      <el-alert v-if="selectionError || optionsError" :title="selectionError || optionsError" type="error" :closable="false" />
      <el-alert v-if="actionMessage" :title="actionMessage" type="info" closable @close="actionMessage = ''" />
      <div class="toolbar">
        <el-input v-model="query.keyword" :aria-label="`搜索${title}`" placeholder="按名称或编码搜索" clearable @keyup.enter="handleSearch" @clear="handleSearch" />
        <el-button @click="handleSearch">搜索</el-button><el-button @click="refresh">刷新</el-button>
        <el-button v-if="canEdit" type="primary" @click="openCreate">新建{{ title }}</el-button>
        <el-button v-if="isModel && canEdit" :loading="actionBusy" @click="action(() => request({ url: '/aiconfig/model/import-env', method: 'post' }), '已导入环境模型；默认配置保持原状')">导入环境模型</el-button>
        <el-button v-if="auth.hasPermission('model:edit')" :disabled="!selection || actionBusy || !selection.environmentConfigured" @click="restoreEnvironment">恢复环境配置</el-button>
      </div>
      <AgentDraftManager v-if="!isModel" :source="draftSource" :open-seq="draftOpenSeq" @published="refresh" />
      <CrudLoadState :error="loadError" :has-stale-data="list.length > 0" :loading="loading" @retry="refresh" />
      <el-table v-loading="loading" :data="list" :empty-text="loadError ? '加载失败，请重试' : `暂无${title}`">
        <el-table-column :prop="isModel ? 'modelName' : 'agentName'" label="名称" min-width="140" />
        <el-table-column :prop="isModel ? 'deploymentCode' : 'agentCode'" label="编码" min-width="140" />
        <el-table-column :prop="isModel ? 'model' : 'modelName'" :label="isModel ? '接口模型名' : '绑定模型'" min-width="140" />
        <el-table-column v-if="isModel" prop="baseUrl" label="API 地址" min-width="190" show-overflow-tooltip />
        <el-table-column v-if="!isModel" label="固定 Skill 版本" min-width="180"><template #default="{ row }: { row: RuntimeItem }"><span v-if="!row.skillBindings?.length">未绑定</span><el-tag v-for="skill in row.skillBindings" :key="skill.id">{{ skill.skillCode }} v{{ skill.versionNo }}</el-tag></template></el-table-column>
        <el-table-column v-if="!isModel" label="系统工具绑定" min-width="180"><template #default="{ row }: { row: RuntimeItem }"><span v-if="!row.systemToolBindings?.length">未绑定</span><el-tag v-for="group in row.systemToolBindings" :key="group.id">{{ group.toolName }}</el-tag></template></el-table-column>
        <el-table-column v-if="!isModel" label="固定知识版本" min-width="180"><template #default="{ row }: { row: RuntimeItem }"><span v-if="!row.knowledgeBindings?.length">未绑定</span><el-tag v-for="base in row.knowledgeBindings" :key="base.id">{{ base.name }} v{{ base.versionNo }}</el-tag></template></el-table-column>
        <el-table-column v-if="isModel" label="密钥来源" min-width="110"><template #default="{ row }">{{ row.credentialSource === 'ENV' ? '环境变量' : '加密存储' }}</template></el-table-column>
        <el-table-column label="状态" width="110"><template #default="{ row }"><el-tag :type="row.status ? 'success' : 'info'">{{ row.status ? '启用' : '停用' }}</el-tag><el-tag v-if="row.isDefault">默认</el-tag></template></el-table-column>
        <el-table-column v-if="isModel" label="连接测试" min-width="135"><template #default="{ row }">{{ row.testStatus === 'PASS' ? '通过' : row.testStatus === 'FAIL' ? '失败' : '未测试' }}<span v-if="row.latencyMs != null"> · {{ row.latencyMs }}ms</span></template></el-table-column>
        <el-table-column label="操作" min-width="275" fixed="right"><template #default="{ row }: { row: RuntimeItem }">
          <el-button v-if="canEdit" link type="primary" :disabled="actionBusy" @click="openEdit(row)">编辑</el-button>
          <el-button v-if="canEdit" link type="primary" :disabled="!row.status || row.isDefault || actionBusy" @click="setDefault(row)">{{ isModel ? '设为默认模型' : '设为默认客服' }}</el-button>
          <el-button v-if="isModel && canEdit" link type="primary" :disabled="!row.status || actionBusy" @click="testConnection(row)">测试连接</el-button>
          <el-button v-if="!isModel && canEdit" link type="primary" :disabled="actionBusy" @click="openDraft(row)">创建草稿</el-button>
          <el-button v-if="!isModel" link :disabled="actionBusy" @click="showPublications(row)">发布记录</el-button>
          <el-button v-if="!isModel && auth.hasPermission('knowledge-base:view')" link :disabled="actionBusy" @click="showRetrievals(row)">检索记录</el-button>
          <el-button link :disabled="actionBusy" @click="showEvents(row)">记录</el-button>
          <el-button v-if="canEdit" link type="danger" :loading="deletingId === row.id" :disabled="row.isDefault || actionBusy" @click="handleDelete(row)">删除</el-button>
        </template></el-table-column>
      </el-table>
      <el-pagination v-model:current-page="query.pageNum" v-model:page-size="query.pageSize" :total="total" layout="total, prev, pager, next" @current-change="loadList" />
    </el-card>
    <el-dialog v-model="dialogVisible" :title="`${dialogMode === 'create' ? '新建' : '编辑'}${title}`" width="min(92vw, 720px)" :show-close="!submitting" :close-on-click-modal="!submitting" :close-on-press-escape="!submitting">
      <el-form ref="formRef" :model="form" label-position="top" :disabled="submitting" @submit.prevent>
        <template v-if="isModel">
          <el-form-item label="模型名称" prop="modelName" :rules="[{ required: true, whitespace: true, message: '请填写名称' }]"><el-input v-model="form.modelName" maxlength="120" /></el-form-item>
          <el-form-item label="部署编码" prop="deploymentCode" :rules="[{ required: true, pattern: /^[a-zA-Z0-9_-]+$/, message: '使用字母、数字、下划线或连字符' }]"><el-input v-model="form.deploymentCode" maxlength="80" /></el-form-item>
          <el-form-item label="接口模型名" prop="model" :rules="[{ required: true, whitespace: true, message: '请填写接口实际模型名' }]"><el-input v-model="form.model" maxlength="128" /></el-form-item>
          <el-form-item label="API Base URL" prop="baseUrl" :rules="[{ required: true, whitespace: true, message: '请填写接口地址' }]"><el-input v-model="form.baseUrl" maxlength="512" placeholder="https://your-api.example/v1" /></el-form-item>
          <el-form-item label="API Key"><el-input v-model="form.apiKey" type="password" autocomplete="new-password" maxlength="4096" :placeholder="dialogMode === 'edit' ? '留空保留原密钥；不会回填' : '填写自己的 API Key'" /></el-form-item>
        </template>
        <template v-else>
          <el-form-item label="智能体名称" prop="agentName" :rules="[{ required: true, whitespace: true, message: '请填写名称' }]"><el-input v-model="form.agentName" maxlength="120" /></el-form-item>
          <el-form-item label="智能体编码" prop="agentCode" :rules="[{ required: true, pattern: /^[a-zA-Z0-9_-]+$/, message: '使用字母、数字、下划线或连字符' }]"><el-input v-model="form.agentCode" maxlength="80" /></el-form-item>
          <el-form-item label="绑定模型" prop="modelId" :rules="[{ required: true, message: '请选择模型' }]"><el-select v-model="form.modelId" filterable placeholder="请先在模型管理中创建模型"><el-option v-for="model in modelOptions" :key="model.id" :value="model.id" :label="`${model.modelName}${model.status ? '' : '（停用）'}`" :disabled="!model.status" /></el-select></el-form-item>
          <el-form-item label="MCP 工具绑定"><el-select v-model="form.mcpIds" multiple filterable clearable placeholder="先采集并批准 MCP 工具"><el-option v-for="mcp in mcpOptions" :key="mcp.id" :value="mcp.id" :label="`${mcp.mcpName}（${mcp.approvedTools.length} 个只读工具）`" :disabled="!mcp.status || !mcp.approvedTools.length" /></el-select></el-form-item>
          <el-form-item label="Skill 绑定"><el-select v-model="form.skillIds" multiple filterable clearable :multiple-limit="8" placeholder="保存时固定当前版本"><el-option v-for="skill in skillOptions" :key="skill.id" :value="skill.id" :label="`${skill.skillName} · ${skill.skillCode} v${skill.versionNo}`" :disabled="!skill.status || !skill.currentVersionId" /></el-select></el-form-item>
          <el-form-item label="补充系统指令"><el-input v-model="form.systemPrompt" type="textarea" :rows="5" maxlength="12000" show-word-limit placeholder="补充客服口吻、业务说明等；基础客服事实约束和工具权限仍会保留" /></el-form-item>
          <el-form-item label="知识库绑定"><el-select v-model="form.knowledgeBaseIds" multiple filterable clearable :multiple-limit="8" placeholder="保存时固定当前知识版本"><el-option v-for="base in knowledgeOptions" :key="base.id" :value="base.id" :label="`${base.name} · v${base.versionNo ?? '-'}（${base.documentCount} 篇）`" :disabled="knowledgeOptionDisabled(base)" /></el-select></el-form-item>
          <p class="hint">绑定后每轮只检索这些知识库的固定版本及公共本地 FAQ。保存会使当前版本对本智能体生效，与全局公开发布独立；文档停用、删除和权限限制仍实时生效。</p>
          <el-form-item label="系统工具绑定"><el-select v-model="form.systemToolIds" multiple clearable :multiple-limit="2" placeholder="可选，按需要授予工具能力"><el-option v-for="group in systemToolOptions" :key="group.id" :value="group.id" :label="`${group.toolName}（${group.operationCount} 项${group.enabled ? '' : '，已停用'}）`" :disabled="!group.operationCount" /></el-select></el-form-item>
          <p class="hint">HTTP 工具包含远端写操作；本地工具的令牌、密钥等输入会进入模型上下文。请按实际需要绑定，停用后不能执行。</p>
          <div class="parameters">
            <el-form-item label="Temperature（可留空）"><el-input-number v-model="form.temperature" :min="0" :max="2" :step="0.1" /></el-form-item>
            <el-form-item label="Top P（可留空）"><el-input-number v-model="form.topP" :min="0" :max="1" :step="0.1" /></el-form-item>
            <el-form-item label="最大输出 Token（可留空）"><el-input-number v-model="form.maxTokens" :min="1" :max="131072" :precision="0" /></el-form-item>
            <el-form-item label="执行递归上限"><el-input-number v-model="form.maxIters" :min="2" :max="100" :precision="0" /></el-form-item>
          </div>
          <p class="hint">参数留空时使用接口默认值。模型须支持工具调用；递归上限限制执行步数，不等同于业务任务数。MCP 仅执行已批准的只读工具，连接或契约变化后需重新绑定；Skill 使用固定版本并按需读取，附属脚本不会自动执行。子智能体和渠道绑定待实现。</p>
        </template>
        <el-form-item label="启用"><el-switch v-model="form.status" :active-value="1" :inactive-value="0" /></el-form-item>
        <p class="hint">保存不会自动切换默认客服。若正在使用此配置，修改将影响下一次提问。</p>
      </el-form>
      <template #footer><el-button :disabled="submitting" @click="dialogVisible = false">取消</el-button><el-button type="primary" :loading="submitting" @click="handleSubmit">保存{{ title }}</el-button></template>
    </el-dialog>
    <el-drawer v-model="publicationsVisible" title="智能体发布记录" size="min(94vw, 780px)"><p>正式发布快照，不包含模型或 MCP 密钥；此处暂不支持一键回滚。</p><el-empty v-if="!publications.length" description="暂无草稿发布记录" /><el-collapse><el-collapse-item v-for="publication in publications" :key="publication.id" :title="`正式版本 v${publication.publishedRevision} · ${new Date(publication.publishedAtMs).toLocaleString()}`"><pre style="white-space:pre-wrap;overflow-wrap:anywhere">{{ JSON.stringify(publication.configuration, null, 2) }}</pre></el-collapse-item></el-collapse></el-drawer>
    <el-drawer v-model="eventsVisible" title="配置操作记录" size="min(90vw, 620px)">
      <p>记录操作者、动作和配置版本；不保存 API Key、提供商错误详情或模型输出。</p>
      <el-table :data="events"><el-table-column prop="actorId" label="操作者" /><el-table-column prop="action" label="动作" /><el-table-column prop="revision" label="版本" /><el-table-column label="时间"><template #default="{ row }">{{ new Date(row.createdAtMs).toLocaleString() }}</template></el-table-column></el-table>
    </el-drawer>
  </div>
</template>

<style scoped>
h1 { font-size: 20px; margin: 0 0 14px; }
.toolbar { display: flex; gap: 10px; margin: 16px 0; flex-wrap: wrap; }
.toolbar .el-input { width: 240px; max-width: 100%; }
.selection, .hint { color: #596577; line-height: 1.6; }
.parameters { display: flex; gap: 18px; flex-wrap: wrap; }
.el-pagination { margin-top: 16px; }
</style>
