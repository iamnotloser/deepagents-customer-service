import { expect, test } from './fixtures/adminTestFixture'

test('管理员可创建、编辑和删除 FAQ，失败重试沿用请求编号', async ({ page }) => {
  await page.route('**/api/auth/permissions', (route) => route.fulfill({ json: {
    code: 0, data: ['local-faq:view', 'local-faq:edit'],
  } }))
  let row: Record<string, unknown> | null = null
  const requestIds: string[] = []
  let createAttempts = 0
  await page.route('**/api/ops/local-faq**', (route) => {
    const req = route.request()
    if (req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>
      requestIds.push(String(body.requestId))
      createAttempts++
      if (createAttempts === 1) return route.fulfill({ json: { code: 50000, message: '暂时不可用', data: null } })
      row = { ...body, id: 1, revision: 1, updatedAtMs: 1 }
      return route.fulfill({ json: { code: 0, data: row } })
    }
    if (req.method() === 'PUT') {
      row = { ...req.postDataJSON(), id: 1, revision: 2, updatedAtMs: 2 }
      return route.fulfill({ json: { code: 0, data: row } })
    }
    if (req.method() === 'DELETE') {
      expect(new URL(req.url()).searchParams.get('revision')).toBe('2')
      row = null
      return route.fulfill({ json: { code: 0, data: null } })
    }
    return route.fulfill({ json: { code: 0, data: { pageNum: 1, pageSize: 10, total: row ? 1 : 0, list: row ? [row] : [] } } })
  })
  await page.goto('/aiconfig/local-faq')
  await page.getByRole('button', { name: '新建 FAQ' }).click()
  const dialog = page.getByRole('dialog', { name: '新建 FAQ' })
  await dialog.getByLabel('问题').fill('物流在哪里')
  await dialog.getByLabel('答案').fill('请查看订单物流记录')
  await dialog.getByLabel('关键词').fill('物流,快递')
  await dialog.getByLabel('来源').fill('演示客服手册')
  await dialog.locator('.el-switch').click()
  await dialog.getByRole('button', { name: '保存 FAQ' }).click()
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: '保存 FAQ' }).click()
  await expect(dialog).not.toBeVisible()
  expect(requestIds).toHaveLength(2)
  expect(requestIds[0]).toBe(requestIds[1])
  await expect(page.locator('.el-table__body tr:visible').filter({ hasText: '物流在哪里' })).toContainText('启用')
  await page.getByRole('button', { name: '编辑' }).click()
  const edit = page.getByRole('dialog', { name: '编辑 FAQ' })
  await edit.getByLabel('答案').fill('以实际物流记录为准')
  await edit.getByRole('button', { name: '保存 FAQ' }).click()
  await expect(edit).not.toBeVisible()
  await expect(page.locator('.el-table__body tr:visible')).toContainText('以实际物流记录为准')
  await page.getByRole('button', { name: '删除' }).click()
  await expect(page.locator('.el-message-box')).toContainText('后台仍保留原记录及审计日志')
  await page.locator('.el-message-box').getByRole('button', { name: '确定' }).click()
  await expect(page.getByText('暂无 FAQ')).toBeVisible()
})

test('只读账号没有新增或编辑入口', async ({ page }) => {
  await page.route('**/api/auth/permissions', (route) => route.fulfill({ json: { code: 0, data: ['local-faq:view'] } }))
  await page.route('**/api/ops/local-faq**', (route) => route.fulfill({ json: { code: 0, data: {
    pageNum: 1, pageSize: 10, total: 1, list: [{ id: 2, question: '只读内容', answer: '答案',
      keywords: '', source: '', enabled: true, revision: 1, updatedAtMs: 1 }],
  } } }))
  await page.goto('/aiconfig/local-faq')
  await expect(page.getByText('只读内容')).toBeVisible()
  await expect(page.getByRole('button', { name: '新建 FAQ' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '编辑' })).toHaveCount(0)
})
