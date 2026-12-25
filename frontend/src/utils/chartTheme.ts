import { computed } from 'vue'
import { useThemeStore } from '@/stores/theme'

/**
 * ECharts options carry their own colors, so a dark page needs them rewritten.
 * Wrap an option with `themed(option)` in the template and it re-renders when the theme flips.
 */
export function useChartTheme() {
  const theme = useThemeStore()
  const palette = computed(() => theme.current === 'dark'
    ? { text: '#a3a3a3', line: '#3f3f46', split: '#27272a' }
    : { text: '#737373', line: '#e5e5e5', split: '#f5f5f5' })

  function themed<T extends Record<string, any>>(option: T): T {
    const p = palette.value
    const axis = (value: any): any => {
      if (!value) return value
      const paint = (a: any) => ({
        ...a,
        axisLine: { ...a.axisLine, lineStyle: { ...a.axisLine?.lineStyle, color: p.line } },
        axisLabel: { ...a.axisLabel, color: p.text },
        nameTextStyle: { ...a.nameTextStyle, color: p.text },
        splitLine: a.splitLine?.show === false ? a.splitLine
          : { ...a.splitLine, lineStyle: { ...a.splitLine?.lineStyle, color: p.split } },
      })
      return Array.isArray(value) ? value.map(paint) : paint(value)
    }
    const next: Record<string, any> = { ...option, textStyle: { color: p.text, ...option.textStyle } }
    if (option.xAxis) next.xAxis = axis(option.xAxis)
    if (option.yAxis) next.yAxis = axis(option.yAxis)
    if (option.legend) next.legend = { ...option.legend, textStyle: { color: p.text, ...option.legend.textStyle } }
    return next as T
  }

  return { themed }
}
