<template>
  <el-button class="theme-switch" text circle :aria-label="t('theme.toggle')" :title="t('theme.toggle')" @click="theme.toggle()">
    <el-icon><component :is="theme.current === 'dark' ? Sunny : Moon" /></el-icon>
  </el-button>
</template>

<script setup lang="ts">
import { Moon, Sunny } from '@element-plus/icons-vue'
import { useI18n } from '@/i18n'
import { useThemeStore } from '@/stores/theme'

const { t } = useI18n()
const theme = useThemeStore()
</script>
