import { expect, test } from './fixtures/adminTestFixture'

test('管理员可创建知识库、知识源、同步并发布版本，失败重试沿用请求编号', async ({ page }) => {
  await page.route('**/api/auth/permissions', (route) => route.fulfill({ json: {
    code: 0, data: ['knowledge-base:view', 'knowledge-base:edit', 'knowledge-base:source-sync'],
  } }))
  const now = 1767225600000
  let base: Record<string, unknown> | null = null
  let source: Record<string, unknown> | null = null
  let projection: Record<string, unknown> | null = null
  const versions: Record<string, unknown>[] = []
  const runs: Record<string, unknown>[] = []
  const baseRequestIds: string[] = []
  const syncBodies: Record<string, unknown>[] = []
  let baseAttempts = 0
  let syncAttempts = 0
  const versionDocument = { documentId: 3, sourceId: 2, externalId: 'doc-1', revisionId: 30,
    operation: 'UPSERT', title: '退货政策', contentHash: 'content-hash', sourceUri: null,
    sourceVersion: null, aclMode: 'PUBLIC', projectable: true }
  await page.route('**/api/ops/managed-knowledge**', (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.replace('/api/ops/managed-knowledge', '')
    if (path === '/bases' && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>
      baseRequestIds.push(String(body.requestId))
      baseAttempts++
      if (baseAttempts === 1) return route.fulfill({ json: { code: 50000, message: '暂时不可用', data: null } })
      base = { id: 1, name: body.name, status: 1, revision: 1, createdAtMs: now, updatedAtMs: now }
      return route.fulfill({ json: { code: 0, data: base } })
    }
    if (path === '/bases') {
      return route.fulfill({ json: { code: 0, data: base ? [base] : [] } })
    }
    if (path === '/bases/1/sources' && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>
      source = { id: 2, knowledgeBaseId: 1, sourceCode: body.sourceCode, sourceName: body.sourceName,
        sourceType: 'PUSH', status: 1, defaultAcl: body.defaultAcl, freshnessSlaMinutes: 1440,
        qualityThreshold: '0.8000', currentCheckpoint: null, lastSuccessfulSyncAtMs: null, revision: 1 }
      return route.fulfill({ json: { code: 0, data: source } })
    }
    if (path === '/bases/1/sources') {
      return route.fulfill({ json: { code: 0, data: source ? [source] : [] } })
    }
    if (path === '/bases/1/sources/2/sync' && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>
      syncBodies.push(body)
      syncAttempts++
      if (syncAttempts === 1) return route.fulfill({ json: { code: 40000, message: '检查点已变化，请刷新后重试', data: null } })
      const version = { id: 10, versionNo: 1, documentCount: 1, snapshotHash: 'hash-1', createdAtMs: now, published: false }
      versions.unshift(version)
      const run = { id: 20, sourceId: 2, requestId: body.requestId, syncMode: 'FULL', status: 'SUCCEEDED',
        checkpointBefore: null, checkpointAfter: body.checkpoint, receivedCount: 1, upsertedCount: 1,
        deletedCount: 0, unchangedCount: 0, activeDocumentCount: 1, duplicateContentCount: 0,
        qualityScore: '1.0000', knowledgeBaseVersionId: 10, snapshotHash: 'hash-1', published: false, createdAtMs: now }
      runs.unshift(run)
      source = { ...source!, currentCheckpoint: body.checkpoint, lastSuccessfulSyncAtMs: now, revision: 2 }
      return route.fulfill({ json: { code: 0, data: run } })
    }
    if (path === '/bases/1/versions') {
      return route.fulfill({ json: { code: 0, data: versions } })
    }
    if (path === '/bases/1/projections') {
      return route.fulfill({ json: { code: 0, data: projection ? [projection] : [] } })
    }
    if (path === '/bases/1/versions/10/publish-check') {
      return route.fulfill({ json: { code: 0, data: { versionId: 10, versionNo: 1,
        searchableDocumentCount: 1, skippedDocumentCount: 0, ready: true } } })
    }
    if (path === '/bases/1/versions/10/publish' && req.method() === 'POST') {
      projection = { id: 40, baseId: 1, versionId: 10, versionNo: 1, projectedDocumentCount: 1,
        skippedDocumentCount: 0, projectedBy: 'admin', projectedAtMs: now, revision: 1 }
      versions[0] = { ...versions[0], published: true }
      return route.fulfill({ json: { code: 0, data: projection } })
    }
    if (path === '/bases/1/versions/10/documents') {
      return route.fulfill({ json: { code: 0, data: { pageNum: 1, pageSize: 10, total: 1,
        list: [versionDocument] } } })
    }
    if (path === '/bases/1/versions/10/documents/30/preview') {
      return route.fulfill({ json: { code: 0, data: { ...versionDocument, versionId: 10, content: '签收后 7 天内可申请退货。',
        truncated: false } } })
    }
    if (path === '/bases/1/sources/2/runs') {
      return route.fulfill({ json: { code: 0, data: runs } })
    }
    return route.fulfill({ json: { code: 40400, message: '未登记接口', data: null } })
  })
  await page.goto('/aiconfig/managed-knowledge')
  await expect(page.getByText('发布后仅公开且未删除的文档会进入本地客服字面检索', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: '新建知识库' }).click()
  const baseDialog = page.getByRole('dialog', { name: '新建知识库' })
  await baseDialog.getByLabel('知识库名称').fill('售后知识')
  await baseDialog.getByRole('button', { name: '保存知识库' }).click()
  await expect(baseDialog).toBeVisible()
  await baseDialog.getByRole('button', { name: '保存知识库' }).click()
  await expect(baseDialog).not.toBeVisible()
  expect(baseRequestIds).toHaveLength(2)
  expect(baseRequestIds[0]).toBe(baseRequestIds[1])
  await page.getByRole('button', { name: '新增知识源' }).click()
  const sourceDialog = page.getByRole('dialog', { name: '新增知识源' })
  await sourceDialog.getByLabel('知识源编码').fill('orders')
  await sourceDialog.getByLabel('知识源名称').fill('订单知识')
  await sourceDialog.getByRole('button', { name: '保存知识源' }).click()
  await expect(sourceDialog).not.toBeVisible()
  await expect(page.locator('.el-table__body tr:visible').filter({ hasText: 'orders' })).toContainText('订单知识')
  await page.getByRole('button', { name: '同步', exact: true }).click()
  const syncDialog = page.getByRole('dialog', { name: '同步知识源' })
  await syncDialog.getByLabel('新检查点').fill('v1')
  await syncDialog.getByLabel('预期文档总数（可选）').fill('1')
  const documents = JSON.stringify([
    { operation: 'UPSERT', externalId: 'doc-1', title: '退货政策', content: '签收后 7 天内可申请退货。' },
  ])
  await syncDialog.getByLabel('文档列表 JSON').fill(documents)
  await syncDialog.getByRole('button', { name: '开始同步' }).click()
  await expect(syncDialog).toBeVisible()
  await syncDialog.getByRole('button', { name: '开始同步' }).click()
  await expect(syncDialog).not.toBeVisible()
  expect(syncBodies).toHaveLength(2)
  expect(syncBodies[0].requestId).toBe(syncBodies[1].requestId)
  expect(syncBodies[1]).toMatchObject({ expectedCheckpoint: null, checkpoint: 'v1', fullSnapshot: true,
    expectedDocumentCount: 1, documents: [{ operation: 'UPSERT', externalId: 'doc-1' }] })
  await expect(page.getByText('同步完成，已生成新的知识库版本快照（尚未发布到客服检索）')).toBeVisible()
  await expect(page.locator('.el-table__body tr:visible').filter({ hasText: 'hash-1' })).toContainText('未发布')
  const runRow = page.locator('.el-table__body tr:visible').filter({ hasText: 'FULL' })
  await expect(runRow).toContainText('v1')
  await expect(runRow).toContainText('1.0000')
  await page.getByRole('button', { name: '发布前检查' }).click()
  const checkDialog = page.getByRole('dialog', { name: '发布前检查' })
  await expect(checkDialog).toContainText('可进入客服检索 1 篇')
  await checkDialog.getByRole('button', { name: '关闭', exact: true }).click()
  await page.getByRole('button', { name: '文档', exact: true }).click()
  const docsDialog = page.getByRole('dialog', { name: /版本文档/ })
  await expect(docsDialog).toContainText('退货政策')
  await docsDialog.getByRole('button', { name: '查看原文' }).click()
  const previewDialog = page.getByRole('dialog', { name: '退货政策' })
  await expect(previewDialog).toContainText('签收后 7 天内可申请退货。')
  await previewDialog.getByRole('button', { name: '关闭', exact: true }).click()
  await docsDialog.getByRole('button', { name: '关闭', exact: true }).click()
  await page.getByRole('button', { name: '发布', exact: true }).click()
  await expect(page.locator('.el-message-box')).toContainText('受限或已删除的文档不会进入检索')
  await page.locator('.el-message-box').getByRole('button', { name: '确认发布' }).click()
  await expect(page.getByText('发布完成：进入检索 1 篇，跳过 0 篇')).toBeVisible()
  await expect(page.locator('.el-table__body tr:visible').filter({ hasText: 'hash-1' })).toContainText('已发布')
  await expect(page.getByText('当前客服检索版本：版本 1，公开文档 1 篇', { exact: false })).toBeVisible()
})

test('只读账号没有新建、同步和发布入口', async ({ page }) => {
  await page.route('**/api/auth/permissions', (route) => route.fulfill({ json: {
    code: 0, data: ['knowledge-base:view'],
  } }))
  await page.route('**/api/ops/managed-knowledge**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/sources')) return route.fulfill({ json: { code: 0, data: [{
      id: 2, knowledgeBaseId: 1, sourceCode: 'orders', sourceName: '只读知识源', sourceType: 'PUSH', status: 1,
      defaultAcl: { mode: 'PUBLIC', allowedSubjectTypes: [], allowedSubjectIds: [], allowedChannels: [] },
      freshnessSlaMinutes: 1440, qualityThreshold: '0.8000', currentCheckpoint: null,
      lastSuccessfulSyncAtMs: null, revision: 1 }] } })
    if (path.endsWith('/versions')) return route.fulfill({ json: { code: 0, data: [{ id: 10, versionNo: 1,
      documentCount: 1, snapshotHash: 'hash-1', createdAtMs: 1, published: false,
      retrievalMode: 'VECTOR', vectorIndex: null }] } })
    if (path.endsWith('/projections') || path.endsWith('/runs')) return route.fulfill({ json: { code: 0, data: [] } })
    return route.fulfill({ json: { code: 0, data: [{ id: 1, name: '只读知识库', status: 1, revision: 1,
      createdAtMs: 1, updatedAtMs: 1 }] } })
  })
  await page.goto('/aiconfig/managed-knowledge')
  await expect(page.getByText('只读知识源')).toBeVisible()
  await expect(page.getByRole('button', { name: '新建知识库' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '新增知识源' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '同步', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '构建索引', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '发布', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '同步记录' })).toBeVisible()
  await expect(page.getByRole('button', { name: '发布前检查' })).toBeVisible()
  await expect(page.getByRole('button', { name: '文档', exact: true })).toBeVisible()
})
