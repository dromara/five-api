<template>
  <div class="settings-page">
    <div class="page-header"><div><h3>{{ t('nav.settings') }}</h3><p>{{ t('settings.subtitle') }}</p></div></div>
    <el-alert v-if="loadError" :title="t('settings.loadFailed')" type="error" :closable="false" show-icon class="load-error">
      <el-button text type="primary" @click="load">{{ t('settlements.refresh') }}</el-button>
    </el-alert>
    <SettlementNotice />
    <el-tabs v-model="activeTab" class="settings-tabs">
      <el-tab-pane name="general">
        <template #label><span>{{ t('settings.tabGeneral') }}</span><i v-if="dirtyGeneral" class="tab-dot" :title="t('settings.unsaved')" /></template>
        <el-card v-loading="showMask" shadow="never" class="settings-card">
          <el-form v-if="loaded" label-position="top" :disabled="!canWrite">
            <section class="settings-section">        <h4>{{ t('settings.logs') }}</h4>
        <el-form-item :label="t('settings.logRetention')">
          <el-input-number v-model="form.log_retention_days" value-on-clear="min" :min="0" :max="3650" :step="1" />
          <p class="hint">{{ t('settings.logRetentionHint') }}</p>
        </el-form-item>

</section>
            <section class="settings-section">        <h4>{{ t('settings.health') }}</h4>
        <el-form-item :label="t('settings.healthThreshold')">
          <el-input-number v-model="form.channel_health_threshold" value-on-clear="min" :min="1" :max="100" :step="1" />
        </el-form-item>
        <el-form-item :label="t('settings.healthInterval')">
          <el-input-number v-model="form.channel_health_check_interval" value-on-clear="min" :min="10" :max="86400" :step="10" />
          <p class="hint">{{ t('settings.healthHint') }}</p>
        </el-form-item>
</section>
            <section class="settings-section"><h4>{{ t('settings.cache') }}</h4>        <el-form-item :label="t('settings.autoCache')">
          <el-switch v-model="form.auto_cache_control" />
          <p class="hint">{{ t('settings.autoCacheHint') }}</p>
        </el-form-item>
</section>
          </el-form>
          <div v-if="loaded && canWrite" class="settings-footer"><span :class="{ changed: dirty }">{{ t(dirty ? 'settings.unsaved' : 'settings.upToDate') }}</span><span class="footer-actions"><el-button v-if="dirty" :disabled="saving" @click="discard">{{ t('settings.discard') }}</el-button><el-button type="primary" :loading="saving" :disabled="!dirty" @click="save">{{ t(activeTab === 'general' ? 'settings.saveGeneral' : 'settings.saveRouting') }}</el-button></span></div>
        </el-card>
      </el-tab-pane>
      <el-tab-pane name="routing">
        <template #label><span>{{ t('settings.tabRouting') }}</span><i v-if="dirtyRouting" class="tab-dot" :title="t('settings.unsaved')" /></template>
        <el-card v-loading="showMask" shadow="never" class="settings-card">
          <el-form v-if="loaded" label-position="top" :disabled="!canWrite">
            <section class="settings-section">        <h4>{{ t('settings.routing') }}</h4>
        <el-form-item :label="t('settings.sticky')">
          <el-switch v-model="form.sticky_session_enabled" />
          <p class="hint">{{ t('settings.stickyHint') }}</p>
        </el-form-item>
        <el-form-item :label="t('settings.stickyTtl')">
          <el-input-number v-model="form.sticky_session_ttl" value-on-clear="min" :disabled="!form.sticky_session_enabled" :min="60" :max="86400" :step="60" />
        </el-form-item>
        <el-form-item :label="t('settings.strategy')">
          <el-radio-group v-model="form.routing_strategy">
            <el-radio-button value="weighted">{{ t('settings.strategyWeighted') }}</el-radio-button>
            <el-radio-button value="least_busy">{{ t('settings.strategyLeastBusy') }}</el-radio-button>
            <el-radio-button value="latency">{{ t('settings.strategyLatency') }}</el-radio-button>
          </el-radio-group>
          <p class="hint">{{ t('settings.strategyHint') }}</p>
        </el-form-item>
</section>
          </el-form>
          <div v-if="loaded && canWrite" class="settings-footer"><span :class="{ changed: dirty }">{{ t(dirty ? 'settings.unsaved' : 'settings.upToDate') }}</span><span class="footer-actions"><el-button v-if="dirty" :disabled="saving" @click="discard">{{ t('settings.discard') }}</el-button><el-button type="primary" :loading="saving" :disabled="!dirty" @click="save">{{ t(activeTab === 'general' ? 'settings.saveGeneral' : 'settings.saveRouting') }}</el-button></span></div>
        </el-card>
      </el-tab-pane>
      <el-tab-pane :label="t('settings.tabAlerts')" name="alerts" lazy><AlertSettings /></el-tab-pane>
      <el-tab-pane :label="t('settings.tabMetrics')" name="metrics" lazy><MetricsToken /></el-tab-pane>
      <el-tab-pane v-if="canWrite" :label="t('token.tab')" name="tokens" lazy><ManagementTokens /></el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { settingsApi, type GatewaySettings } from '@/api/settings'
import AlertSettings from '@/components/AlertSettings.vue'
import MetricsToken from '@/components/MetricsToken.vue'
import ManagementTokens from '@/components/ManagementTokens.vue'
import SettlementNotice from '@/components/SettlementNotice.vue'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'
import { useDelayedFlag } from '@/utils/delayedFlag'

const { t } = useI18n()
const auth = useAuthStore()
const canWrite = computed(() => auth.isPlatformAdmin)
const loading = ref(false)
const showMask = useDelayedFlag(loading)
const saving = ref(false)
const activeTab = ref('general')
const loaded = ref(false), loadError = ref(false)
const saved = reactive({ general: '', routing: '' })
const isDirty = (tab: 'general' | 'routing') => loaded.value && JSON.stringify(payload(tab)) !== saved[tab]
const dirtyGeneral = computed(() => isDirty('general'))
const dirtyRouting = computed(() => isDirty('routing'))
const dirty = computed(() => (activeTab.value === 'general' ? dirtyGeneral.value : activeTab.value === 'routing' ? dirtyRouting.value : false))
const anyDirty = computed(() => dirtyGeneral.value || dirtyRouting.value)
const form = reactive<GatewaySettings>({
  log_retention_days: 90,
  channel_health_threshold: 3,
  channel_health_check_interval: 60,
  sticky_session_enabled: true,
  sticky_session_ttl: 900,
  routing_strategy: 'weighted',
  auto_cache_control: false,
})

function apply(data: GatewaySettings, scope = 'all') {
  if (scope !== 'routing') {
    form.log_retention_days = data.log_retention_days
    form.channel_health_threshold = data.channel_health_threshold
    form.channel_health_check_interval = data.channel_health_check_interval
    form.auto_cache_control = data.auto_cache_control ?? false
  }
  if (scope !== 'general') {
    form.sticky_session_enabled = data.sticky_session_enabled
    form.sticky_session_ttl = data.sticky_session_ttl
    form.routing_strategy = data.routing_strategy ?? 'weighted'
  }
}

function payload(tab: string): Partial<GatewaySettings> {
  return tab === 'general' ? {
    log_retention_days: form.log_retention_days, channel_health_threshold: form.channel_health_threshold,
    channel_health_check_interval: form.channel_health_check_interval, auto_cache_control: form.auto_cache_control,
  } : {
    sticky_session_enabled: form.sticky_session_enabled, sticky_session_ttl: form.sticky_session_ttl,
    routing_strategy: form.routing_strategy,
  }
}

async function load() {
  loading.value = true
  try {
    loadError.value = false
    apply(await settingsApi.get())
    loaded.value = true
    saved.general = JSON.stringify(payload('general')); saved.routing = JSON.stringify(payload('routing'))
  } catch {
    loadError.value = true
    ElMessage.error(t('settings.loadFailed'))
  } finally {
    loading.value = false
  }
}

function discard() {
  const tab = activeTab.value as 'general' | 'routing'
  Object.assign(form, JSON.parse(saved[tab]) as Partial<GatewaySettings>)
}

async function save() {
  const tab = activeTab.value as 'general' | 'routing'
  saving.value = true
  try {
    apply(await settingsApi.save(payload(tab)), tab)
    saved[tab] = JSON.stringify(payload(tab))
    ElMessage.success(t('common.saved'))
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : t('common.saveFailed'))
  } finally {
    saving.value = false
  }
}

// Edits to both tabs live in the page until saved, so warn before they are lost.
const warnOnUnload = (event: BeforeUnloadEvent) => { if (anyDirty.value) event.preventDefault() }
onMounted(() => { load(); window.addEventListener('beforeunload', warnOnUnload) })
onBeforeUnmount(() => window.removeEventListener('beforeunload', warnOnUnload))
onBeforeRouteLeave(async () => {
  if (!anyDirty.value) return true
  try {
    await ElMessageBox.confirm(t('settings.leaveConfirm'), t('settings.unsaved'), {
      type: 'warning', confirmButtonText: t('settings.leave'), cancelButtonText: t('common.cancel'),
    })
    return true
  } catch { return false }
})
</script>

<style scoped>
.settings-page { max-width: 1180px; margin: 0 auto; }
.settings-tabs { --el-tabs-header-height: 44px; }
.settings-tabs :deep(.el-tabs__header) { margin-bottom: 18px; }
.settings-tabs :deep(.el-tabs__item) { font-weight: 500; }
.settings-tabs :deep(.el-card) { margin-top: 0 !important; border-radius: 10px; }
/* Reserve the height of the loaded form so the card does not jump when the data arrives. */
.settings-card { min-height: 340px; }
.settings-section { padding-bottom: 20px; margin-bottom: 20px; border-bottom: 1px solid var(--fa-border); }
.settings-section:last-of-type { border-bottom: 0; padding-bottom: 0; margin-bottom: 0; }
.settings-section :deep(.el-form-item) { margin-bottom: 18px; }
.settings-section :deep(.el-form-item:last-child) { margin-bottom: 0; }
.settings-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 24px -20px -20px; padding: 16px 20px; border-top: 1px solid var(--fa-border); background: var(--fa-soft); }
.settings-footer > span:first-child { font-size: 13px; color: var(--fa-text-3); }
.footer-actions { display: inline-flex; gap: 8px; }
.tab-dot { display: inline-block; width: 6px; height: 6px; margin-left: 6px; border-radius: 50%; background: var(--el-color-warning); vertical-align: middle; }
.settings-footer .changed { color: var(--el-color-warning); }
.load-error { margin-bottom: 16px; }
@media (max-width: 720px) {
  .settings-footer { padding: 12px; }
}

h4 {
  margin: 8px 0 12px;
  font-size: 14px;
  font-weight: 650;
  color: var(--fa-text);
}

h4:not(:first-child) {
  margin-top: 20px;
}

.hint {
  margin: 6px 0 0;
  width: 100%;
  font-size: 13px;
  line-height: 1.5;
  color: var(--fa-text-2);
}
</style>
