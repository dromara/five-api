import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { authApi } from '@/api/auth'

export const useAuthStore = defineStore('auth', () => {
  // The cookie is invisible to scripts; this only records whether asking the server is worthwhile.
  const signedIn = ref(localStorage.getItem('signed_in') === '1')
  localStorage.removeItem('token') // left by releases that kept the token here
  let signingOut: Promise<void> = Promise.resolve()
  const username = ref('')
  const role = ref<'platform_admin' | 'tenant' | ''>('')
  const roleName = computed(() => role.value)
  const isPlatformAdmin = computed(() => role.value === 'platform_admin')
  const mustChangePassword = ref(false)
  const profileLoaded = ref(false)
  let profileRequest: Promise<void> | null = null

  function markSignedIn() {
    signedIn.value = true
    localStorage.setItem('signed_in', '1')
  }

  async function login(user: string, password: string) {
    await signingOut // a late logout response must not clear the new cookie
    await authApi.login(user, password)
    markSignedIn()
    profileLoaded.value = false
    try { await ensureProfile() } catch (error) { logout(); throw error }
  }

  async function changePassword(oldPassword: string, newPassword: string) {
    await authApi.changePassword(oldPassword, newPassword)
    markSignedIn()
    mustChangePassword.value = false
  }

  function logout() {
    signingOut = authApi.logout().catch(() => undefined)
    signedIn.value = false
    username.value = ''
    role.value = ''
    mustChangePassword.value = false
    profileLoaded.value = false
    profileRequest = null
    localStorage.removeItem('signed_in')
  }

  async function fetchMe() {
    const res = await authApi.me()
    username.value = res.username
    role.value = res.role
    mustChangePassword.value = Boolean(res.must_change_password)
    profileLoaded.value = true
  }

  async function ensureProfile() {
    if (profileLoaded.value) return
    if (!profileRequest) profileRequest = fetchMe().finally(() => { profileRequest = null })
    await profileRequest
  }

  return { signedIn, username, role, roleName, isPlatformAdmin, mustChangePassword, profileLoaded,
    login, changePassword, logout, fetchMe, ensureProfile }
})
