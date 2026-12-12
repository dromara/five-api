<template>
  <el-card shadow="never">
    <div class="head">
      <div><h4>{{ t('token.title') }}</h4><p class="hint">{{ t('token.hint') }}</p></div>
      <el-button type="primary" @click="openCreate">{{ t('token.create') }}</el-button>
    </div>
    <el-table :data="tokens" v-loading="loading" stripe>
      <el-table-column prop="name" :label="t('token.name')" min-width="140" />
      <el-table-column :label="t('token.prefix')" min-width="140"><template #default="{ row }"><code>{{ row.prefix }}••••</code></template></el-table-column>
      <el-table-column :label="t('token.status')" width="100">
        <template #default="{ row }"><el-tag :type="state(row) === 'active' ? 'success' : 'info'" size="small">{{ t(`token.${state(row)}` as any) }}</el-tag></template>
      </el-table-column>
      <el-table-column :label="t('token.expires')" min-width="160"><template #default="{ row }">{{ fmt(row.expires_at) }}</template></el-table-column>
      <el-table-column :label="t('token.lastUsed')" min-width="160"><template #default="{ row }">{{ row.last_used_at ? fmt(row.last_used_at) : t('token.never') }}</template></el-table-column>
      <el-table-column :label="t('token.created')" min-width="160"><template #default="{ row }">{{ fmt(row.created_at) }}</template></el-table-column>
      <el-table-column :label="t('common.actions')" width="100">
        <template #default="{ row }">
          <el-popconfirm v-if="state(row) === 'active'" :title="t('token.revokeConfirm')" @confirm="revoke(row.id)">
            <template #reference><el-button text type="danger">{{ t('token.revoke') }}</el-button></template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialog" :title="t('token.create')" width="480px" :close-on-click-modal="false">
      <el-form label-position="top" @submit.prevent>
        <el-form-item :label="t('token.name')"><el-input v-model="form.name" maxlength="64" /></el-form-item>
        <el-form-item :label="t('token.days')"><el-input-number v-model="form.days" :min="1" :max="365" /></el-form-item>
        <el-form-item :label="t('token.ips')"><el-input v-model="form.ips" type="textarea" :rows="3" /></el-form-item>
        <el-form-item :label="t('token.password')"><el-input v-model="form.password" type="password" show-password autocomplete="current-password" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialog = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="saving" :disabled="!form.name || !form.password" @click="create">{{ t('token.create') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showRaw" :title="t('token.title')" width="520px" :close-on-click-modal="false" :close-on-press-escape="false">
      <el-alert type="warning" :closable="false" :title="t('token.once')" style="margin-bottom: 16px" />
      <el-input :model-value="raw" readonly @focus="($event.target as HTMLInputElement).select()">
        <template #append><el-button @click="copy">{{ t('keys.copy') }}</el-button></template>
      </el-input>
      <template #footer><el-button type="primary" @click="closeRaw">{{ t('token.done') }}</el-button></template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import dayjs from 'dayjs'
import { ElMessage } from 'element-plus'
import { tokensApi, type ManagementToken } from '@/api/tokens'
import { useI18n } from '@/i18n'
import { copyWithCommand } from '@/utils/copyText'

const { t } = useI18n()
const tokens = ref<ManagementToken[]>([])
const loading = ref(false), saving = ref(false), dialog = ref(false), showRaw = ref(false)
const raw = ref('')
const form = reactive({ name: '', days: 90, ips: '', password: '' })
const fmt = (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm')

function state(token: ManagementToken): 'revoked' | 'expired' | 'active' {
  if (token.revoked_at) return 'revoked'
  return dayjs(token.expires_at).isBefore(dayjs()) ? 'expired' : 'active'
}

async function load() {
  loading.value = true
  try { tokens.value = await tokensApi.list() } catch { ElMessage.error(t('token.loadFailed')) } finally { loading.value = false }
}

function openCreate() {
  Object.assign(form, { name: '', days: 90, ips: '', password: '' })
  dialog.value = true
}

async function create() {
  saving.value = true
  try {
    const created = await tokensApi.create({
      name: form.name.trim(), expires_in_days: form.days, password: form.password,
      allowed_ips: form.ips.split('\n').map(line => line.trim()).filter(Boolean),
    })
    raw.value = created.token
    dialog.value = false
    showRaw.value = true
    form.password = ''
    await load()
  } catch (error: any) {
    const detail = error?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : t('token.createFailed'))
  } finally {
    saving.value = false
  }
}

async function revoke(id: number) {
  try { await tokensApi.revoke(id); await load() } catch { ElMessage.error(t('token.revokeFailed')) }
}

async function copy() {
  if (copyWithCommand(raw.value)) return void ElMessage.success(t('common.copied'))
  try {
    await navigator.clipboard.writeText(raw.value)
    ElMessage.success(t('common.copied'))
  } catch {
    ElMessage.error(t('keys.copyManual'))
  }
}

function closeRaw() {
  showRaw.value = false
  raw.value = ''
}

onMounted(load)
</script>

<style scoped>
.head { display: flex; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.hint { color: var(--el-text-color-secondary); font-size: 13px; margin: 4px 0 0; max-width: 720px; }
h4 { margin: 0; }
</style>
