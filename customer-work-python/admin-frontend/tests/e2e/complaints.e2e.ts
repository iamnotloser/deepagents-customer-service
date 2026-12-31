import { test, expect } from './fixtures/adminTestFixture'
import { deskFixture } from './fixtures/serviceDeskFixture'

test('坐席查看投诉并登记处理结果，未填写结果不能提交', async ({ page }) => {
  await deskFixture(page)
  await page.route('**/api/auth/permissions', (route) => route.fulfill({ json: {
    code: 0, data: ['user-ticket:view', 'user-ticket:resolve'],
  } }))
  const writes: unknown[] = []
  await page.route('**/api/complaints/admin**', (route) => {
    if (route.request().method() === 'POST') {
      writes.push(route.request().postDataJSON())
      return route.fulfill({ json: { code: 0, data: {} } })
    }
    return route.fulfill({ json: { code: 0, data: { total: 1, items: [{
      id: 'CP-123', sessionId: 'session-1', orderId: null, content: '收到破损商品', status: 'PROCESSING',
      createdAtMs: 1, handledBy: null, resolution: null,
    }] } } })
  })
  await page.goto('/ticket/user-ticket')
  await page.getByRole('button', { name: '投诉处理' }).click()
  await expect(page.getByText('收到破损商品')).toBeVisible()
  await page.getByRole('button', { name: '登记处理' }).click()
  const dialog = page.getByRole('dialog', { name: '登记投诉处理结果' })
  await dialog.getByRole('button', { name: '保存处理结果' }).click()
  await expect(dialog).toContainText('请填写处理结果')
  expect(writes).toEqual([])
  await dialog.getByRole('textbox').fill('已联系客户')
  await dialog.getByRole('button', { name: '保存处理结果' }).click()
  await expect(dialog).not.toBeVisible()
  expect(writes).toEqual([{ note: '已联系客户' }])
})

test('只具备查看权限的坐席不能登记处理结果', async ({ page }) => {
  await deskFixture(page)
  await page.route('**/api/complaints/admin**', (route) => route.fulfill({ json: { code: 0, data: {
    total: 1, items: [{ id: 'CP-123', sessionId: 'session-1', orderId: null, content: '查看投诉',
      status: 'PROCESSING', createdAtMs: 1, handledBy: null, resolution: null }],
  } } }))
  await page.goto('/ticket/user-ticket')
  await page.getByRole('button', { name: '投诉处理' }).click()
  await expect(page.getByText('查看投诉')).toBeVisible()
  await expect(page.getByRole('button', { name: '登记处理' })).toHaveCount(0)
})
