import { expect, test } from '@playwright/test'

for (const viewport of [{ width: 390, height: 844 }, { width: 1280, height: 800 }]) {
  test(`客户查看演示会员积分 ${viewport.width}`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await page.addInitScript(() => {
      localStorage.setItem('user-token', 'browser-fixture-token')
      localStorage.setItem('user-id', 'U1')
      localStorage.setItem('user-nickname', '测试客户')
    })
    await page.route(/^http:\/\/127\.0\.0\.1:\d+\/api\//, (route) => {
      const path = new URL(route.request().url()).pathname
      if (path.endsWith('/auth/me')) return route.fulfill({ json: {
        userId: 'U1', username: 'test-user', nickname: '测试客户', phone: '', avatarUrl: null,
      } })
      if (path.endsWith('/user/membership')) return route.fulfill({ json: {
        member: { level: '演示会员', points: 200, pointsExpiring: 10, benefits: '示例权益', nextLevel: null, upgradeGap: null },
        note: '这是本地演示会员数据，不代表真实积分或权益。',
      } })
      return route.fulfill({ json: {} })
    })
    await page.goto('/profile')
    await page.getByRole('button', { name: /会员积分（演示）/ }).click()
    const card = page.getByRole('region', { name: '演示会员信息' })
    await expect(card).toContainText('积分 200')
    await expect(card).toContainText('不代表真实积分')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}
