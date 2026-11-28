import client from './client'

export const modelsApi = {
  checkSettings: async () => (await client.get('/models/check-settings')).data,
  saveCheckSettings: async (body: any) => (await client.put('/models/check-settings', body)).data,
  probe: async (channel_id: number, model: string, kind: 'health' | 'capability' | 'svg') =>
    // The pelican drawing is a long reply, so it gets longer than the one-line checks.
    (await client.post('/models/probe', { channel_id, model, kind }, { timeout: kind === 'svg' ? 270000 : 70000 })).data,
  probes: async (channel_id: number, model: string, page = 1, kind: '' | 'health' | 'capability' | 'svg' = '', size = 10, group: '' | 'health' | 'degradation' = '') =>
    (await client.get('/models/probes', { params: { channel_id, model, page, size, ...(kind ? { kind } : {}), ...(group ? { group } : {}) } })).data,
  artifact: async (id: number): Promise<{ id: number; svg: string }> => (await client.get(`/models/probes/${id}/artifact`)).data,
  list: async () => {
    const { data } = await client.get('/models')
    return data
  },
}
