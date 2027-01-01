import { afterEach, expect, it, vi } from 'vitest'
import { clearRegistrationCredentials, setRegistrationCredentials, takeRegistrationCredentials } from './registrationCredentials'

afterEach(() => {
  clearRegistrationCredentials()
  vi.useRealTimers()
})

it('clears pending credentials after one minute', () => {
  vi.useFakeTimers()
  setRegistrationCredentials({ username: 'user', password: 'secret' })
  vi.advanceTimersByTime(60_000)
  expect(takeRegistrationCredentials()).toBeUndefined()
})
