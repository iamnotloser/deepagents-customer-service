import { request } from './request'
import type { PageQuery, PageResult } from '@/types/api'

export type RuntimeKind = 'model' | 'agent'
export interface SkillBinding { id: number; versionId: number; versionNo: number; skillCode: string; skillName: string; contentHash: string }
export interface SkillOption { id: number; skillName: string; skillCode: string; status: number; currentVersionId: number | null; versionNo: number }
export interface SystemToolBinding { id: number; toolCode: string; toolName: string }
export interface SystemToolOption extends SystemToolBinding { enabled: number; operationCount: number }
export interface KnowledgeBinding { id: number; name: string; versionId: number; versionNo: number; snapshotHash: string; documentCount: number; retrievalMode?: string; indexId?: number }
export interface KnowledgeOption { id: number; name: string; status: number; currentVersionId: number | null; versionNo: number | null; documentCount: number; retrievalMode?: string; vectorIndex?: { id: number; status: string } | null }
export function knowledgeOptionDisabled(base: KnowledgeOption) {
  return !base.status || !base.currentVersionId || base.retrievalMode === 'CONFIG_REQUIRED'
    || (base.retrievalMode === 'VECTOR' && base.vectorIndex?.status !== 'READY')
}
export interface RuntimeItem {
  id: number; revision: number; status: number; isDefault: boolean; updatedAtMs: number
  modelName?: string; deploymentCode?: string; model?: string; baseUrl?: string
  credentialSource?: string; apiKeyMasked?: string; testStatus?: string | null; latencyMs?: number | null
  skillIds?: number[]; skillVersionIds?: number[]; skillBindings?: SkillBinding[]
  mcpIds?: number[]; mcpBindings?: unknown[]
  systemToolIds?: number[]; systemToolBindings?: SystemToolBinding[]
  knowledgeBaseIds?: number[]; knowledgeBaseVersionIds?: number[]; knowledgeBindings?: KnowledgeBinding[]
  agentName?: string; agentCode?: string; modelId?: number; systemPrompt?: string
  temperature?: number | null; topP?: number | null; maxTokens?: number | null; maxIters?: number
}
export interface RuntimeForm {
  modelName: string; deploymentCode: string; model: string; baseUrl: string; apiKey: string
  agentName: string; agentCode: string; modelId: number | undefined; systemPrompt: string
  temperature: number | undefined; topP: number | undefined; maxTokens: number | undefined
  skillIds: number[]; mcpIds: number[]; systemToolIds: number[]; knowledgeBaseIds: number[]; maxIters: number; status: number; revision: number
}
export interface Selection { modelId: number | null; agentId: number | null; revision: number; environmentConfigured: boolean }
export interface ConfigEvent { id: number; actorId: string; action: string; revision: number; createdAtMs: number }

export function emptyRuntimeForm(): RuntimeForm {
  return { modelName: '', deploymentCode: '', model: '', baseUrl: '', apiKey: '', agentName: '', agentCode: '',
    modelId: undefined, systemPrompt: '', temperature: undefined, topP: undefined, maxTokens: undefined,
    skillIds: [], mcpIds: [], systemToolIds: [], knowledgeBaseIds: [], maxIters: 20, status: 0, revision: 1 }
}
export function runtimeEditForm(row: RuntimeItem): RuntimeForm {
  return { ...emptyRuntimeForm(), modelName: row.modelName ?? '', deploymentCode: row.deploymentCode ?? '',
    model: row.model ?? '', baseUrl: row.baseUrl ?? '', agentName: row.agentName ?? '', agentCode: row.agentCode ?? '',
    modelId: row.modelId, systemPrompt: row.systemPrompt ?? '', temperature: row.temperature ?? undefined,
    topP: row.topP ?? undefined, maxTokens: row.maxTokens ?? undefined, maxIters: row.maxIters ?? 20,
    skillIds: [...(row.skillIds ?? [])], mcpIds: [...(row.mcpIds ?? [])], systemToolIds: [...(row.systemToolIds ?? [])], knowledgeBaseIds: [...(row.knowledgeBaseIds ?? [])], status: row.status, revision: row.revision, apiKey: '' }
}
export function runtimePayload(kind: RuntimeKind, form: RuntimeForm) {
  return kind === 'model'
    ? { modelName: form.modelName, deploymentCode: form.deploymentCode, model: form.model,
      baseUrl: form.baseUrl, apiKey: form.apiKey.trim() || undefined, status: form.status, revision: form.revision }
    : { agentName: form.agentName, agentCode: form.agentCode, modelId: form.modelId, systemPrompt: form.systemPrompt,
      temperature: form.temperature ?? null, topP: form.topP ?? null, maxTokens: form.maxTokens ?? null,
      skillIds: [...form.skillIds], mcpIds: [...form.mcpIds], systemToolIds: [...form.systemToolIds], knowledgeBaseIds: [...form.knowledgeBaseIds], maxIters: form.maxIters, status: form.status, revision: form.revision }
}
export const pageRuntime = (kind: RuntimeKind, params: PageQuery) =>
  request<PageResult<RuntimeItem>>({ url: `/aiconfig/${kind}`, method: 'get', params })
export const getSelection = () => request<Selection>({ url: '/aiconfig/runtime', method: 'get' })
