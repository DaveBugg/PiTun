import { http } from '@/api/client'

export type Role = 'admin' | 'user'
export type Transport = 'wireguard' | 'wss' | 'offline'
export interface Member {
  device_id: string
  role: Role
  panel_url?: string
  transport?: Transport
}
export interface Membership {
  controller: string
  enrolled: boolean
  managed?: boolean
  device_id?: string
  panel_url?: string
  dns_zone?: string
  wg_port?: number
}
export interface Overview {
  device_id?: string
  role: Role | null
  members: Member[]
  has_browsers?: boolean
  pending?: { device_id: string; expires_at: number }[]
  legacy?: boolean
}

export function overviewQuery(group: string, active: boolean) {
  return {
    queryKey: ['fleet', 'overview', group],
    queryFn: async () => (await http.get<Overview>('/fleet/members/overview', { params: { group } })).data,
    retry: false,
    staleTime: 0,
    refetchOnMount: 'always' as const,
    refetchInterval: active ? 12000 : 60000,
  }
}

export function groupName(origin: string) {
  return localStorage.getItem('fleet-alias:' + origin) || new URL(origin).host
}

export function nameGroup(origin: string, alias: string) {
  const key = 'fleet-alias:' + origin
  if (alias.trim()) localStorage.setItem(key, alias.trim().slice(0, 60))
  else localStorage.removeItem(key)
}
