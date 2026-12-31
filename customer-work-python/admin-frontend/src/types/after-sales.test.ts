import { expect, it } from 'vitest'
import { payoutState, statusTag, type RefundApprovalVO } from './after-sales'

it('审批状态使用有效标签，并将批准与付款进度分开显示', () => {
  expect(statusTag('APPROVED')).toBe('primary')
  const record = { status: 'APPROVED', executionStatus: 'EXECUTE_FAILED' } as RefundApprovalVO
  expect(payoutState(record)?.label).toBe('自动付款失败')
  expect(payoutState({ ...record, executionStatus: 'EXECUTED' })?.label).toBe('已付款')
})
