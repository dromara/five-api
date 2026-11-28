<template>
  <el-dialog v-model="visible" :title="t('probe.scheduleTitle')" width="min(620px, 95%)">
    <div v-loading="loading" class="settings-body">
      <!-- availability -->
      <section class="group">
        <header>
          <div><h4>{{ t('probe.tabHealth') }}</h4><p>{{ t('probe.setHealthDesc') }}</p></div>
          <el-switch v-model="form.health_enabled" />
        </header>
        <div class="freq" :class="{ off: !form.health_enabled }">
          <span>{{ t('probe.frequency') }}</span>
          <el-select v-model="form.health_interval_seconds" :disabled="!form.health_enabled" style="width: 180px">
            <el-option v-for="opt in options(HEALTH_PRESETS, form.health_interval_seconds)" :key="opt.value" :value="opt.value" :label="opt.label" />
          </el-select>
        </div>
      </section>

      <!-- degradation: opt-in, because every run costs upstream tokens -->
      <section class="group risk">
        <header class="group-head">
          <div><h4>{{ t('probe.tabDegradation') }}</h4><p>{{ t('probe.setDegradationDesc') }}</p></div>
          <el-tag size="small" type="warning" effect="plain">{{ t('probe.offByDefault') }}</el-tag>
        </header>

        <div class="kind">
          <header>
            <div><strong>{{ t('probe.tabSvg') }}</strong><p>{{ t('probe.setSvgDesc') }}</p></div>
            <el-switch v-model="form.svg_enabled" />
          </header>
          <div class="freq" :class="{ off: !form.svg_enabled }">
            <span>{{ t('probe.frequency') }}</span>
            <el-select v-model="form.svg_interval_seconds" :disabled="!form.svg_enabled" style="width: 180px">
              <el-option v-for="opt in options(DEGRADATION_PRESETS, form.svg_interval_seconds)" :key="opt.value" :value="opt.value" :label="opt.label" />
            </el-select>
            <span class="est">{{ perDay(form.svg_interval_seconds, 'svg') }}</span>
          </div>
        </div>

        <div class="kind">
          <header>
            <div><strong>{{ t('probe.tabQuestions') }}</strong><p>{{ t('probe.setQuestionsDesc') }}</p></div>
            <el-switch v-model="form.capability_enabled" />
          </header>
          <div class="freq" :class="{ off: !form.capability_enabled }">
            <span>{{ t('probe.frequency') }}</span>
            <el-select v-model="form.capability_interval_seconds" :disabled="!form.capability_enabled" style="width: 180px">
              <el-option v-for="opt in options(DEGRADATION_PRESETS, form.capability_interval_seconds)" :key="opt.value" :value="opt.value" :label="opt.label" />
            </el-select>
            <span class="est">{{ perDay(form.capability_interval_seconds, 'capability') }}</span>
          </div>
        </div>
      </section>

      <!-- what the probes actually spent -->
      <section class="spend">
        <strong>{{ t('probe.spent24') }}</strong>
        <template v-if="cost">
          <span class="amount">{{ money(cost.cost) }}</span>
          <span class="muted">{{ t('probe.spentRuns', { n: cost.runs }) }}</span>
          <span v-for="(item, kind) in cost.by_kind" :key="kind" class="chip">{{ kindName(String(kind)) }} {{ item.runs }} · {{ money(item.cost) }}</span>
        </template>
        <span v-else class="muted">—</span>
      </section>
      <el-alert :title="t('probe.scheduleHint')" type="info" :closable="false" show-icon />
    </div>
    <template #footer>
      <el-button @click="visible = false">{{ t('common.cancel') }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="loading" @click="save">{{ t('common.save') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { modelsApi } from '@/api/models'
import { useI18n } from '@/i18n'

const visible = defineModel<boolean>({ default: false })
const emit = defineEmits<{ updated: [] }>()
const { t } = useI18n()
const loading = ref(false), saving = ref(false)
const cost = ref<null | { cost: number; runs: number; by_kind: Record<string, { runs: number; cost: number }> }>(null)
const form = reactive({
  health_enabled: true, health_interval_seconds: 900,
  capability_enabled: false, capability_interval_seconds: 86400,
  svg_enabled: false, svg_interval_seconds: 3600,
})

const MIN = 60, HOUR = 3600, DAY = 86400
// The server bounds are 1 minute to 1 day for availability and 30 minutes to 7 days for the degradation checks.
const HEALTH_PRESETS = [5 * MIN, 10 * MIN, 15 * MIN, 30 * MIN, HOUR, 6 * HOUR, DAY]
const DEGRADATION_PRESETS = [30 * MIN, HOUR, 2 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 3 * DAY, 7 * DAY]
function label(seconds: number) {
  if (seconds >= DAY && seconds % DAY === 0) return t('probe.everyDays', { n: seconds / DAY })
  if (seconds >= HOUR) return t('probe.everyHours', { n: Math.round((seconds / HOUR) * 10) / 10 })
  return t('probe.everyMinutes', { n: Math.round(seconds / MIN) })
}
// A saved value that is not a preset (set through the API, say) stays selectable instead of vanishing.
function options(presets: number[], current: number) {
  const values = presets.includes(current) ? presets : [...presets, current].sort((a, b) => a - b)
  return values.map(value => ({ value, label: label(value) }))
}

// A rough per-day spend from the last measured run of each kind, so the choice of frequency has a price tag.
function perDay(seconds: number, kind: 'svg' | 'capability') {
  const average = cost.value?.by_kind?.[kind]
  if (!average || !average.runs || !average.cost) return ''
  return t('probe.perDay', { amount: money((average.cost / average.runs) * (DAY / seconds)) })
}
const money = (value: number) => '$' + (value < 0.01 ? value.toFixed(4) : value.toFixed(2))
const kindName = (kind: string) => t(kind === 'health' ? 'probe.tabHealth' : kind === 'svg' ? 'probe.tabSvg' : 'probe.tabQuestions')

watch(visible, async value => {
  if (!value) return
  loading.value = true
  try {
    const data = await modelsApi.checkSettings()
    Object.assign(form, data.config)
    cost.value = data.cost_24h ?? null
  } catch { ElMessage.error(t('settings.loadFailed')) } finally { loading.value = false }
})
async function save() {
  saving.value = true
  try { await modelsApi.saveCheckSettings(form); visible.value = false; emit('updated'); ElMessage.success(t('common.saved')) }
  catch { ElMessage.error(t('common.saveFailed')) } finally { saving.value = false }
}
</script>

<style scoped>
.settings-body { display: flex; flex-direction: column; gap: 14px; }
.group { border: 1px solid var(--fa-border); border-radius: 8px; padding: 14px 16px; }
.group.risk { border-color: var(--el-color-warning-light-5); background: var(--fa-soft); }
.group > header, .kind > header, .group-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.group h4 { margin: 0 0 4px; font-size: 14px; }
.group p { margin: 0; font-size: 12px; line-height: 1.6; color: var(--fa-text-3); }
.kind { margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--fa-border); }
.kind strong { font-size: 13px; }
.freq { display: flex; align-items: center; gap: 12px; margin-top: 10px; flex-wrap: wrap; font-size: 13px; }
.freq.off { opacity: 0.55; }
.est { font-size: 12px; color: var(--fa-text-3); }
.spend { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; font-size: 13px; padding: 10px 14px; border-radius: 8px; background: var(--fa-soft); }
.amount { font-size: 18px; font-weight: 600; color: var(--fa-text); }
.muted { color: var(--fa-text-3); font-size: 12px; }
.chip { font-size: 12px; color: var(--fa-text-2); padding: 1px 8px; border: 1px solid var(--fa-border); border-radius: 10px; }
</style>
