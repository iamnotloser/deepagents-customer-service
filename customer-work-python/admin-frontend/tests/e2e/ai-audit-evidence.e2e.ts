import { expect, test } from './fixtures/adminTestFixture'

const row = { id: 'audit-new', sessionId: 'S-new', username: 'user', question: '已采集的新问题', answerPreview: '已保存回复',
  modelName: 'local', startTime: '2027-01-02 10:00:00', durationMs: 10, inputTokens: 1, outputTokens: 2, totalTokens: 3,
  status: 'SUCCEEDED', ticketStatus: 'AI_SERVING' }
const detail = { ...row, agentCode: 'test', answer: '正确的本轮回复', endTime: '2027-01-02 10:00:01',
  ticket: { id: 'T-new', status: 'AI_SERVING', category: 'CONSULT', priority: 'NORMAL', assignee: null, resolveNote: null, updatedAt: '' },
  events: [], approvals: [], csat: null, captureWarnings: [], turnCapture: { messageId: 'Q-new', status: 'COMPLETED', agentId: 1,
    agentRevision: 2, promptFingerprint: 'abcd0123456789ef', toolCaptureStatus: 'COMPLETE', knowledgeCaptureStatus: 'COMPLETE' },
  answerAssociation: { status: 'RECORDED', messageId: 'A-new' }, tools: [{ id: 'tool', name: 'search_faq', kind: 'KNOWLEDGE', status: 'SUCCEEDED', durationMs: 1 }],
  knowledge: [{ id: 'recall', kind: 'FAQ', status: 'HIT', hitCount: 1, targetCount: 1, errorCode: null, durationMs: 1 }], toolsTotal: 1 }
async function install(page: import('@playwright/test').Page) {
  await page.route('**/api/auth/permissions', r => r.fulfill({ json: { code: 0, data: ['ai-audit:view'] } }))
  await page.route('**/api/system/ai-audit/page?*', r => r.fulfill({ json: { code: 0, data: { list: [row], total: 1 } } }))
}

test('审计展示真实轮次与旧独立检索，空记录不当作完整零调用', async ({ page }) => {
  await install(page)
  let old = false
  await page.route('**/api/system/ai-audit/audit-new', r => r.fulfill({ json: { code: 0, data: old ? { ...detail, turnCapture: null } : detail } }))
  await page.goto('/system/ai-audit')
  await page.getByRole('button', { name: '查看证据' }).click()
  const drawer = page.getByRole('dialog', { name: '调用证据链' })
  await expect(drawer).toContainText('abcd0123456789ef')
  await expect(drawer).toContainText('search_faq')
  await expect(drawer).toContainText('RECORDED')
  await page.getByRole('button', { name: '关闭此对话框' }).click()
  old = true
  await page.getByRole('button', { name: '查看证据' }).click()
  await expect(drawer).toContainText('HIT')
  await expect(drawer).not.toContainText('工具与知识检索调用未采集')
})

test('关闭审计详情后迟到结果不能进入重新打开的详情', async ({ page }) => {
  await install(page)
  let release!: () => void
  const gate = new Promise<void>(done => { release = done })
  let requests = 0
  await page.route('**/api/system/ai-audit/audit-new', async r => {
    const first = ++requests === 1
    if (first) await gate
    await r.fulfill({ json: { code: 0, data: first ? { ...detail, answer: '旧的迟到回复' } : detail } })
  })
  await page.goto('/system/ai-audit')
  await page.getByRole('button', { name: '查看证据' }).click()
  await expect.poll(() => requests).toBe(1)
  await page.getByRole('button', { name: '关闭此对话框' }).click()
  await page.getByRole('button', { name: '查看证据' }).click()
  await expect(page.getByText('正确的本轮回复', { exact: true })).toBeVisible()
  release()
  await page.waitForTimeout(100)
  await expect(page.getByRole('dialog', { name: '调用证据链' })).not.toContainText('旧的迟到回复')
})
