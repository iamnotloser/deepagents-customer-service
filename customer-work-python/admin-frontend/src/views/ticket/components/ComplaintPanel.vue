<script setup lang="ts">
import { ref } from 'vue'
import { request } from '@/api/request'
import { usePagedList } from '@/composables/usePagedList'
import { useAuthStore } from '@/store/auth'
import CrudLoadState from '@/components/CrudLoadState.vue'
import AfterSalesActionDialog, { type AfterSalesAction } from './AfterSalesActionDialog.vue'

interface Complaint {
  id: string
  sessionId: string
  orderId: string | null
  content: string
  status: 'PROCESSING' | 'RESOLVED'
  createdAtMs: number
  handledBy: string | null
  resolution: string | null
}
interface Query { status: string; pageNum: number; pageSize: number }
const auth = useAuthStore()
const action = ref<AfterSalesAction | null>(null)
const { loading, loadError, list, total, query, loadList, handleSearch } = usePagedList<Complaint, Query>({
  initQuery: () => ({ status: 'PROCESSING', pageNum: 1, pageSize: 10 }),
  page: async (params) => {
    const data = await request<{ items: Complaint[]; total: number }>({ url: '/complaints/admin', method: 'get', params })
    return { list: data.items, total: data.total }
  },
})
function openResolve(row: Complaint) {
  action.value = {
    title: '登记投诉处理结果', target: `投诉 ${row.id}`,
    effect: '保存后客户可查看处理结果，请填写已完成的处理情况。',
    confirmText: '保存处理结果', permission: 'user-ticket:resolve',
    noteLabel: '处理结果', noteRequired: true,
    submit: ({ note }) => request({ url: `/complaints/admin/${encodeURIComponent(row.id)}/resolve`, method: 'post', data: { note } }),
  }
}
void loadList()
</script>

<template>
  <section aria-label="投诉处理">
    <div class="filters">
      <el-select v-model="query.status" aria-label="投诉状态" @change="handleSearch">
        <el-option label="待处理" value="PROCESSING" />
        <el-option label="已处理" value="RESOLVED" />
        <el-option label="全部" value="" />
      </el-select>
      <el-button :loading="loading" @click="loadList">刷新</el-button>
    </div>
    <CrudLoadState :error="loadError" :has-stale-data="list.length > 0" :loading="loading" @retry="loadList" />
    <el-table v-loading="loading" :data="list" :empty-text="loadError ? '暂时无法加载' : '暂无投诉'">
      <el-table-column label="投诉编号 / 会话" min-width="190">
        <template #default="{ row }: { row: Complaint }"><div>{{ row.id }}</div><small>{{ row.sessionId }}</small></template>
      </el-table-column>
      <el-table-column label="订单" min-width="120">
        <template #default="{ row }: { row: Complaint }">{{ row.orderId || '未关联订单' }}</template>
      </el-table-column>
      <el-table-column label="投诉内容" min-width="180" prop="content" />
      <el-table-column label="状态与处理结果" min-width="180">
        <template #default="{ row }: { row: Complaint }">
          <div>{{ row.status === 'RESOLVED' ? '已处理' : '待处理' }}</div>
          <div v-if="row.resolution">{{ row.resolution }}</div>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="95" fixed="right">
        <template #default="{ row }: { row: Complaint }">
          <el-button v-if="row.status === 'PROCESSING' && auth.hasPermission('user-ticket:resolve')"
            link type="primary" @click="openResolve(row)">登记处理</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-model:current-page="query.pageNum" :page-size="query.pageSize" :total="total"
      layout="total, prev, pager, next" @current-change="loadList" />
    <AfterSalesActionDialog :action="action" @close="action = null" @done="loadList" />
  </section>
</template>

<style scoped>
.filters { display: flex; gap: 12px; margin-bottom: 12px; }
.filters .el-select { width: 160px; }
.el-pagination { margin-top: 16px; }
</style>
