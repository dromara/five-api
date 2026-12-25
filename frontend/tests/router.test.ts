import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const me = vi.fn()

vi.mock('@/api/auth', () => ({
  authApi: { login: vi.fn(), logout: vi.fn().mockResolvedValue(undefined), me: (...args: unknown[]) => me(...args), changePassword: vi.fn() },
}))

describe('router guards', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    me.mockReset()
  })

  it('sends a signed-out visitor to login', async () => {
    const router = (await import('@/router')).default
    await router.push('/channels')
    expect(router.currentRoute.value.name).toBe('Login')
  })

  it('keeps a tenant off administrator pages', async () => {
    localStorage.setItem('signed_in', '1')
    me.mockResolvedValue({ username: 'tenant', role: 'tenant', must_change_password: false })
    const router = (await import('@/router')).default
    await router.push('/channels')
    expect(router.currentRoute.value.path).toBe('/keys')
  })
})
