import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdtemp, rmdir, unlink } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { expect, test } from '@playwright/test'

test('原运营后台与隔离 Python 后端完成登录、接单和回复', async ({ page }) => {
  test.setTimeout(90_000)
  page.setDefaultTimeout(10_000)
  const project = resolve(process.cwd(), '..')
  const python = join(project, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  test.skip(!existsSync(python), '需要项目的 Python 虚拟环境')
  const temporary = await mkdtemp(join(tmpdir(), 'customer-admin-e2e-'))
  const database = join(temporary, 'test.db')
  const socket = createServer()
  await new Promise<void>((resolveReady, reject) => socket.once('error', reject).listen(0, '127.0.0.1', resolveReady))
  const address = socket.address()
  if (!address || typeof address === 'string') throw new Error('未能分配测试端口')
  const port = address.port
  await new Promise<void>((resolveClosed) => socket.close(() => resolveClosed()))
  const backend = spawn(python, [join(process.cwd(), 'tests/e2e/python_admin_fixture.py')], {
    cwd: project,
    env: { ...process.env, TEST_ADMIN_DB: database, TEST_ADMIN_PORT: String(port) },
    stdio: 'ignore',
  })
  const origin = `http://127.0.0.1:${port}`
  try {
    await expect.poll(async () => {
      if (backend.exitCode !== null) throw new Error(`测试后端提前退出：${backend.exitCode}`)
      try { return (await fetch(`${origin}/health`)).status } catch { return 0 }
    }, { timeout: 30_000 }).toBe(200)
    const customerLogin = await fetch(`${origin}/api/customer/auth/login`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'test-customer', password: 'test-customer-password' }),
    })
    expect(customerLogin.status).toBe(200)
    const customer = await customerLogin.json()
    const customerHeaders = { Authorization: `Bearer ${customer.token}`, 'Content-Type': 'application/json' }
    const invoicePath = `${origin}/api/customer/user/orders/20260615001/invoices`
    const application = await fetch(invoicePath, { method: 'POST', headers: customerHeaders,
      body: JSON.stringify({ requestId: randomUUID(), invoiceTitle: '客户联调抬头' }) })
    expect(application.status).toBe(200)
    const createdInvoice = await application.json()
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
      const url = new URL(route.request().url())
      const response = await route.fetch({ url: `${origin}${url.pathname}${url.search}` })
      await route.fulfill({ response })
    })
    await page.goto('/login')
    await page.locator('#login-username').fill('test-admin')
    await page.locator('#login-password').fill('test-admin-password')
    await page.locator('[data-login-captcha-entry]').click()
    const slider = page.getByRole('slider', { name: '拖动验证码' })
    await expect(slider).toHaveAttribute('aria-disabled', 'false')
    await slider.focus()
    await page.keyboard.press('Home')
    await page.waitForTimeout(150)
    const start = await slider.boundingBox()
    await page.keyboard.press('End')
    await page.waitForTimeout(150)
    const end = await slider.boundingBox()
    if (!start || !end) throw new Error('滑块位置不可见')
    await page.keyboard.press('Home')
    await page.waitForTimeout(150)
    const x = start.x + start.width / 2
    const y = start.y + start.height / 2
    const travel = end.x - start.x
    const target = Math.round(114 * 1000 / 264) / 1000
    await page.mouse.move(x, y)
    await page.mouse.down()
    for (let step = 1; step <= 10; step++) {
      await page.mouse.move(x + travel * target * step / 10, y + (step % 2 ? 1 : -1))
      await page.waitForTimeout(40)
    }
    await page.mouse.up()
    await expect(page).toHaveURL(/\/home$/, { timeout: 15_000 })
    await page.goto('/ticket/user-order')
    await expect(page.getByRole('heading', { name: '订单记录' })).toBeVisible()
    await expect(page.getByText('当前为演示订单', { exact: false })).toBeVisible()
    const orderRow = page.locator('.el-table__body tr:visible').filter({ hasText: '20260615001' })
    await expect(orderRow).toContainText('联调演示订单')
    await expect(orderRow).toContainText('已发货')
    await expect(orderRow.getByRole('button', { name: '取消订单' })).toBeVisible()
    await orderRow.getByRole('button', { name: '详情' }).click()
    const orderDetail = page.getByRole('dialog', { name: '订单详情' })
    await expect(orderDetail).toContainText('test-customer')
    await expect(orderDetail).toContainText('暂无物流信息')
    await orderDetail.getByRole('button', { name: '关闭此对话框' }).click()
    await orderRow.getByRole('button', { name: '改址' }).click()
    const addressDialog = page.getByRole('dialog', { name: '修改收货地址' })
    await addressDialog.getByRole('textbox').fill('联调演示地址')
    await addressDialog.getByRole('button', { name: '确认改址' }).click()
    await expect(addressDialog).not.toBeVisible()
    const customerOrder = await (await fetch(`${origin}/api/customer/user/orders/20260615001`, { headers: customerHeaders })).json()
    expect(customerOrder.receiverAddr).toBe('联调演示地址')
    const pendingOrderRow = page.locator('.el-table__body tr:visible').filter({ hasText: 'ORDER-PENDING' })
    await pendingOrderRow.getByRole('button', { name: '取消订单' }).click()
    const cancelDialog = page.getByRole('dialog', { name: '取消订单', exact: true })
    await cancelDialog.getByRole('textbox').fill('联调取消原因')
    await cancelDialog.getByRole('button', { name: '确认取消' }).click()
    await page.locator('.el-message-box').getByRole('button', { name: '确定', exact: true }).click()
    await expect(cancelDialog).not.toBeVisible()
    await expect(pendingOrderRow).toContainText('已取消')
    await page.goto('/ops/csat')
    await expect(page.locator('.csat-board')).toContainText('联调满意度意见')
    await expect(page.locator('.csat-board')).toContainText('50.0%')
    await expect(page.locator('.csat-board')).toContainText('100.0%')
    await page.goto('/system/agent-call-stats')
    await expect(page.getByText('总调用数', { exact: true })).toBeVisible()
    const callRow = page.locator('.el-table__body tr:visible').filter({ hasText: '联调调用统计问题' })
    await expect(callRow).toContainText('450ms')
    await expect(callRow).toContainText('test-customer')
    await callRow.getByRole('button', { name: '耗时详情' }).click()
    await expect(page.getByRole('dialog', { name: '调用耗时详情' })).toContainText('联调调用统计回答')
    await page.getByRole('button', { name: '关闭此对话框' }).click()
    await page.goto('/ticket/user-ticket')
    await expect(page.getByText('实时在线', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: '打开工单：联调测试工单' }).click()
    const information = page.getByRole('button', { name: '工单信息', exact: true })
    if (await information.isVisible()) await information.click()
    await expect(page.getByText('用户最新诉求：我希望申请退款')).toBeVisible()
    await expect(page.getByText('我会先核对您的订单和退款进度。', { exact: false })).toBeVisible()
    await page.getByRole('button', { name: '接入工单', exact: true }).click()
    const drawer = page.getByRole('dialog', { name: '工单信息' })
    if (await drawer.isVisible()) await drawer.getByRole('button', { name: '关闭此对话框' }).click()
    const reply = page.getByLabel('回复客户', { exact: true })
    await expect(reply).toBeEditable()
    await reply.fill('您好，我来处理这个问题')
    const accepted = page.waitForResponse((response) => response.url().endsWith('/api/ticket/T-test/reply')
      && response.request().method() === 'POST')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const response = await accepted
    expect(response.status()).toBe(200)
    expect((await response.json()).data.content).toBe('您好，我来处理这个问题')
    await expect(page.getByText('您好，我来处理这个问题', { exact: true })).toBeVisible()
    await expect(page.getByText('实时在线', { exact: true })).toBeVisible()
    await page.goto('/ticket/after-sales')
    const row = page.locator('.el-table__body tr:visible').filter({ hasText: '20260615001' })
    await row.getByRole('button', { name: '通过', exact: true }).click()
    await page.getByRole('dialog').getByRole('button', { name: '确认通过' }).click()
    await expect(page.getByRole('dialog')).not.toBeVisible()
    await page.locator('.el-select').filter({ has: page.getByRole('combobox', { name: '处理状态' }) }).click()
    await page.getByRole('option', { name: '已通过', exact: true }).click()
    await expect(row).toContainText('自动付款失败')
    await row.getByRole('button', { name: '登记已付款' }).click()
    await page.getByRole('dialog').getByRole('button', { name: '确认已付款' }).click()
    await expect(page.getByRole('dialog')).not.toBeVisible()
    await expect(row).toContainText('已付款')
    const linked = await page.evaluate(async () => {
      const token = localStorage.getItem('admin-token') || ''
      const response = await fetch('/api/ticket/after-sales/requests?status=COMPLETED', { headers: { Authorization: token } })
      return response.json()
    })
    expect(linked.data.items).toEqual(expect.arrayContaining([
      expect.objectContaining({ refundNo: 'RF-linked-test', status: 'COMPLETED', approvalId: 'AP-test' }),
    ]))
    await page.getByRole('tab', { name: /售后申请/ }).click()
    const returnRow = page.locator('.el-table__body tr:visible').filter({ hasText: 'RT-test' })
    await returnRow.getByRole('button', { name: '通过', exact: true }).click()
    await page.getByRole('dialog').getByRole('button', { name: '确认通过' }).click()
    await expect(page.getByRole('dialog')).not.toBeVisible()
    await page.getByRole('tab', { name: /发票申请/ }).click()
    const invoiceRow = page.locator('.el-table__body tr:visible').filter({ hasText: '联调测试抬头' })
    await invoiceRow.getByRole('button', { name: '登记开票' }).click()
    await page.getByRole('dialog').getByLabel('发票号码').fill('TEST-INVOICE-1')
    await page.getByRole('dialog').getByRole('button', { name: '确认已开票' }).click()
    await expect(page.getByRole('dialog')).not.toBeVisible()
    const customerInvoiceRow = page.locator('.el-table__body tr:visible').filter({ hasText: '客户联调抬头' })
    await customerInvoiceRow.getByRole('button', { name: '登记开票' }).click()
    await page.getByRole('dialog').getByLabel('发票号码').fill('CUSTOMER-TEST-INVOICE')
    await page.getByRole('dialog').getByRole('button', { name: '确认已开票' }).click()
    await expect(page.getByRole('dialog')).not.toBeVisible()
    const customerInvoices = await (await fetch(invoicePath, { headers: customerHeaders })).json()
    expect(customerInvoices).toEqual(expect.arrayContaining([expect.objectContaining({ id: createdInvoice.id,
      status: 'ISSUED', invoiceNo: 'CUSTOMER-TEST-INVOICE' })]))
    await page.goto('/system/log')
    await expect(page.getByText('发票开具', { exact: true }).first()).toBeVisible()
    await expect(page.getByText('退货申请通过', { exact: true }).first()).toBeVisible()
    await expect(page.getByText('退款审批通过', { exact: true }).first()).toBeVisible()
    await page.getByPlaceholder('按操作人搜索').fill('nobody')
    await page.getByRole('button', { name: '搜索', exact: true }).click()
    await expect(page.getByText('暂无操作日志')).toBeVisible()
    await page.getByPlaceholder('按操作人搜索').fill('test-admin')
    await page.getByRole('button', { name: '搜索', exact: true }).click()
    await expect(page.getByText('发票开具', { exact: true }).first()).toBeVisible()
    await page.goto('/system/ai-audit')
    const auditRow = page.locator('.el-table__body tr:visible').filter({ hasText: '联调调用统计问题' })
    await expect(auditRow).toContainText('智能处理')
    await auditRow.getByRole('button', { name: '查看证据' }).click()
    const chain = page.getByRole('dialog', { name: '调用证据链' })
    await expect(chain).toContainText('联调调用统计回答')
    await expect(chain).toContainText('T-call')
    await expect(chain).toContainText('工具与知识检索调用未采集')
    await page.getByRole('button', { name: '关闭此对话框' }).click()
  } finally {
    backend.kill()
    await new Promise<void>((done) => {
      if (backend.exitCode !== null) return done()
      backend.once('exit', () => done())
      setTimeout(done, 3000)
    })
    for (const suffix of ['', '-journal', '-wal', '-shm']) await unlink(database + suffix).catch(() => {})
    await rmdir(temporary).catch(() => {})
  }
})
