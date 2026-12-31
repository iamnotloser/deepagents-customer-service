import { expect, test } from '@playwright/test'

for (const viewport of [{ width: 390, height: 844 }, { width: 1440, height: 900 }]) {
  test(`客户在 ${viewport.width}px 订单页申请换货并安全重试`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await page.addInitScript(() => {
      localStorage.setItem('user-token', 'fixture')
      localStorage.setItem('user-id', 'U-fixture')
    })
    const payloads: Array<Record<string, unknown>> = []
    let saved: Record<string, unknown> | null = null
    await page.route('**/api/customer/user/orders/ORDER-1**', async route => {
      if (route.request().url().endsWith('/invoices')) return route.fulfill({ json: [] })
      if (route.request().url().endsWith('/after-sales')) {
        if (route.request().method() === 'GET') return route.fulfill({ json: saved ? [saved] : [] })
        const payload = route.request().postDataJSON()
        payloads.push(payload)
        if (payloads.length === 1) return route.abort('failed')
        saved = { requestNo: 'AS-fixture', orderId: 'ORDER-1', status: 'PENDING', ...payload, createdAtMs: 1 }
        return route.fulfill({ json: saved })
      }
      return route.fulfill({ json: { orderId: 'ORDER-1', productName: '演示商品', productId: 'P1', amount: '99.00',
        status: '运输中', receiverAddr: '', logisticsTrace: '', createdAtMs: 1 } })
    })
    await page.goto('/orders/ORDER-1')
    await page.getByLabel('申请类型').selectOption('EXCHANGE')
    await page.getByLabel('申请原因').fill('尺寸不合适')
    await page.getByLabel('换货规格').fill('大号')
    await page.getByRole('button', { name: '提交申请' }).click()
    await expect(page.getByRole('status')).toContainText('提交结果暂未确认')
    await page.getByRole('button', { name: '重试提交' }).click()
    await expect(page.getByText('换货 · 待处理')).toBeVisible()
    expect(payloads).toHaveLength(2)
    expect(payloads[0]).toEqual(payloads[1])
    expect(payloads[0]?.requestId).toBeTruthy()
  })
}
