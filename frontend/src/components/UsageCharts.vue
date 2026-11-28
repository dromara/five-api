<template>
  <div class="usage">
    <div class="usage-stats">
      <div class="usage-stat"><span>{{ t('usage.spend') }}</span><strong>{{ money(totalSpend) }}</strong></div>
      <div class="usage-stat"><span>{{ t('usage.requests') }}</span><strong>{{ totalRequests.toLocaleString() }}</strong></div>
      <div class="usage-stat"><span>{{ t('usage.tokens') }}</span><strong>{{ totalTokens.toLocaleString() }}</strong></div>
      <div class="usage-stat"><span>{{ t('usage.avgDaily') }}</span><strong>{{ money(averageDaily) }}</strong></div>
      <div class="usage-stat"><span>{{ t('usage.topModel') }}</span><strong class="usage-model">{{ models[0]?.model || '-' }}</strong></div>
    </div>
    <div v-if="!daily.length" class="usage-empty">{{ t('usage.empty') }}</div>
    <div v-else class="usage-charts">
      <div class="usage-chart">
        <h4>{{ t('usage.daily') }}</h4>
        <VChart :option="dailyOption" autoresize class="chart" />
      </div>
      <div class="usage-chart">
        <h4>{{ t('usage.models') }}</h4>
        <VChart :option="modelOption" autoresize class="chart" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import VChart from 'vue-echarts'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, PieChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import dayjs from 'dayjs'
import type { UsageDay, UsageModel } from '@/api/keys'
import { useI18n } from '@/i18n'
import { useThemeStore } from '@/stores/theme'

use([CanvasRenderer, BarChart, PieChart, GridComponent, TooltipComponent, LegendComponent])

const props = defineProps<{ daily: UsageDay[]; models: UsageModel[]; start: string; end: string }>()
const { t } = useI18n()
const theme = useThemeStore()

function money(value: number) {
  return '$' + Number(value || 0).toLocaleString(undefined, { maximumFractionDigits: 4 })
}

const totalSpend = computed(() => props.daily.reduce((sum, day) => sum + Number(day.written), 0))
const totalRequests = computed(() => props.daily.reduce((sum, day) => sum + day.request_count, 0))
const totalTokens = computed(() => props.daily.reduce((sum, day) => sum + day.total_tokens, 0))
const averageDaily = computed(() => {
  const days = Math.max(1, dayjs(props.end).diff(dayjs(props.start), 'day') + 1)
  return totalSpend.value / days
})

// Fill days without usage with zero so gaps are visible instead of silently skipped.
const series = computed(() => {
  const byDay = new Map(props.daily.map((day) => [day.day, Number(day.written)]))
  const days: string[] = []
  for (let d = dayjs(props.start); !d.isAfter(dayjs(props.end)); d = d.add(1, 'day')) days.push(d.format('YYYY-MM-DD'))
  return { days, values: days.map((day) => byDay.get(day) ?? 0) }
})

const axisColor = computed(() => (theme.current === 'dark' ? '#a3a6ad' : '#646a73'))
const lineColor = computed(() => (theme.current === 'dark' ? '#363637' : '#e6e8ea'))

const dailyOption = computed(() => ({
  grid: { left: 8, right: 8, top: 16, bottom: 4, containLabel: true },
  tooltip: { trigger: 'axis', valueFormatter: (value: number) => money(value) },
  xAxis: { type: 'category', data: series.value.days.map((day) => day.slice(5)), axisLabel: { color: axisColor.value }, axisLine: { lineStyle: { color: lineColor.value } } },
  yAxis: { type: 'value', axisLabel: { color: axisColor.value, formatter: (value: number) => '$' + value }, splitLine: { lineStyle: { color: lineColor.value } } },
  series: [{ type: 'bar', data: series.value.values, itemStyle: { color: '#1677ff', borderRadius: [3, 3, 0, 0] }, maxBarWidth: 28 }],
}))

const modelOption = computed(() => ({
  tooltip: { trigger: 'item', valueFormatter: (value: number) => money(value) },
  legend: { type: 'scroll', orient: 'vertical', right: 0, top: 'middle', textStyle: { color: axisColor.value } },
  series: [{
    type: 'pie',
    radius: ['45%', '70%'],
    center: ['35%', '50%'],
    label: { show: false },
    itemStyle: { borderColor: theme.current === 'dark' ? '#1d1e1f' : '#fff', borderWidth: 2 },
    data: props.models.map((item) => ({ name: item.model, value: Number(item.written) })),
  }],
}))
</script>

<style scoped>
.usage {
  margin-bottom: 16px;
}

.usage-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}

.usage-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid var(--fa-border);
  border-radius: 6px;
  background: var(--fa-soft);
}

.usage-stat span {
  font-size: 12px;
  color: var(--fa-text-2);
}

.usage-stat strong {
  font-size: 18px;
  color: var(--fa-text);
}

.usage-model {
  overflow: hidden;
  font-size: 15px !important;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.usage-charts {
  display: grid;
  grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
  gap: 12px;
}

.usage-chart {
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--fa-border);
  border-radius: 6px;
}

.usage-chart h4 {
  margin: 0 0 8px;
  font-size: 13px;
  color: var(--fa-text);
}

.chart {
  height: 220px;
}

.usage-empty {
  padding: 24px;
  text-align: center;
  color: var(--fa-text-3);
  border: 1px dashed var(--fa-border);
  border-radius: 6px;
}

@media (max-width: 900px) {
  .usage-charts {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
