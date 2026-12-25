<template>
  <div class="admin-shell">
    <header class="topbar">
      <el-button class="mobile-menu-button" text circle @click="mobileMenuOpen = true">
        <el-icon><Expand /></el-icon>
      </el-button>
      <div class="brand">
        <BrandMark />
        <span class="brand-name">Five API</span>
      </div>
      <div class="topbar-spacer" />
      <ThemeSwitch />
      <LangSwitch />
      <el-dropdown trigger="click">
        <div class="user-info">
          <div class="user-avatar">{{ (auth.username || 'A')[0].toUpperCase() }}</div>
          <div class="user-copy">
            <span class="user-name">{{ auth.username }}</span>
            <span v-if="auth.roleName" class="user-role">{{ roleLabel(auth.roleName) }}</span>
          </div>
        </div>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item @click="router.push('/password')">{{ t('password.title') }}</el-dropdown-item>
            <el-dropdown-item @click="handleLogout">{{ t('common.logout') }}</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </header>
    <div class="body">
      <div v-if="mobileMenuOpen" class="sidebar-overlay" @click="mobileMenuOpen = false" />
      <aside class="sidebar" :class="{ 'mobile-open': mobileMenuOpen }">
        <el-menu
          :default-active="route.path"
          router
          @select="mobileMenuOpen = false"
        >
          <template v-for="group in visibleNavigation" :key="group.id">
            <el-menu-item-group v-if="group.titleKey" :title="t(!auth.isPlatformAdmin && group.tenantTitleKey ? group.tenantTitleKey : group.titleKey)">
              <el-menu-item
                v-for="item in group.items"
                :key="item.path"
                :index="item.path"
              >
                <el-icon><component :is="navigationIcons[item.icon]" /></el-icon>
                <span>{{ t(item.titleKey) }}</span>
              </el-menu-item>
            </el-menu-item-group>
            <el-menu-item
              v-for="item in group.titleKey ? [] : group.items"
              :key="item.path"
              :index="item.path"
            >
              <el-icon><component :is="navigationIcons[item.icon]" /></el-icon>
              <span>{{ t(item.titleKey) }}</span>
            </el-menu-item>
          </template>
        </el-menu>
      </aside>
      <main class="main-content">
        <router-view />
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { navigationGroups } from '@/config/navigation'
import type { NavigationIcon } from '@/config/navigation'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'
import LangSwitch from '@/components/LangSwitch.vue'
import ThemeSwitch from '@/components/ThemeSwitch.vue'
import BrandMark from '@/components/BrandMark.vue'
import { DataAnalysis, DataBoard, Connection, Key, Document, PriceTag, Menu, FolderOpened, Expand, Warning, Memo, Setting, UserFilled, TrendCharts, Guide } from '@element-plus/icons-vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const { t, roleLabel } = useI18n()
const mobileMenuOpen = ref(false)
const navigationIcons: Record<NavigationIcon, unknown> = {
  dashboard: DataBoard,
  insights: TrendCharts,
  onboarding: Guide,
  channels: Connection,
  models: Menu,
  quality: DataAnalysis,
  keys: Key,
  teams: UserFilled,
  groups: FolderOpened,
  pricing: PriceTag,
  logs: Document,
  audit: Memo,
  security: Warning,
  admins: UserFilled,
  settings: Setting,
}
const visibleNavigation = computed(() => navigationGroups
  .map(group => ({
    ...group,
    items: group.items.filter(item => auth.isPlatformAdmin || item.tenantAccess),
  }))
  .filter(group => group.items.length > 0))
const mobileMedia = window.matchMedia('(max-width: 720px)')
const syncViewport = () => {
  if (!mobileMedia.matches) mobileMenuOpen.value = false
}

onMounted(() => {
  mobileMedia.addEventListener('change', syncViewport)
})

onUnmounted(() => mobileMedia.removeEventListener('change', syncViewport))

function handleLogout() {
  auth.logout()
  router.push('/login')
}
</script>

<style scoped>
.admin-shell {
  display: flex;
  height: 100vh;
  flex-direction: column;
  overflow: hidden;
  background: var(--fa-page);
}

.topbar {
  display: flex;
  height: 56px;
  flex: 0 0 56px;
  align-items: center;
  gap: 10px;
  padding: 0 18px;
  background: var(--fa-bg);
  border-bottom: 1px solid var(--fa-border);
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
}

.brand-name {
  font-size: 15px;
  font-weight: 650;
  letter-spacing: -0.02em;
  color: var(--fa-text);
}

.topbar-spacer {
  flex: 1;
}

.body {
  display: flex;
  min-height: 0;
  flex: 1;
}

.sidebar {
  position: relative;
  z-index: 20;
  display: flex;
  width: 220px;
  flex: 0 0 220px;
  flex-direction: column;
  overflow: hidden;
  background: var(--fa-bg);
  border-right: 1px solid var(--fa-border);
  transition: transform 0.2s ease;
}

.mobile-menu-button {
  display: none;
}

.sidebar-overlay {
  display: none;
}

.user-info {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 6px 0 4px;
  border-radius: 999px;
  cursor: pointer;
}

.user-info:hover {
  background: var(--fa-soft);
}

.user-avatar {
  width: 28px;
  height: 28px;
  background: var(--fa-primary);
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  font-weight: 650;
  font-size: 12px;
}

.user-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
}

.user-name {
  max-width: 120px;
  overflow: hidden;
  color: var(--fa-text);
  font-size: 13px;
  font-weight: 550;
  text-overflow: ellipsis;
}

.user-role {
  max-width: 120px;
  overflow: hidden;
  color: var(--fa-text-3);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.main-content {
  min-width: 0;
  min-height: 0;
  flex: 1;
  padding: 24px;
  overflow-y: auto;
  background: var(--fa-page);
  scrollbar-color: #d4d4d4 transparent;
  scrollbar-width: thin;
}

:deep(.el-menu) {
  min-height: 0;
  flex: 1;
  overflow-x: hidden;
  overflow-y: auto;
  background: var(--fa-bg);
  border-right: none;
  padding: 12px 10px 20px;
}

:deep(.el-menu-item) {
  height: 38px;
  line-height: 38px;
  margin: 2px 0;
  border-radius: 10px;
  font-size: 14px;
  color: var(--fa-text-2);
}

:deep(.el-menu-item-group__title) {
  padding: 16px 10px 6px !important;
  color: var(--fa-text-3);
  font-size: 12px;
  font-weight: 550;
}

:deep(.el-menu-item.is-active) {
  background: var(--fa-primary-soft) !important;
  color: var(--fa-primary) !important;
  font-weight: 600;
}

:deep(.el-menu-item .el-icon) {
  font-size: 16px;
  color: var(--fa-text-3);
}

:deep(.el-menu-item.is-active .el-icon) {
  color: var(--fa-primary);
}

:deep(.el-menu-item:hover) {
  background: var(--fa-soft);
  color: var(--fa-text);
}

@media (max-width: 900px) {
  .sidebar {
    width: 196px;
    flex-basis: 196px;
  }

  .user-copy {
    display: none;
  }
}

@media (max-width: 720px) {
  .sidebar {
    position: fixed;
    z-index: 1001;
    top: 56px;
    bottom: 0;
    left: 0;
    width: 220px;
    height: auto;
    transform: translateX(-100%);
    box-shadow: 16px 0 40px rgba(15, 23, 42, 0.18);
  }

  .sidebar.mobile-open {
    transform: translateX(0);
  }

  .sidebar-overlay {
    display: block;
    position: fixed;
    z-index: 1000;
    inset: 56px 0 0;
    background: rgba(15, 23, 42, 0.36);
  }

  .mobile-menu-button {
    display: inline-flex;
  }

  .main-content {
    padding: 16px;
  }
}
</style>
