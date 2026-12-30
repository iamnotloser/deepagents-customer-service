const { chromium, request } = require('@playwright/test')

;(async () => {
  const api = await request.newContext({ baseURL: 'http://127.0.0.1:18100' })
  const username = `memoryui_${Date.now()}`
  const password = `test-${Date.now()}-password`
  const register = await api.post('/api/customer/auth/register', { data: { username, password } })
  if (!register.ok()) throw new Error('register failed')
  const login = await api.post('/api/customer/auth/login', { data: { username, password } })
  const identity = await login.json()
  const browser = await chromium.launch({ headless: true, executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' })
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    await page.goto('http://127.0.0.1:5176/login')
    await page.evaluate(({ token, userId, nickname }) => {
      localStorage.setItem('user-token', token); localStorage.setItem('user-id', userId); localStorage.setItem('user-nickname', nickname)
    }, identity)
    await page.goto('http://127.0.0.1:5176/profile/privacy')
    await page.getByLabel('个性化记忆开关').click()
    await page.getByPlaceholder('添加一条偏好，如：偏好文字沟通').fill('测试：偏好文字沟通')
    await page.getByRole('button', { name: '保存', exact: true }).click()
    await page.getByText('测试：偏好文字沟通', { exact: true }).waitFor()
    await page.getByLabel('个性化记忆开关').click()
    await Promise.all([
      page.waitForResponse(r => r.url().includes('/memory-consent') && r.request().method() === 'PUT' && r.status() === 200),
      page.getByRole('button', { name: '关闭并删除' }).click(),
    ])
    const response = await api.get('/api/customer/user/privacy/memory', { headers: { Authorization: `Bearer ${identity.token}` } })
    if ((await response.json()).memories.length) throw new Error('memory remained after consent withdrawal')
    console.log('Memory opt-in, add and withdrawal passed in mobile browser.')
  } finally {
    await browser.close(); await api.dispose()
  }
})().catch(err => { console.error(err.message); process.exitCode = 1 })
