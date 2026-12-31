import { expect, test } from '@playwright/test'

for (const viewport of [{ width: 390, height: 844 }, { width: 1440, height: 900 }]) {
  test(`客户在 ${viewport.width}px 订单页提交发票申请并恢复丢失的回执`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await page.addInitScript(() => {
      localStorage.setItem('user-token', 'fixture')
      localStorage.setItem('user-id', 'U-fixture')
    })
    const payloads: Array<Record<string, unknown>> = []
    let saved: Record<string, unknown> | null = null
    await page.route('**/api/customer/user/orders/ORDER-1**', async route => {
      const url = route.request().url()
      if (url.endsWith('/after-sales')) return route.fulfill({ json: [] })
      if (url.endsWith('/invoices')) {
        if (route.request().method() === 'GET') return route.fulfill({ json: saved ? [saved] : [] })
        const payload = route.request().postDataJSON()
        payloads.push(payload)
        if (!saved) saved = { id: 1, orderId: 'ORDER-1', status: 'PENDING', invoiceNo: null,
          invoiceTitle: payload.invoiceTitle, createdAtMs: 1, handledAtMs: 0 }
        if (payloads.length === 1) return route.abort('failed')
        return route.fulfill({ json: saved })
      }
      return route.fulfill({ json: { orderId: 'ORDER-1', productName: '演示商品', productId: 'P1', amount: '99.00',
        status: '运输中', receiverAddr: '', logisticsTrace: '', createdAtMs: 1 } })
    })
    await page.goto('/orders/ORDER-1')
    await page.getByLabel('发票抬头').fill('示例公司')
    await page.getByRole('button', { name: '提交发票申请' }).click()
    await expect(page.getByRole('status')).toContainText('提交结果暂未确认')
    await page.getByRole('button', { name: '重试发票申请' }).click()
    await expect(page.getByText('发票抬头：示例公司')).toBeVisible()
    await expect(page.getByText('待处理', { exact: true })).toBeVisible()
    expect(payloads).toHaveLength(2)
    expect(payloads[0]).toEqual(payloads[1])
    expect(payloads[0]?.requestId).toBeTruthy()
  })
}
