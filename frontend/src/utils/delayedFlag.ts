import { onBeforeUnmount, ref, watch, type Ref } from 'vue'

/**
 * A copy of `source` that turns on only after it has stayed on for `delay` ms.
 * A loading mask for a request that answers in 100 ms is a grey flash, not feedback.
 */
export function useDelayedFlag(source: Ref<boolean>, delay = 300) {
  const shown = ref(false)
  let timer: ReturnType<typeof setTimeout> | undefined
  watch(source, (value) => {
    if (timer) clearTimeout(timer)
    if (value) timer = setTimeout(() => { shown.value = true }, delay)
    else shown.value = false
  }, { immediate: true })
  onBeforeUnmount(() => { if (timer) clearTimeout(timer) })
  return shown
}
