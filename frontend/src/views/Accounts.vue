<template>
  <el-tabs v-model="tab" class="account-tabs" @tab-change="onTab">
    <el-tab-pane :label="t('accounts.tenantsTab')" name="tenants" lazy><Tenants /></el-tab-pane>
    <el-tab-pane :label="t('accounts.adminsTab')" name="admins" lazy><Admins /></el-tab-pane>
  </el-tabs>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Tenants from '@/views/Tenants.vue'
import Admins from '@/views/Admins.vue'
import { useI18n } from '@/i18n'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const tabFrom = (value: unknown) => (value === 'admins' ? 'admins' : 'tenants')
const tab = ref(tabFrom(route.query.tab))

// Keep the tab in the URL so a refresh or a shared link opens the same list.
function onTab(name: string | number) {
  router.replace({ query: { ...route.query, tab: String(name) } })
}
watch(() => route.query.tab, (value) => { tab.value = tabFrom(value) })
</script>

<style scoped>
/* The tab label already names the list, so the embedded page headers keep only their subtitle and action. */
.account-tabs :deep(.page-header h3) {
  display: none;
}
</style>
