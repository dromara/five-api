<template>
  <div class="budget-inputs">
    <div v-for="(row, index) in rows" :key="index" class="budget-row">
      <el-select v-model="row.model" filterable allow-create default-first-option :placeholder="t('common.model')" @change="emitRows">
        <el-option v-for="model in models" :key="model" :label="model" :value="model" />
      </el-select>
      <el-input-number v-model="row.amount" :min="0" :precision="2" :step="1" controls-position="right" @change="emitRows" />
      <span v-if="row.model && spendOf(row.model) != null" class="spent">{{ t('budgets.spent', { amount: money(spendOf(row.model)!) }) }}</span>
      <el-button text type="danger" @click="remove(index)">{{ t('common.delete') }}</el-button>
    </div>
    <el-button plain size="small" @click="add">{{ t('budgets.add') }}</el-button>
    <p class="hint">{{ t('budgets.hint') }}</p>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from '@/i18n'

const props = defineProps<{ modelValue: Record<string, number>; models: string[]; spend?: Record<string, number> }>()
const emit = defineEmits<{ 'update:modelValue': [value: Record<string, number>] }>()
const { t } = useI18n()
const rows = ref(fromValue(props.modelValue))
const spendOf = (model: string) => props.spend?.[model]

watch(() => props.modelValue, (value) => {
  const next = fromValue(value)
  if (JSON.stringify(toValue(next)) !== JSON.stringify(toValue(rows.value))) rows.value = next
})

function fromValue(value: Record<string, number>) {
  return Object.entries(value || {}).map(([model, amount]) => ({ model, amount: Number(amount) }))
}

function toValue(list: { model: string; amount: number }[]) {
  const next: Record<string, number> = {}
  for (const row of list) {
    const model = row.model.trim()
    if (model && Number.isFinite(row.amount)) next[model] = row.amount
  }
  return next
}

function emitRows() {
  emit('update:modelValue', toValue(rows.value))
}

function add() {
  rows.value.push({ model: '', amount: 0 })
}

function remove(index: number) {
  rows.value.splice(index, 1)
  emitRows()
}

function money(value: number) {
  return '$' + Number(value || 0).toFixed(4)
}
</script>

<style scoped>
.budget-inputs { display: flex; flex-direction: column; gap: 8px; width: 100%; }
.budget-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.budget-row :deep(.el-select) { width: 180px; }
.spent, .hint { font-size: 12px; color: var(--fa-text-3); }
.hint { margin: 0; }
</style>
