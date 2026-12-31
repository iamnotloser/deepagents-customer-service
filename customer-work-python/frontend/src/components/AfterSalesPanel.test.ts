// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import AfterSalesPanel from './AfterSalesPanel.vue'

const { fetchMock, createMock } = vi.hoisted(() => ({ fetchMock: vi.fn(), createMock: vi.fn() }))
vi.mock('@/api/afterSales', () => ({ fetchAfterSales: fetchMock, createAfterSales: createMock }))
beforeEach(() => { fetchMock.mockReset(); createMock.mockReset(); fetchMock.mockResolvedValue([]) })

it('retains the same request after an uncertain failure and shows the server status', async () => {
  createMock.mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce({})
  const wrapper = mount(AfterSalesPanel, { props: { orderId: 'order-1' } })
  await flushPromises()
  await wrapper.get('select').setValue('EXCHANGE')
  await wrapper.get('textarea').setValue('尺码不合适')
  await wrapper.get('input').setValue('大号')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.text()).toContain('提交结果暂未确认')
  expect(wrapper.get('fieldset').attributes('disabled')).toBeDefined()
  const payload = createMock.mock.calls[0]![1]
  expect(payload).toMatchObject({ type: 'EXCHANGE', reason: '尺码不合适', newSpec: '大号' })
  fetchMock.mockResolvedValueOnce([{ requestNo: 'AS-one', type: 'EXCHANGE', status: 'APPROVED', reason: '尺码不合适', newSpec: '大号' }])
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(createMock.mock.calls[1]![1]).toEqual(payload)
  expect(wrapper.text()).toContain('已同意，处理中')
  expect(wrapper.text()).toContain('AS-one')
  expect(wrapper.get('fieldset').attributes('disabled')).toBeUndefined()
})

it('allows the user to retry loading their application history', async () => {
  fetchMock.mockReset().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([])
  const wrapper = mount(AfterSalesPanel, { props: { orderId: 'order-1' } })
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('暂时无法获取售后记录')
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('暂无申请记录')
})
