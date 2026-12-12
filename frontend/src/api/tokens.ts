import client from './client'

export interface ManagementToken {
  id: number
  name: string
  prefix: string
  allowed_ips: string[]
  expires_at: string
  last_used_at: string | null
  revoked_at: string | null
  created_at: string
}

export const tokensApi = {
  list: async (): Promise<ManagementToken[]> => (await client.get('/tokens')).data.items,
  create: async (body: { name: string, expires_in_days: number, allowed_ips: string[], password: string }):
    Promise<ManagementToken & { token: string }> => (await client.post('/tokens', body)).data,
  revoke: async (id: number) => (await client.delete(`/tokens/${id}`)).data,
}
