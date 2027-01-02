import { request } from './request'
import type { PageResult } from '@/types/api'

/** 客服调用证据链：Python 版没有 AI 编码工作区，审计对象是客服真实模型调用。 */
export interface AiAuditQuery {
  pageNum: number
  pageSize: number
  keyword?: string
  sessionId?: string
  status?: string
  startTime?: string
  endTime?: string
}

export interface AiAuditRow {
  id: string
  sessionId: string
  username: string | null
  question: string
  answerPreview: string
  modelName: string
  startTime: string
  durationMs: number | null
  inputTokens: number | null
  outputTokens: number | null
  totalTokens: number | null
  status: 'STARTED' | 'SUCCEEDED' | 'FAILED'
  ticketStatus: string
}

export interface AiAuditDetail {
  id: string
  sessionId: string
  username: string | null
  agentCode: string
  question: string
  answer: string
  modelName: string
  startTime: string
  endTime: string
  durationMs: number | null
  status: AiAuditRow['status']
  inputTokens: number | null
  outputTokens: number | null
  totalTokens: number | null
  ticket: {
    id: string
    status: string
    category: string
    priority: string
    assignee: string | null
    resolveNote: string | null
    updatedAt: string
  }
  events: Array<{
    eventType: string
    fromStatus: string | null
    toStatus: string
    actorType: string
    actorId: string | null
    note: string | null
    createdAt: string
  }>
  approvals: Array<{
    id: string
    type: string
    status: string
    reason: string | null
    decidedBy: string | null
    decisionNote: string | null
    executionStatus: string
    createdAt: string
    decidedAt: string
  }>
  csat: { score: number | null; comment: string | null; invitedAt: string; submittedAt: string | null } | null
  captureWarnings: string[]
  turnCapture?: { messageId: string; status: string; agentId: number | null; agentRevision: number | null;
    promptFingerprint: string | null; toolCaptureStatus: string; knowledgeCaptureStatus: string } | null
  answerAssociation?: { status: string; messageId: string | null }
  toolsTotal?: number
  toolsTruncated?: boolean
  tools?: Array<{ id: string; name: string; kind: string; status: string; startedAt: string; durationMs: number | null }>
  knowledge?: Array<{ id: string; kind: string; status: string; hitCount: number; targetCount: number;
    errorCode: string | null; durationMs: number }>
}

/** 分页查询客服调用审计。 */
export function pageAiAudit(query: AiAuditQuery) {
  return request<PageResult<AiAuditRow>>({ url: '/system/ai-audit/page', method: 'get', params: query })
}

/** 单条调用的问题、回答、模型事实与业务结果证据。 */
export function getAiAudit(id: string) {
  return request<AiAuditDetail>({ url: `/system/ai-audit/${id}`, method: 'get' })
}
