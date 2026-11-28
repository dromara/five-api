import { defineStore } from 'pinia'
import { ref } from 'vue'

export type ThemeMode = 'light' | 'dark'

function initialTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem('theme')
    if (saved === 'light' || saved === 'dark') return saved
  } catch {
    // Storage can be blocked; fall back to the system preference.
  }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export const useThemeStore = defineStore('theme', () => {
  const current = ref<ThemeMode>(initialTheme())

  function apply(mode: ThemeMode) {
    current.value = mode
    document.documentElement.classList.toggle('dark', mode === 'dark')
    try {
      localStorage.setItem('theme', mode)
    } catch {
      // Not persisting is fine; the choice still applies to this session.
    }
  }

  apply(current.value)

  return { current, setTheme: apply, toggle: () => apply(current.value === 'dark' ? 'light' : 'dark') }
})
