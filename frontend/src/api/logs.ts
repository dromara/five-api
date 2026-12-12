import client from './client'

export const logsApi = {
  list: async (params: any) => {
    const { data } = await client.get('/logs', { params })
    return data
  },
  csv: async (params: any, lang: 'zh' | 'en'): Promise<Blob> =>
    (await client.get('/logs.csv', { params: { ...params, lang }, responseType: 'blob' })).data,
  get: async (requestId: string) => {
    const { data } = await client.get(`/logs/${requestId}`)
    return data
  },
  audit: async (requestId: string) => {
    const { data } = await client.get(`/logs/${requestId}/audit`)
    return data
  },
}
