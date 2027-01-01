<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { ElMessage, type FormInstance } from 'element-plus'
import { request } from '@/api/request'
import CrudLoadState from '@/components/CrudLoadState.vue'
import { useCrudPage } from '@/composables/useCrudPage'
import { useAuthStore } from '@/store/auth'
import { useAuthSubmissionScope } from '@/composables/useAuthSubmissionScope'
import type { PageQuery, PageResult } from '@/types/api'

interface McpTool { name: string; description: string; readOnly: boolean; inputSchema: Record<string, unknown> }
interface Mcp { id: number; mcpName: string; url: string; description: string; status: number; revision: number;
  credentialConfigured: boolean; contractHash: string | null; tools: McpTool[]; approvedTools: string[] }
interface Form { mcpName: string; url: string; description: string; apiKey: string; clearCredential: boolean; status: number; revision: number }
interface Call { id: string; toolName: string; status: string; errorCode: string | null; sessionId: string; startedAtMs: number }
const auth = useAuthStore()
const captureSubmission = useAuthSubmissionScope()
const formRef = ref<FormInstance>()
const busy = ref(false)
const selected = ref<Mcp>()
const toolsVisible = ref(false)
const approved = ref<string[]>([])
const calls = ref<Call[]>([])
const callsVisible = ref(false)
const { loading, loadError, submitting, deletingId, list, total, query, dialogVisible, dialogMode, form,
  loadList, handleSearch, openCreate, openEdit, handleSubmit, handleDelete } = useCrudPage<Mcp, PageQuery, Form>({
  page: params => request<PageResult<Mcp>>({ url: '/aiconfig/mcp', method: 'get', params }),
  create: data => request({ url: '/aiconfig/mcp', method: 'post', data }),
  update: (id, data) => request({ url: `/aiconfig/mcp/${id}`, method: 'put', data }),
  remove: row => request({ url: `/aiconfig/mcp/${row.id}`, method: 'delete', params: { revision: row.revision } }),
  initQuery: () => ({ pageNum: 1, pageSize: 10, keyword: '' }),
  initForm: () => ({ mcpName: '', url: '', description: '', apiKey: '', clearCredential: false, status: 0, revision: 1 }),
  toForm: row => ({ mcpName: row.mcpName, url: row.url, description: row.description, apiKey: '',
    clearCredential: false, status: row.status, revision: row.revision }), formRef,
  beforeSubmit: () => auth.hasPermission('mcp:edit'),
  deleteConfirm: row => `确认删除「${row.mcpName}」？仍被智能体引用的 MCP 不能删除。`,
})
async function run(action: () => Promise<void>) {
  if (busy.value) return
  const current = captureSubmission()
  busy.value = true
  try { await action() } catch { /* 请求层显示错误。 */ }
  finally { if (current()) busy.value = false }
}
function showTools(row: Mcp) { selected.value = row; approved.value = [...row.approvedTools]; toolsVisible.value = true }
async function capture(row: Mcp) {
  const current = captureSubmission()
  await run(async () => {
    const value = await request<Mcp>({ url: `/aiconfig/mcp/${row.id}/test-connectivity`, method: 'post',
      params: { revision: row.revision }, timeout: 30000 })
    if (current()) { showTools(value); await loadList() }
  })
}
async function approve() {
  const row = selected.value
  if (!row) return
  const current = captureSubmission()
  const names = [...approved.value]
  await run(async () => {
    const value = await request<Mcp>({ url: `/aiconfig/mcp/${row.id}/approved-tools`, method: 'put',
      data: { revision: row.revision, toolNames: names } })
    if (current()) {
      if (toolsVisible.value && selected.value?.id === row.id) showTools(value)
      ElMessage.success('批准名单已保存；已有智能体需重新绑定后生效'); await loadList()
    }
  })
}
async function showCalls(row: Mcp) {
  const current = captureSubmission()
  await run(async () => {
    const value = await request<Call[]>({ url: `/aiconfig/mcp/${row.id}/calls`, method: 'get' })
    if (current()) { calls.value = value; callsVisible.value = true }
  })
}
watch(dialogVisible, open => { if (!open) form.apiKey = '' })
watch([() => auth.token, () => auth.loginGeneration, () => auth.permissions.join('\0')], () => {
  toolsVisible.value = callsVisible.value = busy.value = false; selected.value = undefined
  approved.value = []; calls.value = []; form.apiKey = ''
})
onMounted(loadList)
</script>

<template>
  <div class="page mcp-runtime-page"><el-card>
    <h1>MCP 工具管理</h1>
    <el-alert type="info" :closable="false" show-icon title="先登记 Streamable HTTP 服务，再采集工具并批准只读工具，最后在智能体中绑定。采集只读取工具目录，不执行业务工具。" />
    <p class="hint">连接、密钥或工具契约变更后，旧绑定停止调用，需要重新绑定。远端服务仍须根据服务端注入的客户身份执行数据归属校验。</p>
    <div class="toolbar"><el-input v-model="query.keyword" aria-label="搜索 MCP" placeholder="按名称搜索" clearable @keyup.enter="handleSearch" @clear="handleSearch" />
      <el-button @click="handleSearch">搜索</el-button><el-button @click="loadList">刷新</el-button>
      <el-button v-if="auth.hasPermission('mcp:edit')" type="primary" :disabled="busy" @click="openCreate">新建 MCP</el-button></div>
    <CrudLoadState :error="loadError" :has-stale-data="list.length > 0" :loading="loading" @retry="loadList" />
    <el-table v-loading="loading" :data="list" :empty-text="loadError ? '加载失败，请重试' : '暂无 MCP 服务'">
      <el-table-column prop="mcpName" label="名称" min-width="130" /><el-table-column prop="url" label="服务 URL" min-width="180" show-overflow-tooltip />
      <el-table-column label="密钥" width="95"><template #default="{ row }">{{ row.credentialConfigured ? '已配置' : '无认证' }}</template></el-table-column>
      <el-table-column label="状态" width="90"><template #default="{ row }"><el-tag :type="row.status ? 'success' : 'info'">{{ row.status ? '启用' : '停用' }}</el-tag></template></el-table-column>
      <el-table-column label="工具" min-width="140"><template #default="{ row }">已采集 {{ row.tools.length }} · 已批准 {{ row.approvedTools.length }}</template></el-table-column>
      <el-table-column prop="revision" label="版本" width="70" />
      <el-table-column label="操作" min-width="310" fixed="right"><template #default="{ row }: { row: Mcp }">
        <el-button v-if="auth.hasPermission('mcp:edit')" link type="primary" :disabled="busy" @click="openEdit(row)">编辑</el-button>
        <el-button v-if="auth.hasPermission('mcp:edit')" link type="primary" :disabled="busy" @click="capture(row)">采集工具</el-button>
        <el-button link :disabled="busy" @click="showTools(row)">工具名单</el-button><el-button link :disabled="busy" @click="showCalls(row)">调用记录</el-button>
        <el-button v-if="auth.hasPermission('mcp:edit')" link type="danger" :disabled="busy" :loading="deletingId === row.id" @click="handleDelete(row)">删除</el-button>
      </template></el-table-column>
    </el-table>
    <el-pagination v-model:current-page="query.pageNum" v-model:page-size="query.pageSize" :total="total" layout="total, prev, pager, next" @current-change="loadList" />
  </el-card>
  <el-dialog v-model="dialogVisible" :title="dialogMode === 'create' ? '新建 MCP' : '编辑 MCP'" width="min(92vw, 680px)" :show-close="!submitting" :close-on-click-modal="!submitting" :close-on-press-escape="!submitting">
    <el-form ref="formRef" :model="form" label-position="top" :disabled="submitting" @submit.prevent>
      <el-form-item label="MCP 名称" prop="mcpName" :rules="[{ required: true, whitespace: true, message: '请填写名称' }]"><el-input v-model="form.mcpName" maxlength="120" /></el-form-item>
      <el-form-item label="服务 URL" prop="url" :rules="[{ required: true, whitespace: true, message: '请填写 Streamable HTTP 地址' }]"><el-input v-model="form.url" maxlength="512" placeholder="https://your-service.example/mcp" /></el-form-item>
      <el-form-item label="说明"><el-input v-model="form.description" type="textarea" maxlength="1000" /></el-form-item>
      <el-form-item label="Bearer Key"><el-input v-model="form.apiKey" type="password" autocomplete="new-password" maxlength="4096" placeholder="可留空；编辑时留空保留原密钥" /></el-form-item>
      <el-checkbox v-if="dialogMode === 'edit'" v-model="form.clearCredential">清除原密钥，改为无认证</el-checkbox>
      <el-form-item label="启用"><el-switch v-model="form.status" :active-value="1" :inactive-value="0" /></el-form-item>
    </el-form>
    <template #footer><el-button :disabled="submitting" @click="dialogVisible = false">取消</el-button><el-button type="primary" :loading="submitting" @click="handleSubmit">保存 MCP</el-button></template>
  </el-dialog>
  <el-drawer v-model="toolsVisible" title="MCP 工具名单" size="min(94vw, 760px)">
    <template v-if="selected"><h2>{{ selected.mcpName }}</h2><p class="hint">批准名单由管理员确认。远端的只读标记不等于服务端已完成权限校验；未知或写工具本阶段不能批准。</p>
      <el-checkbox-group v-model="approved" :disabled="busy || !auth.hasPermission('mcp:edit')"><div v-for="tool in selected.tools" :key="tool.name" class="tool">
        <el-checkbox :value="tool.name" :disabled="!tool.readOnly">{{ tool.name }} · {{ tool.readOnly ? '只读' : '写入或未知' }}</el-checkbox>
        <p>{{ tool.description }}</p><details><summary>输入契约</summary><pre>{{ JSON.stringify(tool.inputSchema, null, 2) }}</pre></details>
      </div></el-checkbox-group>
      <el-empty v-if="!selected.tools.length" description="请先采集工具" />
      <el-button v-if="auth.hasPermission('mcp:edit')" type="primary" :loading="busy" @click="approve">保存批准名单</el-button>
    </template>
  </el-drawer>
  <el-drawer v-model="callsVisible" title="MCP 调用记录" size="min(94vw, 780px)"><p class="hint">最近 100 次调用，仅记录工具、版本、会话和结果状态，不保存参数、结果正文或密钥。</p>
    <el-table :data="calls"><el-table-column prop="toolName" label="工具" /><el-table-column prop="status" label="结果" /><el-table-column prop="errorCode" label="原因分类" /><el-table-column prop="sessionId" label="会话" /><el-table-column label="时间"><template #default="{ row }">{{ new Date(row.startedAtMs).toLocaleString() }}</template></el-table-column></el-table>
  </el-drawer></div>
</template>

<style scoped>
h1 { font-size: 20px; margin: 0 0 14px; }.toolbar { display: flex; gap: 10px; margin: 16px 0; flex-wrap: wrap; }
.toolbar .el-input { width: 240px; max-width: 100%; }.hint { color: #596577; line-height: 1.6; }
.el-pagination { margin-top: 16px; }.tool { padding: 12px 0; border-bottom: 1px solid #ddd; }pre { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
