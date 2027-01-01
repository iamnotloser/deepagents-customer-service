// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MembershipCard from './MembershipCard.vue'

const mocks = vi.hoisted(() => ({ request: vi.fn(), state: { auth: null as null | { token: string | null; userId: string | null } } }))
vi.mock('@/api/request', () => ({ request: mocks.request }))
vi.mock('@/store/auth', () => ({ useAuthStore: () => mocks.state.auth }))

const response = (level: string, points: number) => ({ member: {
  level, points, pointsExpiring: 0, benefits: '演示权益', nextLevel: null, upgradeGap: null,
}, note: '本地演示数据' })

describe('演示会员信息', () => {
  beforeEach(() => {
    mocks.request.mockReset()
    mocks.state.auth = reactive({ token: 'token-a', userId: 'user-a' })
  })
  it('显示当前客户的会员数据和演示说明', async () => {
    mocks.request.mockResolvedValue(response('演示会员', 100))
    const wrapper = mount(MembershipCard)
    await flushPromises()
    expect(wrapper.text()).toContain('本地演示数据')
    expect(wrapper.text()).toContain('积分 100')
    expect(mocks.request).toHaveBeenCalledWith(expect.objectContaining({ url: '/customer/user/membership' }))
    wrapper.unmount()
  })
  it('失败后可重试，未找到记录时显示服务端说明', async () => {
    mocks.request.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ member: null, note: '尚无演示会员记录' })
    const wrapper = mount(MembershipCard)
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toContain('加载失败')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('尚无演示会员记录')
    wrapper.unmount()
  })
  it('切换账号后丢弃旧账号迟到的数据', async () => {
    let finishOld!: (value: ReturnType<typeof response>) => void
    mocks.request.mockReturnValueOnce(new Promise((resolve) => { finishOld = resolve }))
      .mockResolvedValueOnce(response('新会员', 20))
    const wrapper = mount(MembershipCard)
    mocks.state.auth!.token = 'token-b'
    mocks.state.auth!.userId = 'user-b'
    await flushPromises()
    finishOld(response('旧会员', 999))
    await flushPromises()
    expect(wrapper.text()).toContain('新会员')
    expect(wrapper.text()).not.toContain('旧会员')
    expect(wrapper.text()).not.toContain('999')
    wrapper.unmount()
  })
})
