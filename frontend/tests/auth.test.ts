import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const login = vi.fn()
const logout = vi.fn()
const me = vi.fn()

vi.mock('@/api/auth', () => ({
  authApi: {
    login: (...args: unknown[]) => login(...args),
    logout: (...args: unknown[]) => logout(...args),
    me: (...args: unknown[]) => me(...args),
    changePassword: vi.fn(),
  },
}))

describe('auth store', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    login.mockReset()
    logout.mockReset()
    me.mockReset()
    logout.mockResolvedValue(undefined)
  })

  it('marks the session after login and loads the profile once', async () => {
    login.mockResolvedValue({})
    me.mockResolvedValue({ username: 'admin', role: 'platform_admin', must_change_password: false })
    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore()
    await auth.login('admin', 'secret')
    expect(auth.signedIn).toBe(true)
    expect(localStorage.getItem('signed_in')).toBe('1')
    expect(auth.isPlatformAdmin).toBe(true)
    await Promise.all([auth.ensureProfile(), auth.ensureProfile()])
    expect(me).toHaveBeenCalledTimes(1)
  })

  it('clears the session on logout', async () => {
    login.mockResolvedValue({})
    me.mockResolvedValue({ username: 'tenant', role: 'tenant', must_change_password: false })
    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore()
    await auth.login('tenant', 'secret')
    auth.logout()
    expect(auth.signedIn).toBe(false)
    expect(auth.role).toBe('')
    expect(localStorage.getItem('signed_in')).toBeNull()
  })
})

describe('auth store change password', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    logout.mockReset()
    me.mockReset()
    logout.mockResolvedValue(undefined)
  })

  it('clears the forced password-change flag after success', async () => {
    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore()
    auth.mustChangePassword = true
    const changePassword = vi.fn().mockResolvedValue({})
    const authApi = (await import('@/api/auth')).authApi as unknown as { changePassword: typeof changePassword }
    authApi.changePassword = changePassword
    await auth.changePassword('old-pass', 'New-Password-9')
    expect(changePassword).toHaveBeenCalledWith('old-pass', 'New-Password-9')
    expect(auth.mustChangePassword).toBe(false)
    expect(auth.signedIn).toBe(true)
  })
})
