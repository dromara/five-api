<template>
  <tr class="tier-row">
    <td><el-input-number v-model="band.above_tokens" :min="1" :step="1000" :precision="0" controls-position="right" style="width: 130px" /></td>
    <td v-for="key in keys" :key="key">
      <el-input-number v-model="band[key]" :min="0" :precision="6" :step="0.1" :controls="false" :placeholder="t('prices.tierInherit')" style="width: 100%" />
    </td>
    <td>
      <el-button text type="danger" size="small" @click="$emit('remove')">{{ t('common.delete') }}</el-button>
    </td>
  </tr>
</template>

<style scoped>
.tier-row td { padding: 2px 4px; vertical-align: middle; }
</style>

<script setup lang="ts">
import { useI18n } from '@/i18n'

const { t } = useI18n()
defineProps<{ band: Record<string, any>; keys: string[] }>()
defineEmits<{ (e: 'remove'): void }>()
</script>
