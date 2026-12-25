import client from './client'

export interface ModelPrice {
  id: number
  model: string
  prompt_price: number
  completion_price: number
  cached_price: number
  cache_write_price: number
  request_price: number
  tiers: { mode?: string; bands: { above_tokens: number; input?: number | null; output?: number | null; cache_read?: number | null; cache_write?: number | null }[] } | null
  time_windows: { start: number; end: number; multiplier: number }[] | null
  currency: string
  is_active: boolean
}

export interface UnpricedReport {
  items: { model: string; channels: string[]; missing: string[]; unpriced_requests_7d: number; unpriced_cost_7d: number }[]
  totals: { models_total: number; models_complete: number; complete_ratio: number; spend_total_7d: number; spend_complete_ratio: number }
}

export interface PricingForm {
  model: string
  prompt_price: number
  completion_price: number
  cached_price: number
  cache_write_price: number | null
  request_price: number
  tiers: { above_tokens: number; input?: number | null; output?: number | null; cache_read?: number | null; cache_write?: number | null }[]
  time_windows: { start: number; end: number; multiplier: number }[]
}

export const modelPricesApi = {
  list: async (page = 1, size = 50, q?: string, is_active?: boolean | null) => {
    const params: Record<string, any> = { page, size }
    if (q && q.trim()) params.q = q.trim()
    if (is_active !== undefined && is_active !== null) params.is_active = is_active
    const { data } = await client.get('/model-prices', { params })
    return data as { total: number; items: ModelPrice[] }
  },
  create: async (body: Record<string, any>) => {
    const { data } = await client.post('/model-prices', body)
    return data
  },
  update: async (id: number, body: Record<string, any>) => {
    const { data } = await client.put(`/model-prices/${id}`, body)
    return data
  },
  remove: async (id: number) => {
    const { data } = await client.delete(`/model-prices/${id}`)
    return data
  },
  unpriced: async (): Promise<UnpricedReport> => {
    const { data } = await client.get('/model-prices/unpriced')
    return data
  },
  exportAll: async () => (await client.get('/model-prices/export')).data,
  bulk: async (items: Record<string, any>[]) => (await client.post('/model-prices/bulk', { items })).data as { created: number; updated: number; skipped: number },
}
