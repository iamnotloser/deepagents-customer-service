import { describe, expect, it } from 'vitest'
import config from '../vite.config'

describe('Python 移植版开发服务', () => {
  it('只监听本机，并将管理接口代理至 Python 后端', () => {
    expect(config.server?.host).toBe('127.0.0.1')
    expect(config.server?.port).toBe(5178)
    expect(config.server?.proxy).toEqual(expect.objectContaining({
      '/api': expect.objectContaining({ target: 'http://127.0.0.1:18100' }),
    }))
  })
})
