import { expect, test } from './fixtures/adminTestFixture'

test('运行提示词版本页列出指纹与内容并支持两版对比', async ({ page }) => {
  await page.route('**/api/auth/permissions', (route) => route.fulfill({ json: {
    code: 0, data: ['prompt-version:view'],
  } }))
  await page.route('**/api/ops/prompt-version/list**', (route) => route.fulfill({ json: { code: 0, data: [
    { fingerprint: 'bbbbbbbbbbbbbbbb', content: '新版提示词\n第二行', length: 11, capturedAtMs: 2000 },
    { fingerprint: 'aaaaaaaaaaaaaaaa', content: '旧版提示词\n第二行', length: 11, capturedAtMs: 1000 },
  ] } }))
  await page.goto('/ops/prompt-version')
  await expect(page.getByText('运行时提示词证据', { exact: true })).toBeVisible()
  await expect(page.locator('.prompt-version-board')).toContainText('bbbbbbbbbbbbbbbb')
  await expect(page.locator('.prompt-version-board')).toContainText('aaaaaaaaaaaaaaaa')
  await expect(page.locator('.summary-row .stat').filter({ hasText: '最新内容指纹' })).toContainText('bbbbbbbbbbbbbbbb')
  const rows = page.locator('.el-table__body tr:visible')
  await rows.filter({ hasText: 'aaaaaaaaaaaaaaaa' }).locator('.el-checkbox').click()
  await rows.filter({ hasText: 'bbbbbbbbbbbbbbbb' }).locator('.el-checkbox').click()
  await page.getByRole('button', { name: '对比选中两版' }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer).toContainText('旧版')
  await expect(drawer).toContainText('新版')
  await expect(drawer).toContainText('旧版提示词')
  await expect(drawer).toContainText('新版提示词')
  await expect(drawer.locator('.line-removed')).toContainText('旧版提示词')
  await expect(drawer.locator('.line-added')).toContainText('新版提示词')
})
