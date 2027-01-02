import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { expect, test } from '@playwright/test'

async function freePort() {
  const socket = createServer()
  await new Promise<void>((done, fail) => socket.once('error', fail).listen(0, '127.0.0.1', done))
  const address = socket.address()
  if (!address || typeof address === 'string') throw new Error('No test port')
  await new Promise<void>(done => socket.close(() => done()))
  return address.port
}

for (const viewport of [{ width: 1440, height: 960 }, { width: 390, height: 844 }]) {
  test(`真实 Python 回复来源、历史恢复和撤权 ${viewport.width}px`, async ({ page }) => {
    test.setTimeout(150000)
    const project = resolve(process.cwd(), '..')
    const python = join(project, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
    test.skip(!existsSync(python), '需要项目 Python 虚拟环境')
    const temporary = await mkdtemp(join(tmpdir(), 'customer-sources-e2e-'))
    const backendPort = await freePort(), frontendPort = await freePort()
    const origin = `http://127.0.0.1:${backendPort}`, ui = `http://127.0.0.1:${frontendPort}`
    const backend = spawn(python, [join(process.cwd(), 'tests/e2e/python_customer_fixture.py')], {
      cwd: project, env: { ...process.env, TEST_CUSTOMER_PORT: String(backendPort), TEST_CUSTOMER_DIRECTORY: temporary }, stdio: 'ignore',
    })
    const frontend = spawn(process.execPath, [join(process.cwd(), 'node_modules/vite/bin/vite.js'), '--config',
      'vite.integration.config.ts', '--host', '127.0.0.1', '--port', String(frontendPort), '--strictPort', '--bypass-lock'], {
      cwd: process.cwd(), env: { ...process.env, TEST_CUSTOMER_BACKEND: origin }, stdio: 'ignore',
    })
    try {
      await expect.poll(async () => {
        if (backend.exitCode !== null) throw new Error(`Isolated backend exited ${backend.exitCode}`)
        try { return (await fetch(origin + '/health')).status } catch { return 0 }
      }, { timeout: 30000 }).toBe(200)
      await expect.poll(async () => {
        if (frontend.exitCode !== null) throw new Error(`Isolated frontend exited ${frontend.exitCode}`)
        try { return (await fetch(ui + '/login')).status } catch { return 0 }
      }, { timeout: 30000 }).toBe(200)
      const login = await (await fetch(origin + '/api/customer/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: 'browser-source-user', password: 'synthetic-user-password' }) })).json()
      const session = await (await fetch(origin + '/__test/session')).json()
      await page.addInitScript(({ login }) => {
        localStorage.setItem('user-token', login.token)
        localStorage.setItem('user-id', login.userId)
        localStorage.setItem('user-nickname', login.nickname)
      }, { login })
      await page.setViewportSize(viewport)
      await page.goto(`${ui}/chat?ticketId=${session.ticketId}`)
      await page.getByPlaceholder('输入消息…').fill('保修政策')
      await expect(page.getByRole('button', { name: '发送', exact: true })).toBeEnabled()
      await page.getByRole('button', { name: '发送', exact: true }).click()
      await expect(page.getByText('可按保修政策申请维修，参考 [1]。', { exact: true })).toBeVisible({ timeout: 30000 })
      await page.locator('.citations summary').click()
      await expect(page.locator('.citation-detail')).toContainText('[1]')
      await expect(page.locator('.citation-detail')).toContainText('浏览器售后资料库')
      await page.getByRole('button', { name: '查看参考资料', exact: true }).click()
      await page.locator('.source-list button').click()
      await expect(page.locator('.source-content')).toContainText('浏览器资料初版')
      await expect(page.locator('.source-version').filter({ hasText: '知识库版本' })).toContainText('1')
      await page.locator('.source-panel [data-action="close"]').click()
      await page.reload()
      await expect(page.getByRole('button', { name: '查看参考资料', exact: true })).toBeVisible()
      await page.getByRole('button', { name: '查看参考资料', exact: true }).click()
      await page.locator('.source-list button').click()
      await expect(page.locator('.source-content')).toContainText('浏览器资料初版')
      expect((await fetch(origin + '/__test/revoke', { method: 'POST' })).status).toBe(200)
      await page.getByRole('button', { name: '重新核验原文', exact: true }).click()
      await expect(page.getByRole('alert')).toContainText('资料已不可用')
      await expect(page.locator('.source-content')).toHaveCount(0)
      await expect(page.locator('.source-panel')).not.toContainText('浏览器资料初版')
      await page.locator('.source-panel [data-action="close"]').click()
      await page.getByRole('button', { name: '查看参考资料', exact: true }).click()
      await expect(page.locator('.source-unavailable')).toHaveText('资料已不可用')
      await expect(page.locator('.source-panel')).not.toContainText('保修说明')
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    } finally {
      await page.close()
      frontend.kill()
      await fetch(origin + '/__test/shutdown', { method: 'POST', signal: AbortSignal.timeout(3000) }).catch(() => {})
      await new Promise<void>(done => { if (backend.exitCode !== null) return done(); backend.once('exit', () => done()); setTimeout(done, 5000) })
      if (backend.exitCode === null) backend.kill()
      const directory = resolve(temporary)
      if (dirname(directory) !== resolve(tmpdir()) || !basename(directory).startsWith('customer-sources-e2e-')) throw new Error('Test cleanup path mismatch')
      await rm(directory, { recursive: true, force: true }).catch(() => {})
    }
  })
}
