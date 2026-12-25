<template>
  <div class="login-container">
    <div class="login-toolbar">
      <ThemeSwitch />
      <LangSwitch />
    </div>
    <div class="login-card">
      <div class="login-brand">
        <BrandMark />
        <div>
          <h1>Five API</h1>
          <p>{{ t('login.subtitle') }}</p>
        </div>
      </div>
      <el-form :model="form" @submit.prevent="handleLogin" label-position="top">
        <el-form-item :label="t('login.username')">
          <el-input v-model="form.username" placeholder="admin" autofocus size="large" />
        </el-form-item>
        <el-form-item :label="t('login.password')">
          <el-input v-model="form.password" type="password" :placeholder="t('login.passwordPlaceholder')" show-password size="large" />
        </el-form-item>
        <el-button type="primary" native-type="submit" :loading="loading" size="large" class="login-submit">
          {{ t('login.submit') }}
        </el-button>
      </el-form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { ElMessage } from 'element-plus'
import { useI18n } from '@/i18n'
import LangSwitch from '@/components/LangSwitch.vue'
import ThemeSwitch from '@/components/ThemeSwitch.vue'
import BrandMark from '@/components/BrandMark.vue'

const { t } = useI18n()

const router = useRouter()
const auth = useAuthStore()
const loading = ref(false)
const form = ref({ username: '', password: '' })

async function handleLogin() {
  loading.value = true
  try {
    await auth.login(form.value.username, form.value.password)
    router.push('/')
  } catch {
    ElMessage.error(t('login.failed'))
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-container {
  position: relative;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background:
    radial-gradient(900px 420px at 50% -10%, rgba(59, 130, 246, 0.16), transparent 60%),
    var(--fa-page);
}

.login-toolbar {
  position: absolute;
  top: 20px;
  right: 20px;
  display: flex;
  align-items: center;
  gap: 8px;
}

.login-card {
  width: min(400px, 100%);
  padding: 28px 28px 26px;
  border: 1px solid var(--fa-border);
  border-radius: 18px;
  background: var(--fa-bg);
  box-shadow: 0 18px 50px rgba(15, 23, 42, 0.08);
}

.login-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 24px;
}

.login-brand h1 {
  margin: 0;
  color: var(--fa-text);
  font-size: 22px;
  font-weight: 650;
  letter-spacing: -0.03em;
}

.login-brand p {
  margin: 4px 0 0;
  color: var(--fa-text-2);
  font-size: 13px;
}

.login-card :deep(.el-form-item__label) {
  color: var(--fa-text);
  font-size: 13px;
  font-weight: 550;
}

.login-submit {
  width: 100%;
  height: 42px;
  margin-top: 8px;
}

@media (max-width: 480px) {
  .login-card {
    padding: 24px 20px 22px;
  }
}
</style>
