import { request } from '@/api/request'

export interface InvoiceRecord {
  id: number
  orderId: string
  invoiceTitle: string
  status: string
  invoiceNo: string | null
  createdAtMs: number
  handledAtMs: number
}
export interface InvoiceInput { requestId: string; invoiceTitle: string }
const path = (orderId: string) => `/customer/user/orders/${encodeURIComponent(orderId)}/invoices`
export function fetchInvoices(orderId: string): Promise<InvoiceRecord[]> {
  return request({ url: path(orderId), method: 'get', silentError: true })
}
export function createInvoice(orderId: string, data: InvoiceInput): Promise<InvoiceRecord> {
  return request({ url: path(orderId), method: 'post', data, silentError: true })
}
