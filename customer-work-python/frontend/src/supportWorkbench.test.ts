// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from 'vitest'
import html from '../../support/index.html?raw'

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); document.body.innerHTML = '' })

it('坐席工作台显示概览，并可挂起和恢复工单', async () => {
  const parsed = new DOMParser().parseFromString(html, 'text/html')
  const script = parsed.querySelector('script')?.textContent
  if (!script) throw new Error('工作台脚本不存在')
  document.body.innerHTML = parsed.body.innerHTML
  let status = 'PROCESSING'
  let sentReply: { clientMsgId: string; content: string } | null = null
  const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    let body: unknown = {}
    const ticket = (id = 'ticket-1') => ({ id, title: '咨询 ' + id, status, assignee: 'local-support' })
    if (url.endsWith('/overview')) body = { waiting: 0, processing: status === 'PROCESSING' ? 1 : 0,
      onHold: status === 'ON_HOLD' ? 1 : 0, waitingConfirm: 0, pendingRefunds: 2, failedRefunds: 0 }
    else if (url.endsWith('/refund-approvals?status=PENDING')) body = []
    else if (url.endsWith('/tickets')) body = [ticket(), ticket('ticket-2')]
    else if (url.endsWith('/messages')) body = []
    else if (url.endsWith('/hold') && options?.method === 'POST') { status = 'ON_HOLD'; body = ticket() }
    else if (url.endsWith('/resume') && options?.method === 'POST') { status = 'PROCESSING'; body = ticket() }
    else if (url.endsWith('/reply') && options?.method === 'POST') {
      sentReply = JSON.parse(options.body as string)
      return { ok: false, json: async () => ({ message: '网络中断' }) }
    }
    else if (url.includes('/receipts/')) body = { message: sentReply }
    else if (url.endsWith('/tickets/ticket-1')) body = { ticket: ticket(), events: [] }
    else if (url.endsWith('/tickets/ticket-2')) body = { ticket: ticket('ticket-2'), events: [] }
    else throw new Error(`Unexpected request: ${url}`)
    return { ok: true, json: async () => body }
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.spyOn(window, 'setInterval').mockReturnValue(1)
  window.eval(script)
  ;(document.getElementById('token') as HTMLInputElement).value = 'test-token'
  document.getElementById('connect')!.click()
  await vi.waitFor(() => expect(document.getElementById('metrics')!.textContent).toContain('待审批退款：2'))
  ;(document.querySelector('#tickets button') as HTMLButtonElement).click()
  await vi.waitFor(() => expect((document.getElementById('hold') as HTMLButtonElement).disabled).toBe(false))
  document.getElementById('hold')!.click()
  await vi.waitFor(() => expect(document.getElementById('status')!.textContent).toContain('ON_HOLD'))
  expect((document.getElementById('send') as HTMLButtonElement).disabled).toBe(false)
  expect((document.getElementById('resume') as HTMLButtonElement).disabled).toBe(false)
  document.getElementById('resume')!.click()
  await vi.waitFor(() => expect(document.getElementById('status')!.textContent).toContain('PROCESSING'))
  expect(fetchMock).toHaveBeenCalledWith('/api/support/tickets/ticket-1/hold', expect.objectContaining({ method: 'POST' }))
  const text = document.getElementById('text') as HTMLTextAreaElement
  text.value = '请提供订单号'
  document.getElementById('send')!.click()
  await vi.waitFor(() => expect(document.getElementById('error')!.textContent).toContain('回复状态未确认'))
  expect(sentReply).toMatchObject({ content: '请提供订单号' })
  text.value = '用户稍后编辑的草稿'
  document.getElementById('retry-reply')!.click()
  await vi.waitFor(() => expect((document.getElementById('retry-reply') as HTMLButtonElement).hidden).toBe(true))
  expect(text.value).toBe('用户稍后编辑的草稿')
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/reply'))).toHaveLength(1)
  text.value = '第一位客户的草稿'
  ;(document.querySelectorAll('#tickets button')[1] as HTMLButtonElement).click()
  await vi.waitFor(() => expect(document.getElementById('title')!.textContent).toContain('ticket-2'))
  expect(text.value).toBe('')
  ;(document.querySelectorAll('#tickets button')[0] as HTMLButtonElement).click()
  await vi.waitFor(() => expect(document.getElementById('title')!.textContent).toContain('ticket-1'))
  expect(text.value).toBe('第一位客户的草稿')
  document.getElementById('logout')!.click()
  expect(document.getElementById('metrics')!.textContent).toBe('')
})
