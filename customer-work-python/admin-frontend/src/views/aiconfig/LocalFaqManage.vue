<script setup lang="ts">
import { onMounted, ref } from 'vue'
import type { FormInstance } from 'element-plus'
import { request } from '@/api/request'
import CrudLoadState from '@/components/CrudLoadState.vue'
import { useCrudPage } from '@/composables/useCrudPage'
import { useAuthStore } from '@/store/auth'
import type { PageQuery, PageResult } from '@/types/api'

interface Faq { id: number; question: string; answer: string; keywords: string | null; source: string | null;
  enabled: boolean; revision: number; updatedAtMs: number }
interface Form { question: string; answer: string; keywords: string; source: string; enabled: boolean;
  revision: number; requestId: string }
const auth = useAuthStore()
const formRef = ref<FormInstance>()
const { loading, loadError, submitting, deletingId, list, total, query, dialogVisible, dialogMode, form,
  loadList, handleSearch, openCreate, openEdit, handleSubmit, handleDelete } = useCrudPage<Faq, PageQuery, Form>({
  page: (params) => request<PageResult<Faq>>({ url: '/ops/local-faq', method: 'get', params }),
  create: (data) => request({ url: '/ops/local-faq', method: 'post', data }),
  update: (id, data) => request({ url: `/ops/local-faq/${id}`, method: 'put', data }),
  remove: (row) => request({ url: `/ops/local-faq/${row.id}`, method: 'delete', params: { revision: row.revision } }),
  initQuery: () => ({ pageNum: 1, pageSize: 10, keyword: '' }),
  initForm: () => ({ question: '', answer: '', keywords: '', source: '', enabled: false,
    revision: 1, requestId: crypto.randomUUID() }),
  toForm: (row) => ({ question: row.question, answer: row.answer, keywords: row.keywords ?? '', source: row.source ?? '',
    enabled: row.enabled, revision: row.revision, requestId: crypto.randomUUID() }),
  deleteConfirm: (row) => `确认删除「${row.question}」？删除后客服将不能再检索，后台仍保留原记录及审计日志。`,
  formRef,
})
onMounted(loadList)
</script>

<template>
  <div class="page local-faq-page">
    <el-card>
      <h1>本地 FAQ</h1>
      <el-alert type="warning" :closable="false" show-icon
        title="启用的内容会直接用于演示客服回答。请核对答案与来源；此处不提供文档知识库、版本发布或真实业务接入。" />
      <div class="toolbar">
        <el-input v-model="query.keyword" aria-label="搜索 FAQ" placeholder="按问题或关键词搜索" clearable
          @keyup.enter="handleSearch" @clear="handleSearch" />
        <el-button type="primary" @click="handleSearch">搜索</el-button>
        <el-button v-if="auth.hasPermission('local-faq:edit')" type="primary" @click="openCreate">新建 FAQ</el-button>
      </div>
      <CrudLoadState :error="loadError" :has-stale-data="list.length > 0" :loading="loading" @retry="loadList" />
      <el-table v-loading="loading" :data="list" :empty-text="loadError ? '加载失败，请重试' : '暂无 FAQ'">
        <el-table-column prop="question" label="问题" min-width="180" show-overflow-tooltip />
        <el-table-column prop="answer" label="答案" min-width="220" show-overflow-tooltip />
        <el-table-column prop="keywords" label="关键词" min-width="130" show-overflow-tooltip />
        <el-table-column prop="source" label="来源" min-width="120" show-overflow-tooltip />
        <el-table-column label="状态" width="95"><template #default="{ row }: { row: Faq }">
          <el-tag :type="row.enabled ? 'success' : 'info'">{{ row.enabled ? '启用' : '停用' }}</el-tag>
        </template></el-table-column>
        <el-table-column v-if="auth.hasPermission('local-faq:edit')" label="操作" width="130" fixed="right">
          <template #default="{ row }: { row: Faq }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" :loading="deletingId === row.id" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="query.pageNum" v-model:page-size="query.pageSize" :total="total"
        layout="total, prev, pager, next" @current-change="loadList" />
    </el-card>
    <el-dialog v-model="dialogVisible" :title="dialogMode === 'create' ? '新建 FAQ' : '编辑 FAQ'" width="min(90vw, 680px)"
      :show-close="!submitting" :close-on-click-modal="!submitting" :close-on-press-escape="!submitting">
      <p class="hint">启用后立即参与客服检索。若提交结果不确定，请先刷新列表核对，再决定是否重新新建。</p>
      <el-form ref="formRef" :model="form" label-position="top" :disabled="submitting" @submit.prevent>
        <el-form-item label="问题" prop="question" :rules="[{ required: true, whitespace: true, message: '请填写问题' }]">
          <el-input v-model="form.question" maxlength="300" show-word-limit />
        </el-form-item>
        <el-form-item label="答案" prop="answer" :rules="[{ required: true, whitespace: true, message: '请填写答案' }]">
          <el-input v-model="form.answer" type="textarea" :rows="5" maxlength="20000" show-word-limit />
        </el-form-item>
        <el-form-item label="关键词"><el-input v-model="form.keywords" maxlength="255" placeholder="多个关键词用逗号分隔" /></el-form-item>
        <el-form-item label="来源"><el-input v-model="form.source" maxlength="255" placeholder="例如：演示客服手册" /></el-form-item>
        <el-form-item label="启用"><el-switch v-model="form.enabled" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="submitting" @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">保存 FAQ</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.local-faq-page h1 { font-size: 20px; margin: 0 0 14px; }
.toolbar { display: flex; gap: 10px; margin: 16px 0; flex-wrap: wrap; }
.toolbar .el-input { width: 240px; max-width: 100%; }
.el-pagination { margin-top: 16px; }
.hint { line-height: 1.5; color: #596577; }
</style>
