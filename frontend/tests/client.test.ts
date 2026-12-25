import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
const logout = vi.fn()
const push = vi.fn()

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ profileLoaded: true, mustChangePassword: false, logout }),
}))
vi.mock('@/router', () => ({ default: { push } }))

describe('api client', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    logout.mockReset()
    push.mockReset()
  })

  it('logs out on 401 after the profile has loaded', async () => {
    const client = (await import('@/api/client')).default
    const adapter = vi.fn().mockRejectedValue({ response: { status: 401, data: {} } })
    client.defaults.adapter = adapter
    await expect(client.get('/keys')).rejects.toBeTruthy()
    expect(logout).toHaveBeenCalled()
    expect(push).toHaveBeenCalledWith('/login')
  })

  it('sends a password-change refusal to the password page', async () => {
    const client = (await import('@/api/client')).default
    client.defaults.adapter = vi.fn().mockRejectedValue({
      response: { status: 403, data: { detail: 'Password change required' } },
    })
    await expect(client.get('/keys')).rejects.toBeTruthy()
    expect(push).toHaveBeenCalledWith('/password')
  })
})
