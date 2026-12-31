import { request } from '@/api/request'

export interface AfterSalesRecord {
  requestNo: string
  orderId: string
  type: 'RETURN' | 'EXCHANGE' | 'REFUND'
  status: string
  reason: string | null
  newSpec: string | null
  createdAtMs: number
}
export interface AfterSalesInput {
  requestId: string
  type: 'RETURN' | 'EXCHANGE'
  reason: string
  newSpec?: string
}
const path = (orderId: string) => `/customer/user/orders/${encodeURIComponent(orderId)}/after-sales`
export function fetchAfterSales(orderId: string): Promise<AfterSalesRecord[]> {
  return request({ url: path(orderId), method: 'get', silentError: true })
}
export function createAfterSales(orderId: string, data: AfterSalesInput): Promise<AfterSalesRecord> {
  return request({ url: path(orderId), method: 'post', data, silentError: true })
}
