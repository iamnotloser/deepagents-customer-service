<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox, type FormInstance } from 'element-plus'
import { request } from '@/api/request'
import { emptyRuntimeForm, runtimeEditForm, runtimePayload, knowledgeOptionDisabled, type RuntimeItem, type SkillOption, type SystemToolOption, type KnowledgeOption } from '@/api/runtimeConfig'
import { useAuthStore } from '@/store/auth'
import AgentDraftTrialDrawer from './components/AgentDraftTrialDrawer.vue'
import { useAuthSubmissionScope } from '@/composables/useAuthSubmissionScope'

interface Draft { id: string; agentId: number | null; baseRevision: number | null; title: string;
  version: number; updatedAtMs: number; configuration: Record<string, unknown> | null }
interface McpOption { id: number; mcpName: string; status: number; approvedTools: string[] }
const props = defineProps<{ source?: RuntimeItem; openSeq: number }>()
const emit = defineEmits<{ published: [] }>()
const auth = useAuthStore()
const captureIdentity = useAuthSubmissionScope()
const trialVisible = ref(false)
const trialDraftId = ref('')
const trialTitle = ref('')
const visible = ref(false)
const busy = ref(false)
const formRef = ref<FormInstance>()
const form = reactive(emptyRuntimeForm())
const id = ref('')
const version = ref(0)
const target = ref<number | null>(null)
const baseRevision = ref<number | null>(null)
const models = ref<RuntimeItem[]>([])
const skills = ref<SkillOption[]>([])
const systemTools = ref<SystemToolOption[]>([])
const knowledge = ref<KnowledgeOption[]>([])
const mcps = ref<McpOption[]>([])
const optionsError = ref('')
const saved = ref('')
const listVisible = ref(false)
const listLoading = ref(false)
const listBusy = ref(false)
const listError = ref('')
const drafts = ref<Draft[]>([])
let editorEpoch = 0
let listEpoch = 0
const configuration = () => {
  const { revision: _revision, ...value } = runtimePayload('agent', form)
  return value
}
const signature = () => JSON.stringify(configuration())
const dirty = computed(() => signature() !== saved.value)
function editorScope() {
  const epoch = editorEpoch, current = captureIdentity()
  return () => current() && visible.value && epoch === editorEpoch
}
async function loadOptions() {
  const current = editorScope()
  optionsError.value = ''
  try {
    const [modelOptions, mcpOptions, skillOptions, toolOptions, knowledgeOptions] = await Promise.all([
      request<RuntimeItem[]>({ url: '/aiconfig/model-options', method: 'get' }),
      request<McpOption[]>({ url: '/aiconfig/mcp-options', method: 'get' }),
      request<SkillOption[]>({ url: '/aiconfig/skill-options', method: 'get' }),
      request<SystemToolOption[]>({ url: '/aiconfig/system-tool-options', method: 'get' }),
      request<KnowledgeOption[]>({ url: '/aiconfig/knowledge-base-options', method: 'get' }),
    ])
    if (current()) { models.value = modelOptions; mcps.value = mcpOptions; skills.value = skillOptions; systemTools.value = toolOptions; knowledge.value = knowledgeOptions }
  } catch { if (current()) optionsError.value = '模型或工具选项加载失败，请重试' }
}
function begin(source?: RuntimeItem, draft?: Draft) {
  editorEpoch++
  Object.assign(form, source ? runtimeEditForm(source) : emptyRuntimeForm(), draft?.configuration ?? {})
  id.value = draft?.id ?? crypto.randomUUID()
  version.value = draft?.version ?? 0
  target.value = draft ? draft.agentId : source?.id ?? null
  baseRevision.value = draft ? draft.baseRevision : source?.revision ?? null
  busy.value = false; saved.value = draft ? signature() : ''; visible.value = true
  void loadOptions()
}
async function save() {
  if (busy.value || !auth.hasPermission('agent:edit')) return
  const current = editorScope()
  const data = { expectedVersion: version.value, agentId: target.value, baseRevision: baseRevision.value,
    configuration: configuration() }
  busy.value = true
  try {
    const value = await request<Draft>({ url: `/aiconfig/agent-drafts/${id.value}`, method: 'put', data })
    if (current()) { version.value = value.version; saved.value = JSON.stringify(data.configuration); ElMessage.success('草稿已保存，正式客服配置未变更') }
  } catch { /* 保留输入，错误由请求层展示。 */ }
  finally { if (current()) busy.value = false }
}
async function publish() {
  if (busy.value || dirty.value || !version.value || !auth.hasPermission('agent:edit')) return
  const current = editorScope()
  busy.value = true
  try {
    if (!await formRef.value?.validate().catch(() => false) || !current()) return
    const result = await request<{ agentId: number; publishedRevision: number }>({
      url: `/aiconfig/agent-drafts/${id.value}/publish`, method: 'post', data: { expectedVersion: version.value },
    })
    if (current()) {
      ElMessage.success(`已发布正式配置 v${result.publishedRevision}`)
      visible.value = false; emit('published')
    }
  } catch { /* 冲突时保留个人草稿。 */ }
  finally { if (current()) busy.value = false }
}
async function loadList() {
  const epoch = ++listEpoch, current = captureIdentity()
  listLoading.value = true; listError.value = ''
  try {
    const value = await request<Draft[]>({ url: '/aiconfig/agent-drafts', method: 'get' })
    if (current() && listVisible.value && epoch === listEpoch) drafts.value = value
  } catch { if (current() && epoch === listEpoch) listError.value = '草稿加载失败，请重试' }
  finally { if (current() && epoch === listEpoch) listLoading.value = false }
}
function showTrial(row?: Draft) { trialDraftId.value = row?.id ?? id.value; trialTitle.value = row?.title ?? form.agentName; trialVisible.value = true }
function showList() { listVisible.value = true; drafts.value = []; void loadList() }
async function restore(row: Draft) {
  if (listBusy.value) return
  const epoch = listEpoch, current = captureIdentity()
  listBusy.value = true
  try {
    const value = await request<Draft>({ url: `/aiconfig/agent-drafts/${row.id}`, method: 'get' })
    if (current() && listVisible.value && epoch === listEpoch) { listVisible.value = false; begin(undefined, value) }
  } catch { /* 草稿仍留在服务端。 */ }
  finally { if (current()) listBusy.value = false }
}
async function remove(row: Draft) {
  if (listBusy.value) return
  const epoch = listEpoch, current = captureIdentity()
  listBusy.value = true
  try {
    await ElMessageBox.confirm(`确认删除个人草稿「${row.title}」？正式智能体不受影响。`, '删除草稿')
    if (!current() || !listVisible.value || epoch !== listEpoch) return
    await request({ url: `/aiconfig/agent-drafts/${row.id}`, method: 'delete', params: { expectedVersion: row.version } })
    if (current() && listVisible.value && epoch === listEpoch) await loadList()
  } catch { /* 用户取消或请求层已提示错误。 */ }
  finally { if (current()) listBusy.value = false }
}
watch(() => props.openSeq, value => { if (value) begin(props.source) })
watch(visible, value => { if (!value) { editorEpoch++; busy.value = false } })
watch(listVisible, value => { if (!value) { listEpoch++; listBusy.value = listLoading.value = false } })
watch([() => auth.token, () => auth.loginGeneration, () => auth.permissions.join('\0')], () => {
  editorEpoch++; listEpoch++; visible.value = listVisible.value = trialVisible.value = busy.value = false
  Object.assign(form, emptyRuntimeForm()); drafts.value = []; models.value = []; mcps.value = []; skills.value = []
  systemTools.value = []
  knowledge.value = []
})
</script>

<template>
  <div v-if="auth.hasPermission('agent:edit')" class="draft-toolbar">
    <el-button @click="begin()">新建草稿</el-button><el-button @click="showList">我的草稿</el-button>
    <span>草稿由本人保存，恢复不会影响正式客服，发布后才生效。</span>
  </div>
  <el-dialog v-model="visible" title="智能体草稿" width="min(94vw, 760px)" :show-close="!busy" :close-on-click-modal="!busy" :close-on-press-escape="!busy">
    <p>草稿版本：{{ version || '未保存' }} · {{ target ? `编辑智能体 #${target}，基于正式版本 v${baseRevision}` : '新建智能体' }}</p>
    <el-alert v-if="optionsError" type="error" :title="optionsError" :closable="false" /><el-button v-if="optionsError" @click="loadOptions">重试选项</el-button>
    <el-form ref="formRef" :model="form" label-position="top" :disabled="busy" @submit.prevent>
      <el-form-item label="智能体名称" prop="agentName" :rules="[{ required: true, whitespace: true, message: '发布前请填写名称' }]"><el-input v-model="form.agentName" maxlength="120" /></el-form-item>
      <el-form-item label="智能体编码" prop="agentCode" :rules="[{ required: true, pattern: /^[a-zA-Z0-9_-]+$/, message: '发布前请填写字母、数字、下划线或连字符编码' }]"><el-input v-model="form.agentCode" maxlength="80" /></el-form-item>
      <el-form-item label="绑定模型" prop="modelId" :rules="[{ required: true, message: '发布前请选择模型' }]"><el-select v-model="form.modelId" filterable><el-option v-for="model in models" :key="model.id" :value="model.id" :label="model.modelName" :disabled="!model.status" /></el-select></el-form-item>
      <el-form-item label="MCP 工具绑定"><el-select v-model="form.mcpIds" multiple filterable clearable placeholder="可选，先在 MCP 工具管理中采集并批准"><el-option v-for="mcp in mcps" :key="mcp.id" :value="mcp.id" :label="`${mcp.mcpName}（${mcp.approvedTools.length} 个只读工具）`" :disabled="!mcp.status || !mcp.approvedTools.length" /></el-select></el-form-item>
      <el-form-item label="Skill 绑定"><el-select v-model="form.skillIds" multiple filterable clearable :multiple-limit="8" placeholder="发布时固定当前版本"><el-option v-for="skill in skills" :key="skill.id" :value="skill.id" :label="`${skill.skillName} · ${skill.skillCode} v${skill.versionNo}`" :disabled="!skill.status || !skill.currentVersionId" /></el-select></el-form-item>
      <el-form-item label="知识库绑定"><el-select v-model="form.knowledgeBaseIds" multiple filterable clearable :multiple-limit="8" placeholder="发布时固定当前知识版本"><el-option v-for="base in knowledge" :key="base.id" :value="base.id" :label="`${base.name} · v${base.versionNo ?? '-'}（${base.documentCount} 篇）`" :disabled="knowledgeOptionDisabled(base)" /></el-select></el-form-item>
      <p>仅保存草稿不改变客服。发布时固定知识库当前版本并用于每轮自动召回，与全局公开发布独立。</p>
      <el-form-item label="系统工具绑定"><el-select v-model="form.systemToolIds" multiple clearable :multiple-limit="2" placeholder="可选，发布后生效"><el-option v-for="group in systemTools" :key="group.id" :value="group.id" :label="`${group.toolName}（${group.operationCount} 项${group.enabled ? '' : '，已停用'}）`" :disabled="!group.operationCount" /></el-select></el-form-item>
      <p>HTTP 工具含远端写操作；本地工具的令牌、密钥等输入会进入模型上下文。请按实际需要绑定。</p>
      <el-form-item label="补充系统指令"><el-input v-model="form.systemPrompt" type="textarea" :rows="5" maxlength="12000" /></el-form-item>
      <div class="parameters"><el-form-item label="Temperature（可留空）"><el-input-number v-model="form.temperature" :min="0" :max="2" :step="0.1" /></el-form-item>
        <el-form-item label="Top P（可留空）"><el-input-number v-model="form.topP" :min="0" :max="1" :step="0.1" /></el-form-item>
        <el-form-item label="最大输出 Token（可留空）"><el-input-number v-model="form.maxTokens" :min="1" :max="131072" :precision="0" /></el-form-item>
        <el-form-item label="执行递归上限"><el-input-number v-model="form.maxIters" :min="2" :max="100" :precision="0" /></el-form-item></div>
      <el-form-item label="启用"><el-switch v-model="form.status" :active-value="1" :inactive-value="0" /></el-form-item>
    </el-form>
    <p class="hint">可保存未填写完的草稿。发布前请先保存最新修改；发布会校验正式版本及绑定资源，并固定 Skill 的当前版本，不会自动设为默认客服。若该智能体已是默认客服，将从下次提问使用新配置。</p>
    <template #footer><el-button :disabled="busy || dirty || !version" @click="showTrial()">受控试用</el-button><el-button :disabled="busy" @click="visible = false">关闭</el-button><el-button :loading="busy" @click="save">保存草稿</el-button>
      <el-button type="primary" :loading="busy" :disabled="!version || dirty || !!optionsError" @click="publish">发布草稿</el-button></template>
  </el-dialog>
  <el-drawer v-model="listVisible" title="我的智能体草稿" size="min(94vw, 800px)">
    <p>只显示本人未发布草稿。删除和恢复均不修改正式配置。</p><el-alert v-if="listError" type="error" :title="listError" :closable="false" /><el-button :disabled="listBusy" @click="loadList">刷新草稿</el-button>
    <el-table v-loading="listLoading" :data="drafts"><el-table-column prop="title" label="名称" /><el-table-column prop="version" label="草稿版本" width="90" /><el-table-column prop="baseRevision" label="基于正式版本" width="110" />
      <el-table-column label="操作" width="230"><template #default="{ row }: { row: Draft }"><el-button link type="primary" :disabled="listBusy" @click="restore(row)">恢复</el-button><el-button link :disabled="listBusy" @click="showTrial(row)">受控试用</el-button><el-button link type="danger" :disabled="listBusy" @click="remove(row)">删除</el-button></template></el-table-column></el-table>
  </el-drawer>
  <AgentDraftTrialDrawer v-model="trialVisible" :draft-id="trialDraftId" :title="trialTitle" local-runtime />
</template>

<style scoped>
.draft-toolbar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin: 12px 0; }
.draft-toolbar span, .hint { color: #596577; line-height: 1.6; }.parameters { display: flex; gap: 18px; flex-wrap: wrap; }
</style>
