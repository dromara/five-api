<template>
  <div>
    <div class="page-header">
      <div>
        <h3>{{ t('nav.security') }}</h3>
        <p>{{ t('security.subtitle') }}</p>
      </div>
    </div>

    <el-card v-loading="loading" shadow="never" class="setting-card">
      <div class="setting-row">
        <div>
          <div class="setting-title">{{ t('security.keywordTitle') }}</div>
          <p class="setting-desc">{{ t('security.keywordDesc') }}</p>
        </div>
        <el-switch
          v-model="enabled"
          :disabled="!auth.isPlatformAdmin || saving"
          @change="saveEnabled"
        />
      </div>
    </el-card>

    <el-card shadow="never" class="setting-card" style="margin-top: 12px">
      <div class="setting-row">
        <div>
          <div class="setting-title">{{ t('security.secretTitle') }}</div>
          <p class="setting-desc">{{ t('security.secretDesc') }}</p>
        </div>
        <el-switch
          v-model="secretScan"
          :disabled="!auth.isPlatformAdmin || savingSecrets"
          @change="saveSecretScan"
        />
      </div>
    </el-card>

    <el-card shadow="never" class="setting-card" style="margin-top: 12px">
      <div class="setting-row">
        <div>
          <div class="setting-title">{{ t('security.auditTitle') }}</div>
          <p class="setting-desc">{{ t('security.auditDesc') }}</p>
        </div>
        <el-switch
          v-model="inferenceAudit"
          :disabled="!auth.isPlatformAdmin || savingAudit"
          @change="saveInferenceAudit"
        />
      </div>
    </el-card>

    <el-card shadow="never" class="setting-card" style="margin-top: 12px">
      <div class="setting-row">
        <div>
          <div class="setting-title">{{ t('security.aiTitle') }}</div>
          <p class="setting-desc">
            {{ t('security.aiDesc', {
              system: limits.system_chars,
              user: limits.user_chars,
              days: limits.cache_seconds / 86400,
              min: limits.min_chars,
            }) }}
          </p>
        </div>
        <el-switch
          v-model="ai.enabled"
          :disabled="!auth.isPlatformAdmin || savingAi"
          @change="saveAi"
        />
      </div>
      <div class="add-row">
        <el-select
          v-model="ai.model"
          filterable
          clearable
          :loading="modelsLoading"
          :placeholder="t('security.aiModel')"
          style="width: 420px; max-width: 100%"
          :disabled="!auth.isPlatformAdmin"
          :no-data-text="t('security.aiNoModels')"
        >
          <el-option
            v-for="option in modelOptions"
            :key="option.model"
            :value="option.model"
            :label="option.model"
            :disabled="option.disabled"
          >
            <span class="model-option-name">{{ option.model }}</span>
            <span class="model-option-meta">{{ option.meta }}</span>
          </el-option>
        </el-select>
        <el-button
          v-if="auth.isPlatformAdmin"
          :loading="savingAi"
          @click="saveAi"
        >
          {{ t('common.save') }}
        </el-button>
      </div>
      <p v-if="aiModelProblem" class="ai-model-problem">{{ aiModelProblem }}</p>
      <p v-else class="ai-model-hint">{{ t('security.aiModelHint') }}</p>
    </el-card>

    <el-card shadow="never" style="margin-top: 12px">
      <div v-if="auth.isPlatformAdmin" class="add-row">
        <el-input v-model="draft" :placeholder="t('security.keywordPlaceholder')" maxlength="64" style="max-width: 360px" />
        <el-button type="primary" :disabled="draft.trim().length < 2" @click="addKeyword">{{ t('common.add') }}</el-button>
      </div>

      <el-table :data="keywords" style="width: 100%">
        <el-table-column prop="keyword" :label="t('security.keyword')" min-width="180" />
        <el-table-column :label="t('common.enabled')" width="110" align="center">
          <template #default="{ row }">
            <el-switch
              :model-value="row.is_enabled"
              :disabled="!auth.isPlatformAdmin"
              @change="(value: boolean) => toggleKeyword(row, value)"
            />
          </template>
        </el-table-column>
        <el-table-column v-if="auth.isPlatformAdmin" label="" width="100" align="right">
          <template #default="{ row }">
            <el-button link type="danger" @click="removeKeyword(row)">{{ t('common.delete') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { securityApi } from '@/api/security'
import { modelsApi } from '@/api/models'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'

const { t } = useI18n()

const auth = useAuthStore()
const loading = ref(false)
const saving = ref(false)
const savingSecrets = ref(false)
const savingAudit = ref(false)
const savingAi = ref(false)
const enabled = ref(false)
const secretScan = ref(false)
const inferenceAudit = ref(false)
const keywords = ref<any[]>([])
const draft = ref('')
const limits = ref({
  system_chars: 400,
  user_chars: 1200,
  min_chars: 24,
  cache_seconds: 604800,
})
const ai = ref({ enabled: false, model: '' })
// The audit posts to /v1/chat/completions of a channel, so only models some OpenAI-protocol channel serves can be picked.
const channelModels = ref<{ model: string; providers: string[]; channel_count: number }[]>([])
const modelsLoading = ref(false)
const modelOptions = computed(() => {
  const options = channelModels.value.map(item => {
    const usable = item.providers.includes('openai')
    return {
      model: item.model, disabled: !usable,
      meta: usable ? t('security.aiChannels', { n: item.channel_count }) : t('security.aiAnthropicOnly'),
    }
  })
  // A saved model that no enabled channel serves any more stays visible instead of silently vanishing.
  const current = ai.value.model
  if (current && !options.some(option => option.model === current)) {
    options.unshift({ model: current, disabled: false, meta: t('security.aiNoChannel') })
  }
  return options
})
const aiModelProblem = computed(() => {
  const current = ai.value.model
  if (!current || modelsLoading.value || !channelModels.value.length) return ''
  const found = channelModels.value.find(item => item.model === current)
  if (!found) return t('security.aiNoChannelHint', { model: current })
  return found.providers.includes('openai') ? '' : t('security.aiAnthropicOnlyHint', { model: current })
})
async function loadChannelModels() {
  if (!auth.isPlatformAdmin) return
  modelsLoading.value = true
  try { channelModels.value = (await modelsApi.list()).items || [] }
  catch { channelModels.value = [] }
  finally { modelsLoading.value = false }
}
const savedAi = ref({ enabled: false, model: '' })

async function load() {
  loading.value = true
  try {
    const data = await securityApi.get()
    enabled.value = !!data.enabled
    secretScan.value = !!data.secret_scan_enabled
    inferenceAudit.value = !!data.inference_audit_enabled
    keywords.value = data.keywords || []
    if (data.ai_audit) {
      const next = {
        enabled: !!data.ai_audit.enabled,
        model: data.ai_audit.model || '',
      }
      ai.value = next
      savedAi.value = { ...next }
      limits.value = {
        system_chars: data.ai_audit.system_chars,
        user_chars: data.ai_audit.user_chars,
        min_chars: data.ai_audit.min_chars,
        cache_seconds: data.ai_audit.cache_seconds,
      }
    }
  } catch {
    ElMessage.error(t('security.loadFailed'))
  } finally {
    loading.value = false
  }
}

async function saveEnabled(value: boolean) {
  saving.value = true
  try {
    const data = await securityApi.setEnabled(value)
    enabled.value = !!data.enabled
    ElMessage.success(enabled.value ? t('security.keywordOn') : t('security.keywordOff'))
  } catch {
    enabled.value = !value
    ElMessage.error(t('security.updateFailed'))
  } finally {
    saving.value = false
  }
}

async function saveSecretScan(value: boolean) {
  savingSecrets.value = true
  try {
    const data = await securityApi.setSecretScan(value)
    secretScan.value = !!data.enabled
    ElMessage.success(secretScan.value ? t('security.secretOn') : t('security.secretOff'))
  } catch {
    secretScan.value = !value
    ElMessage.error(t('security.secretFailed'))
  } finally {
    savingSecrets.value = false
  }
}

async function saveInferenceAudit(value: boolean) {
  savingAudit.value = true
  try {
    const data = await securityApi.setInferenceAudit(value)
    inferenceAudit.value = !!data.enabled
    ElMessage.success(inferenceAudit.value ? t('security.auditOn') : t('security.auditOff'))
  } catch {
    inferenceAudit.value = !value
    ElMessage.error(t('security.auditFailed'))
  } finally {
    savingAudit.value = false
  }
}

async function saveAi() {
  savingAi.value = true
  try {
    const data = await securityApi.setAiAudit({
      enabled: ai.value.enabled,
      model: ai.value.model.trim(),
    })
    const next = {
      enabled: !!data.enabled,
      model: data.model || '',
    }
    ai.value = next
    savedAi.value = { ...next }
    if (next.enabled && !next.model) {
      ElMessage.warning(t('security.aiIdle'))
    } else {
      ElMessage.success(t('security.aiSaved'))
    }
  } catch {
    ai.value = { ...savedAi.value }
    ElMessage.error(t('security.aiFailed'))
  } finally {
    savingAi.value = false
  }
}

async function addKeyword() {
  try {
    await securityApi.createKeyword(draft.value.trim(), 'request')
    draft.value = ''
    await load()
  } catch {
    ElMessage.error(t('security.addFailed'))
  }
}

async function toggleKeyword(row: any, value: boolean) {
  const previous = row.is_enabled
  row.is_enabled = value
  try {
    await securityApi.updateKeyword(row.id, { is_enabled: value })
  } catch {
    row.is_enabled = previous
    ElMessage.error(t('security.keywordUpdateFailed'))
  }
}

async function removeKeyword(row: any) {
  try {
    await securityApi.removeKeyword(row.id)
    keywords.value = keywords.value.filter(item => item.id !== row.id)
  } catch {
    ElMessage.error(t('security.keywordDeleteFailed'))
  }
}

onMounted(() => { load(); loadChannelModels() })
</script>

<style scoped>
.setting-card :deep(.el-card__body) {
  padding: 8px;
}

.setting-row,
.add-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 4px 4px 8px;
}

.add-row {
  justify-content: flex-start;
  padding-bottom: 8px;
}

.setting-title {
  font-size: 16px;
  font-weight: 650;
  color: var(--fa-text);
}

.setting-desc {
  margin: 6px 0 0;
  max-width: 720px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--fa-text-2);
}
.model-option-name { float: left; }
.model-option-meta { float: right; margin-left: 16px; font-size: 12px; color: var(--fa-text-3); }
.ai-model-hint, .ai-model-problem { margin: 8px 0 0; font-size: 12px; line-height: 1.5; }
.ai-model-hint { color: var(--fa-text-3); }
.ai-model-problem { color: var(--el-color-warning); }
</style>
