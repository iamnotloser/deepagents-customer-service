import { describe, expect, it, vi } from 'vitest'
import { emptyRuntimeForm, runtimeEditForm, runtimePayload, knowledgeOptionDisabled } from './runtimeConfig'

vi.mock('./request', () => ({ request: vi.fn() }))

describe('runtime form boundaries', () => {
  it('requires a ready index only for explicitly enabled vector retrieval', () => {
    const base = { id: 1, name: '知识', status: 1, currentVersionId: 3, versionNo: 1, documentCount: 1 }
    expect(knowledgeOptionDisabled(base)).toBe(false)
    expect(knowledgeOptionDisabled({ ...base, retrievalMode: 'CONFIG_REQUIRED' })).toBe(true)
    expect(knowledgeOptionDisabled({ ...base, retrievalMode: 'VECTOR' })).toBe(true)
    expect(knowledgeOptionDisabled({ ...base, retrievalMode: 'VECTOR', vectorIndex: { id: 2, status: 'FAILED' } })).toBe(true)
    expect(knowledgeOptionDisabled({ ...base, retrievalMode: 'VECTOR', vectorIndex: { id: 2, status: 'READY' } })).toBe(false)
    expect(knowledgeOptionDisabled({ ...base, status: 0 })).toBe(true)
  })
  it('keeps knowledge selections independent from persisted rows and pending requests', () => {
    const row = { id: 8, revision: 2, status: 1, isDefault: true, updatedAtMs: 0, knowledgeBaseIds: [5] }
    const form = runtimeEditForm(row)
    form.knowledgeBaseIds.push(6)
    const payload = runtimePayload('agent', form)
    form.knowledgeBaseIds.splice(0)
    expect(row.knowledgeBaseIds).toEqual([5])
    expect(payload.knowledgeBaseIds).toEqual([5, 6])
    expect(runtimePayload('model', form)).not.toHaveProperty('knowledgeBaseIds')
  })
  it('isolates system tool bindings from records and later form changes', () => {
    const row = { id: 4, revision: 1, status: 1, isDefault: false, updatedAtMs: 0, systemToolIds: [1] }
    const form = runtimeEditForm(row)
    form.systemToolIds.push(2)
    expect(row.systemToolIds).toEqual([1])
    const payload = runtimePayload('agent', form)
    form.systemToolIds.splice(0)
    expect(payload.systemToolIds).toEqual([1, 2])
    expect(runtimePayload('model', form)).not.toHaveProperty('systemToolIds')
  })
  it('never repopulates a masked key and does not send unrelated agent fields', () => {
    const form = runtimeEditForm({ id: 1, revision: 3, status: 1, isDefault: true, updatedAtMs: 0,
      modelName: 'My API', model: 'chat', deploymentCode: 'main', baseUrl: 'https://api.example/v1', apiKeyMasked: 'configured' })
    expect(form.apiKey).toBe('')
    expect(runtimePayload('model', form)).toEqual({ modelName: 'My API', model: 'chat', deploymentCode: 'main',
      baseUrl: 'https://api.example/v1', apiKey: undefined, status: 1, revision: 3 })
    form.apiKey = '  synthetic-new-key  '
    expect(runtimePayload('model', form).apiKey).toBe('synthetic-new-key')
  })
  it('copies MCP bindings independently for edits and request snapshots', () => {
    const row = { id: 2, revision: 1, status: 1, isDefault: false, updatedAtMs: 0, mcpIds: [3] }
    const form = runtimeEditForm(row)
    form.mcpIds.push(4)
    expect(row.mcpIds).toEqual([3])
    const payload = runtimePayload('agent', form)
    form.mcpIds.push(5)
    expect(payload.mcpIds).toEqual([3, 4])
    expect(runtimePayload('model', form)).not.toHaveProperty('mcpIds')
  })
  it('keeps Skill selections independent from saved rows and request payloads', () => {
    const row = { id: 3, revision: 2, status: 1, isDefault: true, updatedAtMs: 0, skillIds: [7] }
    const form = runtimeEditForm(row)
    form.skillIds.push(8)
    expect(row.skillIds).toEqual([7])
    const payload = runtimePayload('agent', form)
    form.skillIds.push(9)
    expect(payload.skillIds).toEqual([7, 8])
    expect(runtimePayload('model', form)).not.toHaveProperty('skillIds')
  })
  it('preserves explicit zero parameters and sends cleared parameters as null', () => {
    const form = runtimeEditForm({ id: 2, revision: 4, status: 1, isDefault: true, updatedAtMs: 0,
      agentName: '客服', agentCode: 'support', modelId: 1, temperature: 0, topP: 0, maxTokens: 100, maxIters: 30 })
    expect(runtimePayload('agent', form)).toMatchObject({ temperature: 0, topP: 0, maxTokens: 100, maxIters: 30, revision: 4 })
    form.temperature = form.topP = form.maxTokens = undefined
    const payload = runtimePayload('agent', form)
    expect(payload).toMatchObject({ temperature: null, topP: null, maxTokens: null })
    expect(payload).not.toHaveProperty('apiKey')
    expect(emptyRuntimeForm().status).toBe(0)
  })
})
