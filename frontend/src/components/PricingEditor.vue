<template>
  <div class="pricing-editor">
    <el-form-item :label="t('prices.billingMode')">
      <el-radio-group v-model="mode">
        <el-radio-button value="token">{{ t('prices.modeToken') }}</el-radio-button>
        <el-radio-button value="request">{{ t('prices.modeRequest') }}</el-radio-button>
      </el-radio-group>
    </el-form-item>

    <template v-if="mode === 'token'">
      <div class="price-grid">
        <el-form-item :label="t('prices.inputShort')">
          <el-input-number v-model="form.prompt_price" :min="0" :precision="4" :step="0.1" :controls="false" class="num">
            <template #prefix>$</template>
          </el-input-number>
        </el-form-item>
        <el-form-item :label="t('prices.outputShort')">
          <el-input-number v-model="form.completion_price" :min="0" :precision="4" :step="0.1" :controls="false" class="num">
            <template #prefix>$</template>
          </el-input-number>
        </el-form-item>
        <el-form-item :label="t('prices.cachedShort')">
          <el-input-number v-model="form.cached_price" :min="0" :precision="4" :step="0.1" :controls="false" class="num">
            <template #prefix>$</template>
          </el-input-number>
        </el-form-item>
      </div>
      <div class="form-hint">
        {{ t('prices.perMillionHint') }}
        <span v-if="ratioText" class="ratio">{{ ratioText }}</span>
      </div>
      <div v-if="num(form.request_price) > 0" class="form-hint warning">{{ t('prices.mixedWarning', { price: form.request_price }) }}</div>

      <el-button text type="primary" size="small" class="advanced-toggle" @click="advanced = !advanced">
        {{ t('prices.advanced') }}
        <el-icon class="arrow" :class="{ open: advanced }"><ArrowDown /></el-icon>
        <span v-if="!advanced && advancedCount" class="advanced-count">{{ t('prices.advancedSet', { count: advancedCount }) }}</span>
      </el-button>

      <div v-show="advanced" class="advanced">
        <div class="price-grid">
          <el-form-item :label="t('prices.cacheWriteShort')">
            <el-input-number v-model="form.cache_write_price" :min="0" :precision="4" :step="0.1" :controls="false"
              :value-on-clear="null" :placeholder="t('prices.sameAsInput')" class="num">
              <template #prefix>$</template>
            </el-input-number>
          </el-form-item>
        </div>
        <div class="form-hint">{{ t('prices.cacheWriteHint') }}</div>

        <div class="block">
          <div class="block-title">{{ t('prices.sectionTiers') }}</div>
          <div class="form-hint">{{ t('prices.tiersHint') }}</div>
          <table v-if="form.tiers.length" class="tier-table">
            <thead>
              <tr>
                <th>{{ t('prices.tierAbove') }}</th>
                <th v-for="key in BANDS" :key="key">{{ t(BAND_LABELS[key]) }}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              <TierRow v-for="(band, index) in form.tiers" :key="index" :band="band" :keys="[...BANDS]" @remove="form.tiers.splice(index, 1)" />
            </tbody>
          </table>
          <el-button size="small" @click="addTier">{{ t('prices.addTier') }}</el-button>
        </div>

        <div class="block">
          <div class="block-title">{{ t('prices.sectionTime') }}</div>
          <div class="form-hint">{{ t('prices.windowsHint') }}</div>
          <table v-if="form.time_windows.length" class="tier-table">
            <thead>
              <tr>
                <th>{{ t('prices.windowStart') }}</th>
                <th>{{ t('prices.windowEnd') }}</th>
                <th>{{ t('prices.windowMult') }}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              <tr v-for="(window, index) in form.time_windows" :key="index">
                <td>
                  <el-select v-model="window.start" filterable style="width: 110px">
                    <el-option v-for="option in HALF_HOURS" :key="option" :label="minuteLabel(option)" :value="option" />
                  </el-select>
                </td>
                <td>
                  <el-select v-model="window.end" filterable style="width: 110px">
                    <el-option v-for="option in END_MINUTES" :key="option" :label="minuteLabel(option)" :value="option" />
                  </el-select>
                </td>
                <td><el-input-number v-model="window.multiplier" :min="0.0001" :precision="4" :step="0.1" :controls="false" style="width: 100px" /></td>
                <td><el-button text type="danger" size="small" @click="form.time_windows.splice(index, 1)">{{ t('common.delete') }}</el-button></td>
              </tr>
            </tbody>
          </table>
          <el-button size="small" @click="addWindow">{{ t('prices.addWindow') }}</el-button>
        </div>
      </div>
    </template>

    <template v-else>
      <el-form-item :label="t('prices.requestPrice')">
        <el-input-number v-model="form.request_price" :min="0" :precision="4" :step="0.01" :controls="false" class="num">
          <template #prefix>$</template>
        </el-input-number>
        <div class="form-hint">{{ t('prices.requestHint') }}</div>
      </el-form-item>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowDown } from '@element-plus/icons-vue'
import TierRow from '@/components/TierRow.vue'
import type { PricingForm } from '@/api/model_prices'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/messages'

const props = defineProps<{ form: PricingForm }>()
const { t } = useI18n()

const BANDS = ['input', 'output', 'cache_read', 'cache_write'] as const
const BAND_LABELS: Record<(typeof BANDS)[number], MessageKey> = {
  input: 'prices.inputShort',
  output: 'prices.outputShort',
  cache_read: 'prices.cachedShort',
  cache_write: 'prices.cacheWriteShort',
}
const HALF_HOURS = Array.from({ length: 48 }, (_, index) => index * 30)
// Windows are inclusive, so a window ending on the hour ends at :59 / :29.
const END_MINUTES = HALF_HOURS.map(minute => minute + 29)

const mode = ref<'token' | 'request'>('token')
const advanced = ref(false)

const num = (value: number | null | undefined) => Number(value || 0)

const advancedCount = computed(() => {
  const form = props.form
  let count = 0
  if (form.cache_write_price != null && num(form.cache_write_price) !== num(form.prompt_price)) count++
  if (form.tiers.length) count++
  if (form.time_windows.length) count++
  return count
})

// Each opened form picks its mode and folding from what is saved, never from the model name.
watch(() => props.form, form => {
  const tokenless = num(form.prompt_price) === 0 && num(form.completion_price) === 0 && num(form.cached_price) === 0
  mode.value = tokenless && num(form.request_price) > 0 && !form.tiers.length ? 'request' : 'token'
  // A cache write equal to input is the default; show it as empty.
  if (form.cache_write_price != null && num(form.cache_write_price) === num(form.prompt_price)) form.cache_write_price = null
  advanced.value = mode.value === 'token' && advancedCount.value > 0
}, { immediate: true })

const ratioText = computed(() => {
  const input = num(props.form.prompt_price)
  if (input <= 0) return ''
  const parts = [`${t('prices.completionRatio')} ×${+(num(props.form.completion_price) / input).toFixed(4)}`]
  if (num(props.form.cached_price) > 0) parts.push(`${t('prices.cacheRatio')} ×${+(num(props.form.cached_price) / input).toFixed(4)}`)
  return parts.join(' · ')
})

function minuteLabel(minute: number) {
  return `${String(Math.floor(minute / 60) % 24).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`
}

function addTier() {
  const tiers = props.form.tiers
  tiers.push({ above_tokens: tiers.length ? tiers[tiers.length - 1].above_tokens + 100000 : 200000 })
}
function addWindow() { props.form.time_windows.push({ start: 990, end: 1439, multiplier: 0.5 }) }

function payload() {
  const form = props.form
  if (mode.value === 'request') {
    return {
      model: form.model,
      prompt_price: 0,
      completion_price: 0,
      cached_price: 0,
      cache_write_price: 0,
      request_price: form.request_price,
      tiers: null,
      time_windows: null,
    }
  }
  const bands = form.tiers
    .filter(tier => tier.above_tokens > 0)
    .sort((a, b) => a.above_tokens - b.above_tokens)
    .map(tier => {
      const band: Record<string, any> = { above_tokens: tier.above_tokens }
      for (const key of BANDS) if (tier[key] != null) band[key] = tier[key]
      return band
    })
  return {
    model: form.model,
    prompt_price: form.prompt_price,
    completion_price: form.completion_price,
    cached_price: form.cached_price,
    // Empty means "same as input"; send it explicitly so an edit follows a new input price.
    cache_write_price: form.cache_write_price ?? form.prompt_price,
    // By tokens and per request are exclusive, as in new-api.
    request_price: 0,
    tiers: bands.length ? { mode: 'jump', bands } : null,
    time_windows: form.time_windows.length ? form.time_windows : null,
  }
}
defineExpose({ payload })
</script>

<style scoped>
.price-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0 12px; }
.price-grid.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.price-grid :deep(.el-form-item) { margin-bottom: 6px; }
.num { width: 100%; }
.num :deep(.el-input__inner) { text-align: left; }
.form-hint { font-size: 12px; color: var(--fa-text-3); line-height: 1.5; margin-top: 2px; }
.ratio { margin-left: 8px; color: var(--fa-text-2); }
.form-hint.warning { color: #f59e0b; }
.advanced-toggle { margin: 12px 0 4px; padding-left: 0; }
.arrow { margin-left: 4px; transition: transform .2s; }
.arrow.open { transform: rotate(180deg); }
.advanced-count { margin-left: 8px; color: var(--fa-text-3); font-weight: normal; }
.advanced { padding: 12px; border: 1px solid var(--fa-border); border-radius: 6px; }
.block { margin-top: 16px; }
.block > .el-button { margin-top: 6px; }
.block-title { font-size: 13px; font-weight: 600; color: var(--fa-text-1); }
.tier-table { width: 100%; border-collapse: collapse; margin: 6px 0 8px; }
.tier-table th { font-size: 12px; color: var(--fa-text-3); text-align: left; padding: 2px 4px; font-weight: 500; }
.tier-table td { padding: 2px 4px; vertical-align: middle; }
@media (max-width: 640px) {
  .price-grid, .price-grid.two { grid-template-columns: minmax(0, 1fr); }
}
</style>
