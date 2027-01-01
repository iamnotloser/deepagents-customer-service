import { describe, expect, it, vi } from 'vitest'
import { emptyRuntimeForm, runtimeEditForm, runtimePayload } from './runtimeConfig'

vi.mock('./request', () => ({ request: vi.fn() }))

describe('runtime form boundaries', () => {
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
