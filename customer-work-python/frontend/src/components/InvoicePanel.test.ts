// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import InvoicePanel from './InvoicePanel.vue'

const { fetchMock, createMock } = vi.hoisted(() => ({ fetchMock: vi.fn(), createMock: vi.fn() }))
vi.mock('@/api/invoice', () => ({ fetchInvoices: fetchMock, createInvoice: createMock }))
beforeEach(() => { fetchMock.mockReset(); createMock.mockReset(); fetchMock.mockResolvedValue([]) })

it('retains the request ID on an uncertain result and displays the registered invoice', async () => {
  createMock.mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce({})
  const wrapper = mount(InvoicePanel, { props: { orderId: 'order-1' } })
  await flushPromises()
  await wrapper.get('input').setValue(' 示例公司 ')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.text()).toContain('提交结果暂未确认')
  expect(wrapper.get('input').attributes('disabled')).toBeDefined()
  const input = createMock.mock.calls[0]![1]
  expect(input).toMatchObject({ invoiceTitle: '示例公司' })
  fetchMock.mockResolvedValueOnce([{ id: 8, status: 'ISSUED', invoiceTitle: '示例公司', invoiceNo: 'TEST-01' }])
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(createMock.mock.calls[1]![1]).toEqual(input)
  expect(wrapper.text()).toContain('已登记开具')
  expect(wrapper.text()).toContain('TEST-01')
  expect(wrapper.get('input').attributes('disabled')).toBeUndefined()
})

it('shows a loading error and allows retry', async () => {
  fetchMock.mockReset().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([])
  const wrapper = mount(InvoicePanel, { props: { orderId: 'order-1' } })
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('暂时无法获取发票申请记录')
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('暂无发票申请记录')
})
