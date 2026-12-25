<template>
  <div class="lang-switch" role="group" :aria-label="t('lang.label')">
    <button type="button" :class="{ active: locale.current === 'zh' }" @click="locale.setLocale('zh')">中文</button>
    <button type="button" :class="{ active: locale.current === 'en' }" @click="locale.setLocale('en')">EN</button>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/i18n'

const { t, locale } = useI18n()
</script>

<style scoped>
.lang-switch {
  display: inline-flex;
  border: 1px solid var(--fa-border);
  border-radius: 999px;
  overflow: hidden;
  background: var(--fa-bg);
}

.lang-switch button {
  border: 0;
  background: transparent;
  color: var(--fa-text-2);
  font-size: 12px;
  line-height: 1;
  padding: 6px 8px;
  cursor: pointer;
}

.lang-switch button.active {
  background: var(--fa-primary-soft);
  color: var(--fa-primary);
  font-weight: 600;
}
</style>
