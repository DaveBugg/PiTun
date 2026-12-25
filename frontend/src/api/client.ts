import { noteRequestOutcome } from '@/lib/panelReachability'
import axios from 'axios'
import type {
  LoginRequest, TokenResponse, ChangePasswordRequest, UserInfo,
  Node, NodeCreate, NodeUpdate, NodeImportRequest, NodeImportResponse,
  NodePage, NodePageParams,
  RoutingRule, RoutingRuleCreate, RoutingRuleUpdate, ArpDevice,
  BulkRuleCreate, BulkRuleResult,
  Subscription, SubscriptionCreate, SubscriptionUpdate,
  DecodedLink, LinkKey, LinkKeyCreate, LinkKeyList,
  UserAgentTemplate, UserAgentTemplateCreate, UserAgentTemplateUpdate,
  UserAgentTemplateImportResult,
  SystemStatus, SystemSettings, SystemSettingsPatch, SystemVersions, ProxyMode,
  GeoDataStatus, GeoUpdateProgress,
  DecoyTemplate,
  DnsRule, DnsRuleCreate, DnsRuleUpdate, DnsSettings, DnsTestResult, DnsTestNodeRequest,
  DnsQueryLog, DnsQueryStats,
  HealthResult, SpeedTestResult,
  BalancerGroup, BalancerGroupCreate, BalancerGroupUpdate,
  NodeCircle, NodeCircleCreate, NodeCircleUpdate,
  AutoCheck, AutoCheckUpdate,
  Device, DeviceUpdate, DeviceBulkUpdate, DeviceScanResult,
  RoutingSet, RoutingSetCreate, RoutingSetUpdate, RoutingSetCapacity,
  RoutingPortRule, RoutingImportDestination, RoutingImportPreviewResult,
  RoutingImportResolution, RoutingImportCommitResult,
  DeviceBulkSetAssign,
  SystemMetric, ConnectionLive, ConnectionPeriod, ConnectionSeries,
  NaiveSidecarStatus, NaiveSidecarLogs,
  V2RayImportRequest, V2RayImportResult,
  Server, ServerCreate, ServerUpdate, ServerTestResult, ServerTestAllResult, ServerChainPresence,
  ServerDeployment, ServerDeploymentUpsert, ServerDeploymentProtocol,
  DeployJobAccepted, JobListResponse, JobRead, JobStatus,
  DeploymentClient, DeploymentClientList, DeploymentClientConf,
  DeploymentClientCreate, DeploymentClientSyncResult,
  ExportClientToNodeRequest, OutboundSocksConfig, WireGuardOutboundSocksState, HttpsCertReissueResult,
  ProxyEndpoint, ProxyEndpointCreate, ProxyEndpointUpdate,
  XuiPortCheck,
  XuiXrayInfo,
  XuiPanelUpdateInfo,
  XuiPanelUpdateResult,
  DomainStatsPage,
  DestinationPage,
  DestinationQuery,
  DomainFilter,
  TrafficSnapshot,
  ProcessesResponse,
  ResourceLimitsResponse,
  ResourceLimitsSaved,
  DomainStatsQuery,
  DomainStatsConfig,
  DomainStatsSummary,
  DomainRuleBody,
  DomainRuleResult,
  XuiXrayUpdateResult,
} from '@/types'

const BASE = import.meta.env.VITE_API_BASE_URL || '/api'

export const http = axios.create({
  baseURL: BASE,
  headers: { 'Content-Type': 'application/json' },
})

// Auth token interceptor
http.interceptors.request.use((config) => {
  const token = localStorage.getItem('pitun_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 401 interceptor — redirect to login. Also tracks whether the box is
// answering AT ALL: after a switch to router mode this address stops serving
// the panel, and without this the page just fills the console with empty
// responses. See lib/panelReachability.ts.
http.interceptors.response.use(
  (response) => {
    noteRequestOutcome(true)
    return response
  },
  (error) => {
    // nginx can answer while the API is down. Check for the host recovery
    // marker in that case, too. Application errors still count as replies.
    noteRequestOutcome(Boolean(error.response) && ![502, 503, 504].includes(error.response.status))
    if (error.response?.status === 401 && !error.config?.url?.includes('/auth/') && !error.config?.url?.includes('/system/update/status') && window.location.pathname !== '/login') {
      localStorage.removeItem('pitun_token')
      window.location.href = '/login'
    }
    return Promise.reject(error)
  },
)

// ── Auth ─────────────────────────────────────────────────────────────────────
export const authApi = {
  login: (data: LoginRequest) =>
    http.post<TokenResponse>('/auth/login', data).then(r => r.data),
  changePassword: (data: ChangePasswordRequest) =>
    http.post('/auth/change-password', data),
  me: () =>
    http.get<UserInfo>('/auth/me').then(r => r.data),
}

// ── Nodes ─────────────────────────────────────────────────────────────────────

export interface SpeedEvent {
  phase: 'start' | 'connecting' | 'progress' | 'target_failed' | 'exit' | 'done' | 'error'
  host?: string
  mbps?: number
  mbps_max?: number
  elapsed?: number
  bytes?: number
  error?: string
  node_id?: number
  /** `exit` (and again on `done`): the address the internet saw on the far
   *  side of the tunnel, and its country. */
  exit_ip?: string | null
  exit_country?: string | null
}

/**
 * Live speed test — streams NDJSON progress from the backend so the UI can
 * show "via Cachefly · 45.2 Mbps" ticking up. Uses `fetch` (not axios) for the
 * streaming body reader; auth rides the normal Bearer header, so no token in
 * the query string. `onEvent` fires per line; resolves when the stream ends.
 */
export async function speedtestStream(
  id: number,
  onEvent: (e: SpeedEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const token = localStorage.getItem('pitun_token')
  const resp = await fetch(`${BASE}/nodes/${id}/speedtest/stream`, {
    method: 'POST',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    signal,
  })
  if (!resp.ok || !resp.body) throw new Error(`speedtest stream ${resp.status}`)
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let nl: number
    while ((nl = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, nl).trim()
      buf = buf.slice(nl + 1)
      if (line) {
        try { onEvent(JSON.parse(line) as SpeedEvent) } catch { /* skip partial */ }
      }
    }
  }
}

export const nodesApi = {
  list: (params?: { enabled?: boolean; group?: string }) =>
    http.get<Node[]>('/nodes', { params }).then(r => r.data),

  /**
   * Paginated + filtered Node listing (since v1.3.3). Used by the
   * Nodes page when subscriptions can pull 1000+ rows. The legacy
   * `list()` above is kept for callers that need the full set
   * (reorder, JSON export, NodeCircle scheduler).
   */
  listPage: (params: NodePageParams = {}) =>
    http.get<NodePage>('/nodes/page', { params }).then(r => r.data),

  get: (id: number) =>
    http.get<Node>(`/nodes/${id}`).then(r => r.data),

  create: (data: NodeCreate) =>
    http.post<Node>('/nodes', data).then(r => r.data),

  update: (id: number, data: NodeUpdate) =>
    http.patch<Node>(`/nodes/${id}`, data).then(r => r.data),

  delete: (id: number) =>
    http.delete(`/nodes/${id}`),

  import: (data: NodeImportRequest, subscriptionId?: number) =>
    http.post<NodeImportResponse>('/nodes/import', data, {
      params: subscriptionId ? { subscription_id: subscriptionId } : {},
    }).then(r => r.data),

  checkHealth: (id: number) =>
    http.post<HealthResult>(`/nodes/${id}/check`).then(r => r.data),

  checkAll: () =>
    http.post<HealthResult[]>('/nodes/check-all').then(r => r.data),

  speedtest: (id: number) =>
    http.post<SpeedTestResult>(`/nodes/${id}/speedtest`).then(r => r.data),

  speedtestAll: () =>
    http.post<SpeedTestResult[]>('/nodes/speedtest-all').then(r => r.data),

  /** Real internet check through the node (fetches Google's 204). */
  /** POST /api/nodes/cert-pin — SHA-256 of the certificate a TCP/TLS server
   *  presents (read unverified, to be pinned by the operator). */
  certPin: (address: string, port: number, sni?: string) =>
    http.post<{ pin: string; subject: string; issuer: string; not_after: string; self_signed: boolean }>(
      '/nodes/cert-pin', { address, port, sni: sni || null },
    ).then(r => r.data),

  reachability: (id: number) =>
    http.post<{ ok: boolean; latency_ms: number | null; detail: string }>(
      `/nodes/${id}/reachability`,
    ).then(r => r.data),

  /** Share URL for a single node (vless:// etc.). */
  uri: (id: number) =>
    http.get<{ uri: string }>(`/nodes/${id}/uri`).then(r => r.data.uri),

  /** Plain-text URI export. Sister to the JSON bundle but emits a
   *  shareable `.txt` file with one `vless://` / `trojan://` / `ss://`
   *  / `vmess://` / `hysteria2://` / `socks://` per line. WireGuard
   *  nodes are skipped (no canonical URI form). */
  exportURIs: async (): Promise<void> => {
    const r = await http.get('/nodes/export-uris', { responseType: 'text' })
    const text = typeof r.data === 'string' ? r.data : String(r.data ?? '')
    const blob = new Blob([text], { type: 'text/plain' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
    a.download = `pitun-nodes-${stamp}.txt`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  },

  // Full-fidelity JSON backup/restore. Distinct from `import` which
  // parses VPN URIs — these handle the "back up everything" use case.
  exportJSON: async (): Promise<void> => {
    const r = await http.get('/nodes/export-json', { responseType: 'json' })
    const blob = new Blob([JSON.stringify(r.data, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = (r.data?.exported_at?.replace(/[:.]/g, '-') ?? 'pitun-nodes') + '.json'
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  },

  importJSON: (bundle: unknown, replace = false) =>
    http.post<NodeImportResponse>(
      '/nodes/import-json',
      bundle,
      { params: { replace } },
    ).then(r => r.data),

  reorder: (ids: number[]) =>
    http.post('/nodes/reorder', ids),

  // ── NaiveProxy sidecar ────────────────────────────────────────────────────
  sidecarStatus: (id: number) =>
    http.get<NaiveSidecarStatus>(`/nodes/${id}/sidecar`).then(r => r.data),

  sidecarRestart: (id: number) =>
    http.post<NaiveSidecarStatus>(`/nodes/${id}/sidecar/restart`).then(r => r.data),

  sidecarLogs: (id: number, tail = 200) =>
    http.get<NaiveSidecarLogs>(`/nodes/${id}/sidecar/logs`, { params: { tail } }).then(r => r.data),
}

// ── Routing ───────────────────────────────────────────────────────────────────

export const routingApi = {
  listRules: () =>
    http.get<RoutingRule[]>('/routing/rules').then(r => r.data),

  createRule: (data: RoutingRuleCreate) =>
    http.post<RoutingRule>('/routing/rules', data).then(r => r.data),

  updateRule: (id: number, data: RoutingRuleUpdate) =>
    http.patch<RoutingRule>(`/routing/rules/${id}`, data).then(r => r.data),

  deleteRule: (id: number) =>
    http.delete(`/routing/rules/${id}`),

  deleteAllRules: () =>
    http.delete('/routing/rules'),

  deleteBatchRules: (ids: number[]) =>
    http.post('/routing/rules/delete-batch', ids),

  reorderRules: (ids: number[]) =>
    http.post('/routing/rules/reorder', ids),

  bulkCreate: (data: BulkRuleCreate) =>
    http.post<BulkRuleResult>('/routing/rules/bulk', data).then(r => r.data),

  importV2ray: (data: V2RayImportRequest) =>
    http.post<V2RayImportResult>('/routing/rules/import-v2ray', data).then(r => r.data),

  // Set-aware native import (preview then commit). `rules` is the flattened
  // RoutingPortRule[] from a parsed export file; destination + resolutions
  // are chosen in the import dialog.
  importPreview: (data: { rules: RoutingPortRule[]; destination: RoutingImportDestination }) =>
    http.post<RoutingImportPreviewResult>('/routing/import/preview', data).then(r => r.data),

  importCommit: (data: {
    rules: RoutingPortRule[]
    destination: RoutingImportDestination
    resolutions?: RoutingImportResolution[]
    default_conflict_choice?: 'keep' | 'replace'
  }) =>
    http.post<RoutingImportCommitResult>('/routing/import/commit', data).then(r => r.data),

  listDevices: () =>
    http.get<ArpDevice[]>('/routing/devices').then(r => r.data),

  // ── Auto-disabled rules inbox (v1.2.7) ──────────────────────────────────
  // When `_regenerate_and_write` self-heals after xray rejects the config
  // due to a missing geosite/geoip tag, rules referencing the tag are
  // disabled and surfaced via these endpoints.
  listAutoDisabled: () =>
    http.get<{ items: AutoDisabledRule[] }>('/routing/auto-disabled').then(r => r.data),

  reEnableAutoDisabled: (ruleId: number) =>
    http.post(`/routing/auto-disabled/${ruleId}/re-enable`),

  deleteAutoDisabled: (ruleId: number) =>
    http.delete(`/routing/auto-disabled/${ruleId}`),

  dismissAutoDisabledAll: () =>
    http.post('/routing/auto-disabled/dismiss'),
}

// One auto-disabled inbox entry — server returns these as JSON inside
// the `items` array. Shape is intentionally permissive (extra fields
// from future versions just get ignored).
export interface AutoDisabledRule {
  rule_id: number
  name?: string
  rule_type?: string
  match_value?: string
  missing_kind: 'geosite' | 'geoip'
  missing_tag: string
  disabled_at?: string
}

// ── Subscriptions ─────────────────────────────────────────────────────────────

export const subsApi = {
  list: () =>
    http.get<Subscription[]>('/subscriptions').then(r => r.data),

  create: (data: SubscriptionCreate) =>
    http.post<Subscription>('/subscriptions', data).then(r => r.data),

  update: (id: number, data: SubscriptionUpdate) =>
    http.patch<Subscription>(`/subscriptions/${id}`, data).then(r => r.data),

  delete: (id: number, deleteNodes = true) =>
    http.delete(`/subscriptions/${id}`, { params: { delete_nodes: deleteNodes } }),

  refresh: (id: number) =>
    http.post(`/subscriptions/${id}/refresh`).then(r => r.data),

  /** Resolve a happ:// / v2raytun:// / incy:// link to its https URL. */
  decodeLink: (link: string) =>
    http.post<DecodedLink>('/subscriptions/decode-link', { link }).then(r => r.data),

  linkKeys: () =>
    http.get<LinkKeyList>('/subscriptions/link-keys').then(r => r.data),

  addLinkKey: (data: LinkKeyCreate) =>
    http.post<LinkKey>('/subscriptions/link-keys', data).then(r => r.data),

  deleteLinkKey: (id: string) =>
    http.delete(`/subscriptions/link-keys/${id}`),
}

// ── User-Agent templates ──────────────────────────────────────────────────────

export const uaTemplatesApi = {
  list: () =>
    http.get<UserAgentTemplate[]>('/user-agents').then(r => r.data),

  create: (data: UserAgentTemplateCreate) =>
    http.post<UserAgentTemplate>('/user-agents', data).then(r => r.data),

  update: (id: number, data: UserAgentTemplateUpdate) =>
    http.patch<UserAgentTemplate>(`/user-agents/${id}`, data).then(r => r.data),

  /** Without `force`, the backend answers 409 and names the subscriptions. */
  delete: (id: number, force = false) =>
    http.delete(`/user-agents/${id}`, { params: { force } }),

  /** Triggers a browser download. */
  exportJSON: async (): Promise<void> => {
    const r = await http.get('/user-agents/export-json', { responseType: 'json' })
    const blob = new Blob([JSON.stringify(r.data, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'pitun-ua-templates.json'
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  },

  /**
   * Additive by default. `overwrite` updates a matching key in place
   * (keeping its row id); `replace` wipes the table first.
   */
  importJSON: (bundle: unknown, opts: { replace?: boolean; overwrite?: boolean } = {}) =>
    http.post<UserAgentTemplateImportResult>(
      '/user-agents/import-json',
      bundle,
      { params: { replace: !!opts.replace, overwrite: !!opts.overwrite } },
    ).then(r => r.data),
}

// ── System ────────────────────────────────────────────────────────────────────

export interface GatewayLanSettings {
  interface: string
  gateway_ip: string
  lan_cidr: string
  lan_interface: string
  router_ip?: string
}

export type RecoveryAction = 'check' | 'retry' | 'restore_geo' | 'restore' | 'disable'

export interface RecoveryStatus {
  reason: 'ok' | 'boot' | 'down' | 'stopped' | 'rules' | 'geo' | 'config' | 'network' | 'fallback'
  running: boolean
  booting: boolean
  backup: boolean
  fallback: boolean
  invalid: { id: number; type: string }[]
  kill_switch: boolean
  guarded: boolean | null
}

type HomeRecovery = { options: { ip: string, cidr: string }[], selected: string | null, configured: boolean }
export const recoveryApi = {
  home: () => http.get<HomeRecovery>('/recovery/home', { baseURL: '/api' }).then(r => r.data),
  setHome: (address: string | null, password: string) => http.post<HomeRecovery>(
    '/recovery/home', { address, password }, { baseURL: '/api', timeout: 15000 }).then(r => r.data),
  host: () => http.get<{ addresses: string[], change_password: boolean, group: boolean }>(
    '/recovery/host', { timeout: 12000 }).then(r => r.data),
  downloadKey: async (password: string) => {
    const response = await http.post<Blob>('/recovery/key', { password }, {
      baseURL: '/api', responseType: 'blob', timeout: 15000,
    })
    if (!response.data.size || !response.data.type.startsWith('text/plain')) throw new Error('Invalid recovery file')
    const url = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = url
    link.download = 'PiTun-Recovery-' + window.location.hostname + '.txt'
    document.body.append(link)
    try { link.click() } finally {
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    }
  },
  status: () => http.get<RecoveryStatus>('/recovery', { timeout: 6000 }).then(r => r.data),
  run: (action: RecoveryAction, rules: number[] = []) =>
    http.post('/recovery', { action, rules }, { timeout: 95000 }).then(r => r.data),
}

export const systemApi = {
  status: () =>
    http.get<SystemStatus>('/system/status').then(r => r.data),

  versions: () =>
    http.get<SystemVersions>('/system/versions').then(r => r.data),

  start: () => http.post('/system/start'),
  stop: () => http.post('/system/stop'),
  restart: () => http.post('/system/restart'),
  reloadConfig: () => http.post('/system/reload-config'),

  reissueHttpsCert: () =>
    http.post<HttpsCertReissueResult>('/system/https-cert/reissue').then(r => r.data),

  setMode: (mode: ProxyMode) =>
    http.post('/system/mode', { mode }),

  setActiveNode: (node_id: number) =>
    http.post('/system/active-node', { node_id }),

  getSettings: () =>
    http.get<SystemSettings>('/system/settings').then(r => r.data),

  updateSettings: (data: SystemSettingsPatch) =>
    http.patch('/system/settings', data),
  networkSetupDismissed: () =>
    http.get<boolean>('/system/settings/network-setup').then(r => r.data),
  dismissNetworkSetup: () =>
    http.put('/system/settings/network-setup').then(() => undefined),
  updateGatewayLan: (data: GatewayLanSettings) =>
    http.put('/system/settings/gateway-lan', data),

  getStats: () =>
    http.get<Record<string, { uplink: number; downlink: number }>>('/system/stats').then(r => r.data),

  getConnectionLive: () =>
    http.get<ConnectionLive>('/system/connections/live').then(r => r.data),
  getConnectionHistory: (period: ConnectionPeriod, nodeId?: number) =>
    http.get<ConnectionSeries>('/system/connections/history', { params: { period, node_id: nodeId } }).then(r => r.data),
  getMetrics: (period: string = '1h') =>
    http.get<SystemMetric[]>('/system/metrics', { params: { period } }).then(r => r.data),
}

// ── GeoData ───────────────────────────────────────────────────────────────────

// ── Decoy templates (since v1.3.0-beta.6) ───────────────────────────────────

export const templatesApi = {
  /** Curated gallery of decoy-site options + user-uploaded custom
   * .zip archives. The picker renders both kinds in one list. */
  list: () =>
    http.get<DecoyTemplate[]>('/templates').then(r => r.data),

  /** Upload a custom .zip cover. Backend validates: ≤10 MB, no
   * zip-slip, static-asset extension whitelist, must contain
   * index.html. Returns the new template entry on success. */
  upload: (label: string, description: string, archive: File) => {
    const fd = new FormData()
    fd.append('label', label)
    fd.append('description', description)
    fd.append('archive', archive)
    return http
      .post<DecoyTemplate>('/templates/upload', fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      .then((r) => r.data)
  },

  /** Remove a custom template. Built-ins return 400 — the UI
   * hides the delete button on those rows. */
  remove: (templateId: string) =>
    http.delete(`/templates/${encodeURIComponent(templateId)}`),
}


export const geodataApi = {
  status: () =>
    http.get<GeoDataStatus>('/geodata/status').then(r => r.data),

  update: (urls?: { geoip_url?: string; geosite_url?: string; mmdb_url?: string; type?: string }) =>
    http.post('/geodata/update', urls ?? {}).then(r => r.data),

  /** Live snapshot of the latest geo-update job. Polled while a
   * download is in flight; idle response (no job since boot) has
   * `active=false` and an empty `files` map. */
  progress: () =>
    http.get<GeoUpdateProgress>('/geodata/update/progress').then(r => r.data),
}

// ── DNS ───────────────────────────────────────────────────────────────────────

export interface HostDohState {
  enabled: boolean
  protected: string[]
  eligible: string[]
  other: string[]
}

export interface DnsTraceResult {
  domain: string
  rcode?: number
  resolved_ips: string[]
  latency_ms: number
  site_outbound: string | null
  server?: string | null
  transport?: string | null
  outbound?: string | null
}

export interface DnsSwitchState {
  pools: { key: string, name: string }[]
  primary: string
  pool: string
  outbound: string | null
  name: string | null
  reason: string
  candidates: number
  failures: number
  last_check: number | null
  last_change: number | null
}

export const dnsApi = {
  switchStatus: () => http.get<DnsSwitchState>('/dns/switch').then(r => r.data),
  hostDoh: () => http.get<HostDohState>('/dns/host-doh').then(r => r.data),
  setHostDoh: (enabled: boolean) =>
    http.put<HostDohState>('/dns/host-doh', { enabled }, { timeout: 60_000 }).then(r => r.data),
  trace: (domain: string) =>
    // Allow time for probe startup, DNS, teardown and the site route lookup.
    http.post<DnsTraceResult>('/dns/trace', { domain }, { timeout: 45_000 }).then(r => r.data),
  getSettings: () =>
    http.get<DnsSettings>('/dns/settings').then(r => r.data),

  updateSettings: (data: Partial<DnsSettings>) =>
    http.patch<DnsSettings>('/dns/settings', data).then(r => r.data),

  getRules: () =>
    http.get<DnsRule[]>('/dns/rules').then(r => r.data),

  createRule: (data: DnsRuleCreate) =>
    http.post<DnsRule>('/dns/rules', data).then(r => r.data),

  updateRule: (id: number, data: DnsRuleUpdate) =>
    http.put<DnsRule>(`/dns/rules/${id}`, data).then(r => r.data),

  deleteRule: (id: number) =>
    http.delete(`/dns/rules/${id}`),

  reorderRules: (ids: number[]) =>
    http.post('/dns/rules/reorder', ids),

  test: (domain: string, server?: string) =>
    http.post<DnsTestResult>('/dns/test', { domain, server }).then(r => r.data),

  testViaXray: (domain: string) =>
    http.post<DnsTestResult>('/dns/test-xray', { domain }).then(r => r.data),

  // Throwaway tunnel + DoH query: can take ~25 s on the backend.
  testViaNode: (data: DnsTestNodeRequest) =>
    http.post<DnsTestResult>('/dns/test-node', data, { timeout: 60_000 }).then(r => r.data),

  getQueryLogs: (params?: { domain?: string; limit?: number; offset?: number; cache_only?: boolean }) =>
    http.get<DnsQueryLog[]>('/dns/queries', { params }).then(r => r.data),

  clearQueryLogs: () =>
    http.delete('/dns/queries').then(() => undefined),

  getQueryStats: () =>
    http.get<DnsQueryStats>('/dns/queries/stats').then(r => r.data),
}

// ── Balancer Groups ───────────────────────────────────────────────────────────

export const balancersApi = {
  list: () => http.get<BalancerGroup[]>('/balancers').then(r => r.data),
  create: (data: BalancerGroupCreate) => http.post<BalancerGroup>('/balancers', data).then(r => r.data),
  update: (id: number, data: BalancerGroupUpdate) => http.patch<BalancerGroup>(`/balancers/${id}`, data).then(r => r.data),
  delete: (id: number) => http.delete(`/balancers/${id}`),
}

// ── Auto-checks (background speed sweep) ─────────────────────────────────────

export const resourcesApi = {
  processes: (refresh = false) =>
    http.get<ProcessesResponse>('/resources/processes', { params: { refresh } }).then(r => r.data),
  limits: () =>
    http.get<ResourceLimitsResponse>('/resources/limits').then(r => r.data),
  saveLimits: (data: {
    backend: { mem_mb: number | null; cpus: number | null }
    frontend: { mem_mb: number | null; cpus: number | null }
    nginx: { mem_mb: number | null; cpus: number | null }
    naive: { mem_mb: number | null; cpus: number | null }
    xray_mem_mb: number | null
  }) => http.put<ResourceLimitsSaved>('/resources/limits', data, { timeout: 60_000 }).then(r => r.data),
}

export const domainStatsApi = {
  destinations: (params: DestinationQuery) =>
    http.get<DestinationPage>('/domain-stats/destinations', { params }).then(r => r.data),
  collectDestinations: (enabled: boolean, by_device?: boolean) =>
    http.put<{ enabled: boolean }>('/domain-stats/destinations', { enabled, by_device }).then(r => r.data),
  clearDestinations: () => http.delete('/domain-stats/destinations').then(r => r.data),
  traffic: () => http.get<TrafficSnapshot>('/domain-stats/traffic').then(r => r.data),
  filter: (data: DomainFilter) =>
    http.put<DomainStatsConfig>('/domain-stats/filter', data).then(r => r.data),
  list: (params: DomainStatsQuery) =>
    http.get<DomainStatsPage>('/domain-stats', { params }).then(r => r.data),
  updateConfig: (data: Partial<Omit<DomainStatsConfig, 'overrides'>>) =>
    http.put<DomainStatsConfig>('/domain-stats/config', data).then(r => r.data),
  prune: (data: {
    everything?: boolean
    domains?: string[]
    older_than_days?: number
    keep_top?: number
    max_bytes?: number
  }) => http.post<{ removed: number; summary: DomainStatsSummary }>('/domain-stats/prune', data).then(r => r.data),
  createRules: (data: DomainRuleBody) =>
    http.post<DomainRuleResult>('/domain-stats/rules', data).then(r => r.data),
}

export const autocheckApi = {
  get: () => http.get<AutoCheck>('/autocheck').then(r => r.data),
  update: (data: AutoCheckUpdate) => http.put<AutoCheck>('/autocheck', data).then(r => r.data),
  /** Trigger a background sweep now. Pass scopeKind='all' + force=true
   *  (Nodes "Speed All") to re-test every node regardless of the saved
   *  scope AND the staleness guard. */
  run: (scopeKind?: string, force?: boolean) =>
    http.post<{ status: string }>('/autocheck/run', null, {
      params: {
        ...(scopeKind ? { scope_kind: scopeKind } : {}),
        ...(force ? { force: true } : {}),
      },
    }).then(r => r.data),
  /** Stop the running sweep after the node under test finishes. */
  cancel: () => http.post<{ status: string }>('/autocheck/cancel').then(r => r.data),
}

// ── NodeCircle ───────────────────────────────────────────────────────────────

export interface BackupSectionPlan {
  section: string
  incoming: number
  existing: number
  would_add: number
  would_update: number
  would_delete: number
}

export interface BackupRestorePlan {
  ok: boolean
  kind?: string | null
  bundle_version?: number | null
  pitun_version?: string | null
  exported_at?: string | null
  secrets_included: boolean
  mode: string
  plan: BackupSectionPlan[]
  warnings: string[]
}

/** Whole-box config backup. Export is a plain GET (the browser downloads it);
 *  restore is preview-then-commit so nothing is written unseen. */
export interface RouterModeStatus {
  configured_mode: string
  wan_interface: string
  lan_interface: string
  lan_address?: string | null
  lan_prefix?: number | null
  dhcp: { exists: boolean; running: boolean; status: string }
}

export interface LanTrial {
  id: string
  old: string
  new: string
  waiting: boolean
  seconds_left: number
}

export interface LanPreview {
  revision: string
  link: string
  old: string
  new: string
  network: string
  dhcp: boolean
  old_start: string
  old_end: string
  pool_start: string
  pool_end: string
  certificate: boolean
}

export interface WanFinding {
  level: 'ok' | 'warn' | 'error'
  title: string
  detail: string
  hint: string
}

export interface HostInterface {
  speed_mbps?: number | null
  master?: string
  wireless: boolean
  /** true = can be an AP, false = client-only, null = undetermined (no `iw`). */
  ap_capable: boolean | null
  wifi_detail: string
  wifi_modes: string[]
  name: string
  mac: string
  up: boolean
  carrier: boolean
  ipv4: string | null
  cidr: number | null
  is_default_route: boolean
}

/** A network card on the bus that produced no interface. Reporting "none
 *  found" about hardware that is physically present sends people looking
 *  anywhere but at the driver — usually a firmware blob that isn't installed. */
export interface UnclaimedNic {
  slot: string
  kind: 'wireless' | 'wired'
  vendor: string
  device: string
  driver: string
  reason: 'no_driver' | 'driver_but_no_interface'
}

export interface InterfaceInventory {
  items: HostInterface[]
  count: number
  /** True when the box has 2+ physical NICs, i.e. router mode is possible. */
  router_capable: boolean
  unclaimed?: UnclaimedNic[]
  /** Full wizard inspection only. Null if the host scan was incomplete. */
  setup?: {
    networks: Array<{ source: 'address' | 'route' | 'saved'; device: string; cidr: string }>
    panel_ips: string[] | null
  } | null
}

export const backupApi = {
  export: (includeSecrets: boolean) =>
    http.get('/system/backup', {
      params: includeSecrets ? { include_secrets: true } : {},
    }).then(r => r.data),
  preview: (bundle: unknown, mode: string, sections?: string[]) =>
    http.post<BackupRestorePlan>('/system/backup/preview', { bundle, mode, sections })
      .then(r => r.data),
  restore: (bundle: unknown, mode: string, sections?: string[]) =>
    http.post<BackupRestorePlan>('/system/backup/restore', { bundle, mode, sections })
      .then(r => r.data),
}

export const circleApi = {
  list: () => http.get<NodeCircle[]>('/nodecircle').then(r => r.data),
  create: (data: NodeCircleCreate) => http.post<NodeCircle>('/nodecircle', data).then(r => r.data),
  update: (id: number, data: NodeCircleUpdate) => http.patch<NodeCircle>(`/nodecircle/${id}`, data).then(r => r.data),
  delete: (id: number) => http.delete(`/nodecircle/${id}`),
  rotate: (id: number) => http.post<NodeCircle>(`/nodecircle/${id}/rotate`).then(r => r.data),
}

// ── Devices ──────────────────────────────────────────────────────────────────

export const devicesApi = {
  /**
   * `routing_set_id`: pass a numeric id to filter to members of that
   * set, or the literal string `"null"` to list global-only (unassigned)
   * devices. Omit to list all devices (current behaviour).
   */
  list: (params?: {
    online_only?: boolean
    policy?: string
    routing_set_id?: number | 'null'
  }) =>
    http.get<Device[]>('/devices', { params }).then(r => r.data),
  get: (id: number) =>
    http.get<Device>(`/devices/${id}`).then(r => r.data),
  update: (id: number, data: DeviceUpdate) =>
    http.patch<Device>(`/devices/${id}`, data).then(r => r.data),
  delete: (id: number) =>
    http.delete(`/devices/${id}`),
  scan: () =>
    http.post<DeviceScanResult>('/devices/scan').then(r => r.data),
  bulkPolicy: (data: DeviceBulkUpdate) =>
    http.post('/devices/bulk-policy', data),
  resetAllPolicies: () =>
    http.post('/devices/reset-all-policies'),
}

// ── Routing sets (v1.4) ─────────────────────────────────────────────────────

export const routingSetsApi = {
  list: () =>
    http.get<RoutingSet[]>('/routing-sets').then(r => r.data),
  /** Returns {used, maximum, available} — used by UI to gate the "+" button. */
  capacity: () =>
    http.get<RoutingSetCapacity>('/routing-sets/capacity').then(r => r.data),
  get: (id: number) =>
    http.get<RoutingSet>(`/routing-sets/${id}`).then(r => r.data),
  create: (data: RoutingSetCreate) =>
    http.post<RoutingSet>('/routing-sets', data).then(r => r.data),
  update: (id: number, data: RoutingSetUpdate) =>
    http.patch<RoutingSet>(`/routing-sets/${id}`, data).then(r => r.data),
  /**
   * `cascade='move-to-global'` reassigns dependent devices/rules to NULL
   * before deletion. Without it, the server returns 409 when there are
   * dependents (the UI should prompt the operator to confirm).
   */
  delete: (id: number, opts?: { cascade?: 'move-to-global' | 'delete' }) =>
    http.delete(`/routing-sets/${id}`, { params: opts }),
  bulkAssignDevices: (data: DeviceBulkSetAssign) =>
    http.post('/routing-sets/devices/bulk', data),
}

// ── Diagnostics ─────────────────────────────────────────────────────────────

/** Advisory release check — applies nothing. */
export interface UpdateCheckResult {
  current: string
  latest: string | null
  update_available: boolean
  /** "active node" | "direct" | "unreachable" — lets the UI tell
   *  "no update" apart from "we couldn't look". */
  network_path: string
  published_at?: string | null
  notes?: string | null
  error?: string | null
  /** Installing `latest` would REMOVE Settings → Updates (a downgrade
   *  below the version that introduced it). The box stays updatable, but
   *  only from a shell — say so BEFORE, not after. */
  target_lacks_update_ui?: boolean
  update_ui_since?: string
}

export interface UpdateStatus {
  state: 'idle' | 'queued' | 'running' | 'done' | 'failed' | 'available' | 'unknown'
  pct: number
  step: string
  message: string
  ok: boolean | null
  from?: string | null
  to?: string | null
  updated_at?: string | null
  /** Still true → the host agent never picked the request up (not
   *  installed, or not running). */
  request_pending: boolean
}

export interface UpdateAvailable {
  current: string
  latest: string | null
  update_available: boolean
  checked_at: string | null
}

export const updateApi = {
  /** Cached result of the backend's daily check — no GitHub call. */
  available: () =>
    http.get<UpdateAvailable>('/system/update/available').then(r => r.data),

  check: (prerelease = false) =>
    http.get<UpdateCheckResult>('/system/update/check', { params: { prerelease } })
      .then(r => r.data),

  status: () =>
    http.get<UpdateStatus>('/system/update/status').then(r => r.data),

  /** 202 — the work happens in a host agent and outlives this response;
   *  poll `status()` for progress. */
  start: (body: { version?: string; force?: boolean; prerelease?: boolean }) =>
    http.post<UpdateStatus>('/system/update/start', body).then(r => r.data),
}

export interface SniScanResult {
  ok: boolean
  tls13?: boolean
  http2?: boolean
  status?: number | null
  via: string
  detail: string
  /** Certificate the endpoint presents — lets a bare-IP scan surface the
   *  domain(s) behind it (usable as the REALITY serverName). */
  cert_subject?: string | null
  cert_name?: string | null
}

export interface LeakPolicy {
  enabled: boolean
  block_dot: boolean
  block_doh: boolean
}

export interface LeakReport {
  policy: LeakPolicy
  interface: string
  available: boolean
  applied: boolean | null
  counts: Partial<Record<'dns' | 'dns_miss' | 'ipv6' | 'dot' | 'doh', number>>
  ipv6_disabled: boolean | null
  resolvers: { host: string[] | null; container: string[] | null }
  dns_mode: string
  plain_exceptions: boolean
  advertised_dns?: string[]
  dns_paths?: { role: string; host: string; transport: string; outbound: string; local: boolean }[]
  risks: string[]
  monitor: 'pending' | 'observed' | 'quiet' | 'unavailable'
}

export interface IPv6Report {
  requested: boolean
  disabled: boolean | null
  enabled_links: string[]
  new_links_disabled: boolean | null
  profile_errors: string[]
  default_routes: string[] | null
  public_links: string[] | null
  private_uplink: string
  lan: {
    interface: string
    status: 'observed' | 'quiet' | 'unavailable'
    routers: Array<{ source: string; gateway: boolean; dhcpv6: boolean; dns: string[]; prefixes: string[] }>
  }
}

export const diagnosticsApi = {
  leakProtection: () => http.get<LeakReport>('/diagnostics/leak-protection').then(r => r.data),
  setLeakProtection: (policy: LeakPolicy) => http.put<void>('/diagnostics/leak-protection', policy).then(r => r.data),
  ipv6: () => http.get<IPv6Report>('/diagnostics/ipv6').then(r => r.data),
  ipv6Uplink: () => http.get<IPv6Report['lan']>('/diagnostics/ipv6/uplink').then(r => r.data),

  /** Check whether a domain is a viable REALITY dest (TLS 1.3 + ALPN h2),
   *  probed through the active node when one is set. */
  sniScan: (domain: string) =>
    http.post<SniScanResult>('/diagnostics/sni-scan', { domain }).then(r => r.data),

  healthChecks: () =>
    http.get<{ checks: Array<{ name: string; ok: boolean; detail: string; info?: boolean }> }>('/diagnostics/health-checks').then(r => r.data),

  network: () =>
    http.get<{
      interfaces: Array<{ name: string; state: string; addresses: string[] }>;
      gateway: { gateway: string | null; device: string | null; my_ip: string; subnet: string; recommendation: string | null };
      routes: Array<{ route: string }>;
      listeners: Array<{ proto: string; listen: string; process: string }>;
    }>('/diagnostics/network').then(r => r.data),

  resources: () =>
    http.get<{
      load_avg: string[];
      cpu_count: number;
      memory: { total_mb: number; used_mb: number; available_mb: number };
      disk: { total: string; used: string; available: string; use_percent: string };
      temperature: number | null;
      uptime: string;
    }>('/diagnostics/resources').then(r => r.data),

  logs: (lines?: number, level?: string) =>
    http.get<{ lines: string[] }>('/diagnostics/logs', { params: { lines: lines || 100, level: level || '' } }).then(r => r.data),

  explain: (body: RouteExplainRequest) =>
    http.post<RouteExplainResult>('/diagnostics/explain', body).then(r => r.data),
}

// ── Route Explainer ───────────────────────────────────────────────────────────

export interface RouteExplainRequest {
  target: string
  port?: number
  protocol?: string
  from_mac?: string | null
  verify_routing?: boolean
  test_reachability?: boolean
}

export interface RouteExplainResult {
  target: string
  port: number
  protocol: string
  is_ip: boolean
  dns: {
    is_ip: boolean
    matched_rule_id: number | null
    matched_rule_name: string | null
    matched_pattern: string | null
    server: string | null
    server_type: string | null
    uses_global_upstream: boolean
    query_strategy: string
    geosite_uncertain: boolean
    resolved_ips: string[]
    resolve_error: string | null
    note: string | null
  }
  routing: {
    matched_rule_id: number | null
    matched_rule_name: string | null
    matched_rule_type: string | null
    matched_value: string | null
    action: string | null
    outbound: string | null
    outbound_label: string | null
    certain: boolean
    blocking_rule: string | null
    rules_evaluated: number
    set_id: number | null
    set_name: string | null
    method: string
    probe_detail: string | null
    notes: string[]
  }
  reachability: {
    tested: boolean
    ok: boolean | null
    http_code: number | null
    latency_ms: number | null
    via: string | null
    detail: string | null
  }
}

// ── Recent Events ───────────────────────────────────────────────────────────
import type { Event as PiEvent } from '@/types'

export const eventsApi = {
  list: (params?: { limit?: number; category?: string; severity?: string; since?: string }) =>
    http.get<PiEvent[]>('/events', { params }).then(r => r.data),

  clear: () => http.delete<{ cleared: boolean }>('/events').then(r => r.data),
}

// ── Servers (managed VPS instances) ───────────────────────────────────────────
//
// Mirror of /api/servers routes. Note `naiveInstallScriptUrl` returns a
// raw URL the user can hand to <a download> rather than fetching itself —
// that way the browser handles the file download natively (correct
// Content-Disposition handling, no need to manage Blob URLs in code).

export const serversApi = {
  list: () => http.get<Server[]>('/servers').then(r => r.data),
  get: (id: number) => http.get<Server>(`/servers/${id}`).then(r => r.data),
  create: (data: ServerCreate) => http.post<Server>('/servers', data).then(r => r.data),
  update: (id: number, data: ServerUpdate) =>
    http.patch<Server>(`/servers/${id}`, data).then(r => r.data),
  delete: (id: number) => http.delete(`/servers/${id}`),
  test: (id: number, direct = false) =>
    http.post<ServerTestResult>(`/servers/${id}/test`, null, { params: { direct } }).then(r => r.data),
  testAll: (direct = false) =>
    http.post<ServerTestAllResult>('/servers/test-all', null, { params: { direct } }).then(r => r.data),
  chainPresence: (id: number) =>
    http.get<ServerChainPresence>(`/servers/${id}/chain-presence`).then(r => r.data),

  // ── Deployments (persistent install plans per protocol) ───────────────────

  listDeployments: (serverId: number) =>
    http.get<ServerDeployment[]>(`/servers/${serverId}/deployments`).then(r => r.data),

  upsertDeployment: (
    serverId: number,
    protocol: ServerDeploymentProtocol,
    data: ServerDeploymentUpsert,
  ) =>
    http.put<ServerDeployment>(`/servers/${serverId}/deployments/${protocol}`, data).then(r => r.data),

  deleteDeployment: (serverId: number, protocol: ServerDeploymentProtocol) =>
    http.delete(`/servers/${serverId}/deployments/${protocol}`),

  createNodeFromDeployment: (serverId: number, protocol: ServerDeploymentProtocol) =>
    http.post<Node>(`/servers/${serverId}/deployments/${protocol}/create-node`).then(r => r.data),

  // Auto-deploy (since v1.3.0-beta.1). Returns 202 + job_id; client
  // follows progress via serverTasksApi.{get, stream}.
  deploy: (
    serverId: number,
    body: { protocol: ServerDeploymentProtocol; config: Record<string, unknown> },
    direct = false,
  ) =>
    http.post<DeployJobAccepted>(`/servers/${serverId}/deploy`, body, { params: { direct } }).then(r => r.data),

  // ── WireGuard server-side clients (since v1.3.0-beta.4) ──────────────────
  // CRUD over the multi-client peer layer. All endpoints scoped to one
  // (server, protocol=wireguard) deployment; sync reconciles against
  // the server's actual peer list.

  listClients: (serverId: number) =>
    http.get<DeploymentClientList>(
      `/servers/${serverId}/deployments/wireguard/clients`,
    ).then(r => r.data),

  addClient: (serverId: number, body: DeploymentClientCreate, direct = false) =>
    http.post<DeploymentClient>(
      `/servers/${serverId}/deployments/wireguard/clients`,
      body,
      { params: { direct } },
    ).then(r => r.data),

  removeClient: (serverId: number, name: string, direct = false) =>
    http.delete(
      `/servers/${serverId}/deployments/wireguard/clients/${encodeURIComponent(name)}`,
      { params: { direct } },
    ),

  syncClients: (serverId: number, direct = false) =>
    http.post<DeploymentClientSyncResult>(
      `/servers/${serverId}/deployments/wireguard/clients/sync`,
      null,
      { params: { direct } },
    ).then(r => r.data),

  getClientConf: (serverId: number, name: string, direct = false) =>
    http.get<DeploymentClientConf>(
      `/servers/${serverId}/deployments/wireguard/clients/${encodeURIComponent(name)}/conf`,
      { params: { direct } },
    ).then(r => r.data),

  exportClientToNode: (
    serverId: number, name: string, body: ExportClientToNodeRequest = {}, direct = false,
  ) =>
    http.post<Node>(
      `/servers/${serverId}/deployments/wireguard/clients/${encodeURIComponent(name)}/export-node`,
      body,
      { params: { direct } },
    ).then(r => r.data),

  getOutboundSocks: (serverId: number) =>
    http.get<WireGuardOutboundSocksState>(
      `/servers/${serverId}/deployments/wireguard/outbound-socks`,
    ).then(r => r.data),

  setOutboundSocks: (
    serverId: number,
    body: { enabled: boolean; socks?: OutboundSocksConfig },
  ) =>
    http.post<WireGuardOutboundSocksState>(
      `/servers/${serverId}/deployments/wireguard/outbound-socks`,
      body,
    ).then(r => r.data),


  // JSON backup. `includeSecrets=false` (default) strips passwords and
  // private keys — safer to share or commit accidentally. With
  // `includeSecrets=true` the bundle is round-trip-perfect but
  // contains plaintext credentials; treat it like a password file.
  exportJSON: async (includeSecrets: boolean): Promise<void> => {
    const r = await http.get('/servers/export-json', {
      params: { include_secrets: includeSecrets },
      responseType: 'json',
    })
    const blob = new Blob([JSON.stringify(r.data, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    const ts = (r.data?.exported_at ?? '').replace(/[:.]/g, '-')
    const tag = includeSecrets ? 'with-secrets' : 'no-secrets'
    a.download = `pitun-servers-${ts}-${tag}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  },

  importJSON: (bundle: unknown, replace = false) =>
    http.post<{ imported: number; skipped: number; overwritten?: number; errors: string[]; has_secrets: boolean }>(
      '/servers/import-json',
      bundle,
      { params: { replace } },
    ).then(r => r.data),
}

// ── Server-tasks (Jobs) ─────────────────────────────────────────────────────
//
// Companion to `serversApi.deploy` — list / detail / cancel + a WS
// connector for live log streams. Kept in this file (rather than a
// dedicated module) for symmetry with the other endpoints; React Query
// hooks live in `useServerTasks.ts`.

// Extra SOCKS5 proxy endpoints (each its own xray process) — Dashboard's
// Proxy Endpoints section.
export const endpointsApi = {
  list: () => http.get<ProxyEndpoint[]>('/endpoints').then(r => r.data),
  getConnectionHistory: (id: number, period: ConnectionPeriod) =>
    http.get<ConnectionSeries>(`/endpoints/${id}/connections/history`, { params: { period } }).then(r => r.data),
  create: (data: ProxyEndpointCreate) =>
    http.post<ProxyEndpoint>('/endpoints', data).then(r => r.data),
  update: (id: number, data: ProxyEndpointUpdate) =>
    http.patch<ProxyEndpoint>(`/endpoints/${id}`, data).then(r => r.data),
  delete: (id: number) => http.delete(`/endpoints/${id}`),
  restart: (id: number) =>
    http.post<ProxyEndpoint>(`/endpoints/${id}/restart`).then(r => r.data),
}

export const serverTasksApi = {
  list: (params?: {
    server_id?: number; kind?: string; status?: JobStatus;
    limit?: number; offset?: number;
  }) =>
    http.get<JobListResponse>('/server-tasks', { params }).then(r => r.data),

  get: (jobId: string) =>
    http.get<JobRead>(`/server-tasks/${jobId}`).then(r => r.data),

  cancel: (jobId: string) =>
    http.post<{ job_id: string; cancelled: boolean }>(
      `/server-tasks/${jobId}/cancel`,
    ).then(r => r.data),
}

/** Open a WebSocket on `/api/server-tasks/{jobId}/stream`. Returns the
 * underlying WebSocket so the caller can attach `onmessage` / `onclose`
 * / call `.close()` on unmount. The token query param is required by the
 * backend; we read it from localStorage same as createLogSocket.
 */
export function createServerTaskSocket(jobId: string): WebSocket {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const wsBase = `${proto}//${window.location.host}/api`
  const token = localStorage.getItem('pitun_token') || ''
  return new WebSocket(
    `${wsBase}/server-tasks/${encodeURIComponent(jobId)}/stream?token=${encodeURIComponent(token)}`,
  )
}

// ── x-ui-pro / 3x-ui panel management (since v1.3.0-beta.7) ──────────────────

import type {
  ChainClientRead,
  ChainCreateChannelInput,
  ChainRead,
  InboundPreset,
  XuiClient as XuiClientType,
  XuiInbound,
  XuiServer,
} from '@/types'

export const xuiApi = {
  /** GET /api/xui/presets — the 6 wired-in inbound preset templates. */
  listPresets: async (): Promise<InboundPreset[]> => {
    const r = await http.get('/xui/presets')
    return r.data
  },

  /** GET /api/xui/servers — registered XuiServer rows (one per panel). */
  listServers: async (): Promise<XuiServer[]> => {
    const r = await http.get('/xui/servers')
    return r.data
  },

  getServer: async (id: number): Promise<XuiServer> => {
    const r = await http.get(`/xui/servers/${id}`)
    return r.data
  },

  /** POST /api/xui/servers/import — register a panel from its `xui://`
   *  URI (or discrete fields). The endpoint probes the Bearer token
   *  before persisting, so a 400 here means the panel itself rejected
   *  the credentials. Surface the detail verbatim in the UI. */
  importServer: async (params: {
    server_id: number
    uri?: string
    api_token?: string
    panel_port?: number
    panel_basepath?: string
    panel_user?: string
    panel_pass?: string
    domain?: string
    mode?: 'bare' | 'xui-pro'
  }): Promise<XuiServer> => {
    const r = await http.post('/xui/servers/import', params)
    return r.data
  },

  deleteServer: async (id: number): Promise<void> => {
    await http.delete(`/xui/servers/${id}`)
  },

  /** POST /api/xui/servers/{id}/probe — re-test the Bearer token.
   *  Persisted `last_check` / `last_check_error` come back on the
   *  response so the UI can update the badge in one round-trip. */
  probeServer: async (id: number, direct = false): Promise<XuiServer> => {
    const r = await http.post(`/xui/servers/${id}/probe`, null, { params: { direct } })
    return r.data
  },

  /** POST /api/xui/servers/{id}/sync — reconcile the local
   *  `XuiClient` cache with what's actually on the panel right now.
   *  Counts what was added / updated / removed; cascade-cleans Node
   *  rows whose backing client vanished from the panel. */
  /** POST /api/xui/servers/{id}/apply-policy — write the connection
   *  timeouts from Settings into the panel's xray template. Patches what
   *  the panel already has; idempotent (`changed:false` on a repeat). */
  applyPolicy: async (id: number, restart = true): Promise<{
    xui_server_id: number
    changed: boolean
    applied: Record<string, number>
    detail: string
  }> => {
    const r = await http.post(
      `/xui/servers/${id}/apply-policy`, null, { params: { restart } },
    )
    return r.data
  },

  syncServer: async (id: number, direct = false): Promise<{
    xui_server_id: number
    added: number
    updated: number
    removed: number
    chain_skipped: number
    orphan_nodes_removed: number
  }> => {
    const r = await http.post(`/xui/servers/${id}/sync`, null, { params: { direct } })
    return r.data
  },

  /** POST /api/xui/servers/{id}/healthcheck — multi-layer probe
   *  (panel API, xray state, SSH-checked nginx / ufw / cert / disk).
   *  Returns the same `{ok, checks}` shape as the chain healthcheck. */
  healthcheckServer: async (id: number, direct = false): Promise<{
    xui_server_id: number
    ok: boolean
    checks: Array<{ name: string; status: 'ok' | 'warn' | 'fail'; detail?: string | null }>
  }> => {
    const r = await http.post(`/xui/servers/${id}/healthcheck`, null, { params: { direct } })
    return r.data
  },

  /** GET /api/xui/servers/{id}/xray — the core running inside the panel and
   *  the versions it can install. */
  panelXray: async (id: number, direct = false): Promise<XuiXrayInfo> => {
    const r = await http.get(`/xui/servers/${id}/xray`, { params: { direct } })
    return r.data
  },

  /** POST /api/xui/servers/{id}/xray/update — install a core (or roll back). */
  updatePanelXray: async (id: number, version: string, direct = false): Promise<XuiXrayUpdateResult> => {
    const r = await http.post(`/xui/servers/${id}/xray/update`, { version }, { params: { direct }, timeout: 240_000 })
    return r.data
  },

  /** GET /api/xui/servers/{id}/panel-update — panel version vs. the latest release. */
  panelUpdateInfo: async (id: number, direct = false): Promise<XuiPanelUpdateInfo> => {
    const r = await http.get(`/xui/servers/${id}/panel-update`, { params: { direct } })
    return r.data
  },

  /** POST /api/xui/servers/{id}/panel-update — back up the panel DB, then update. */
  updatePanel: async (id: number, direct = false): Promise<XuiPanelUpdateResult> => {
    const r = await http.post(`/xui/servers/${id}/panel-update`, null, { params: { direct }, timeout: 330_000 })
    return r.data
  },

  /** GET /api/xui/servers/{id}/uri — the panel's `xui://` URI (token + login
   *  included), for re-importing it on another PiTun box. */
  panelUri: async (id: number): Promise<string> => {
    const r = await http.get<{ uri: string }>(`/xui/servers/${id}/uri`)
    return r.data.uri
  },

  /** GET /api/xui/servers/{id}/ports — which of `ports` are free on the
   *  panel's VPS (panel inbounds + one SSH `ss`/`ufw` probe). Read-only. */
  checkPorts: async (id: number, ports: number[], direct = false): Promise<XuiPortCheck> => {
    const r = await http.get(`/xui/servers/${id}/ports`, {
      params: { candidates: ports.join(','), direct },
    })
    return r.data
  },

  /** POST /api/xui/servers/{id}/fakesite/rotate — pick a random
   *  template from /root/randomfakehtml-master and swap into nginx
   *  /var/www/html. Only valid for xui-pro panels. */
  rotateFakesite: async (id: number, direct = false): Promise<{
    ok: boolean; name?: string | null; detail?: string | null
  }> => {
    const r = await http.post(`/xui/servers/${id}/fakesite/rotate`, null, { params: { direct } })
    return r.data
  },

  /** POST /api/xui/servers/{id}/fakesite/upload — multipart .zip
   *  archive that replaces the served fakesite root. Zip must
   *  contain an index.html within the first two levels. ≤100 MB. */
  uploadFakesite: async (id: number, zip: File, direct = false): Promise<{
    ok: boolean; name?: string | null; detail?: string | null
  }> => {
    const fd = new FormData()
    fd.append('file', zip)
    const r = await http.post(`/xui/servers/${id}/fakesite/upload`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      params: { direct },
    })
    return r.data
  },

  // ── Inbounds ────────────────────────────────────────────────────────────
  listInbounds: async (serverId: number, direct = false): Promise<XuiInbound[]> => {
    const r = await http.get(`/xui/servers/${serverId}/inbounds`, { params: { direct } })
    return r.data
  },

  createInbound: async (
    serverId: number,
    body: { preset_id: string; values: Record<string, unknown>; remark?: string },
    direct = false,
  ): Promise<XuiInbound> => {
    const r = await http.post(`/xui/servers/${serverId}/inbounds`, body, { params: { direct } })
    return r.data
  },

  deleteInbound: async (serverId: number, inboundId: number, direct = false): Promise<void> => {
    await http.delete(`/xui/servers/${serverId}/inbounds/${inboundId}`, { params: { direct } })
  },

  // ── Clients ─────────────────────────────────────────────────────────────
  addClient: async (
    serverId: number,
    inboundId: number,
    body: { label?: string; extras?: Record<string, unknown> } = {},
    direct = false,
  ): Promise<XuiClientType> => {
    const r = await http.post(
      `/xui/servers/${serverId}/inbounds/${inboundId}/clients`,
      body,
      { params: { direct } },
    )
    return r.data
  },

  deleteClient: async (
    serverId: number, inboundId: number, clientUuid: string, direct = false,
  ): Promise<void> => {
    await http.delete(
      `/xui/servers/${serverId}/inbounds/${inboundId}/clients/${encodeURIComponent(clientUuid)}`,
      { params: { direct } },
    )
  },

  /** Convert one inbound-side client (vless / vmess / trojan / etc.)
   *  into a routable PiTun Node. Idempotent — re-export of the same
   *  client returns the existing node id. `clientId` accepts the
   *  UUID or the client email. */
  exportInboundClientToNode: async (
    serverId: number, inboundId: number, clientId: string,
    body: { name?: string } = {},
  ): Promise<{ node_id: number; reused: boolean }> => {
    const r = await http.post(
      `/xui/servers/${serverId}/inbounds/${inboundId}/clients/${encodeURIComponent(clientId)}/export-node`,
      body,
    )
    return r.data
  },

  /**
   * Fetch a pasteable share URI for one x-ui inbound client — used to
   * render a QR code without persisting a Node. Returns `{ uri, reason }`:
   * `reason` is non-null when the protocol/inbound doesn't yield a URI
   * (e.g. WireGuard or a malformed client).
   */
  getInboundClientShareUri: async (
    serverId: number, inboundId: number, clientId: string,
  ): Promise<{ uri: string | null; reason: string | null }> => {
    const r = await http.get(
      `/xui/servers/${serverId}/inbounds/${inboundId}/clients/${encodeURIComponent(clientId)}/share-uri`,
    )
    return r.data
  },

  // ── Chains (since v1.3.0-beta.7) ───────────────────────────────────────
  listChains: async (): Promise<ChainRead[]> => {
    const r = await http.get('/xui/chains')
    return r.data
  },

  getChain: async (id: number): Promise<ChainRead> => {
    const r = await http.get(`/xui/chains/${id}`)
    return r.data
  },

  /** POST /api/xui/chains — atomic create. Backend may take 5-30s
   *  because it does N×2 add_inbound calls + xrayTemplateConfig push
   *  + Xray restart on the relay. Frontend should show a busy
   *  indicator and accept a slow response. */
  createChain: async (params: {
    name: string
    exit_xui_server_id: number
    relay_xui_server_id: number
    exit_sni: string
    channels: ChainCreateChannelInput[]
  }, direct = false): Promise<ChainRead> => {
    const r = await http.post('/xui/chains', params, { params: { direct } })
    return r.data
  },

  deleteChain: async (id: number, direct = false): Promise<void> => {
    await http.delete(`/xui/chains/${id}`, { params: { direct } })
  },

  /** DELETE /api/xui/chains/{id}/channels/{cid} — remove one channel.
   *  Cleans inbounds on both panels + UFW + relay template + any
   *  Nodes exported from this channel. If it was the last channel,
   *  the whole chain is dropped. */
  deleteChainChannel: async (
    chainId: number, channelId: number, direct = false,
  ): Promise<void> => {
    await http.delete(`/xui/chains/${chainId}/channels/${channelId}`, { params: { direct } })
  },

  /** Run a read-only diagnostic sweep over both panels + the live
   *  xray config. Returns a list of pass/fail/warn checks. */
  healthcheckChain: async (id: number, direct = false): Promise<{
    chain_id: number
    ok: boolean
    checks: { name: string; status: 'ok' | 'warn' | 'fail'; detail?: string }[]
  }> => {
    const r = await http.post(`/xui/chains/${id}/healthcheck`, null, { params: { direct } })
    return r.data
  },

  // Chain clients
  listChainClients: async (chainId: number): Promise<ChainClientRead[]> => {
    const r = await http.get(`/xui/chains/${chainId}/clients`)
    return r.data
  },

  /** Spawns N panel-side clients (one per channel). Backend label
   *  default = `pi-XXXXXXXX` (8 hex). */
  addChainClient: async (
    chainId: number, body: { label?: string } = {}, direct = false,
  ): Promise<ChainClientRead> => {
    const r = await http.post(`/xui/chains/${chainId}/clients`, body, { params: { direct } })
    return r.data
  },

  deleteChainClient: async (
    chainId: number, chainClientId: number, direct = false,
  ): Promise<void> => {
    await http.delete(`/xui/chains/${chainId}/clients/${chainClientId}`, { params: { direct } })
  },

  /** Convert N (chain-client × channel) pairs into N Node rows.
   *  Empty `channel_ids` means "all channels"; idempotent on
   *  channels that were already exported (skipped silently). */
  exportChainClientNodes: async (
    chainId: number, chainClientId: number,
    body: { channel_ids?: number[]; name_prefix?: string } = {}, direct = false,
  ): Promise<{ exported_node_ids: number[] }> => {
    const r = await http.post(
      `/xui/chains/${chainId}/clients/${chainClientId}/export-nodes`,
      body,
      { params: { direct } },
    )
    return r.data
  },
}

// ── Host network configuration (since v1.3.3) ─────────────────────────────────
//
// Read current network state (interface / manager / mode / IP / gateway / DNS)
// from the backend. Used by Settings → Network. Apply/confirm/rollback come
// in sub-tasks 2-3.

export interface NetworkState {
  interface: string
  manager: 'networkmanager' | 'networkd' | 'ifupdown' | 'dhcpcd' | 'unknown'
  mode: 'dhcp' | 'static' | 'manual' | 'unknown'
  ip: string | null
  cidr: number | null
  gateway: string | null
  dns: string[]
  /** Operator-visible diagnostics. E.g. "upstream gateway is another PiTun".
   *  Frontend renders these as banners on the Network page. */
  warnings: string[]
}

export interface NetworkBackup {
  id: string
  created_at: string
  manager: string
  interface: string
  live_state: {
    ip: string | null
    cidr: number | null
    gateway: string | null
    dns: string[]
    mode: string
  }
}

export interface NetworkProbeResult {
  reachable: boolean
  detail: string
}

export interface NetworkApplyResult {
  ok: boolean
  backup: {
    id: string
    created_at: string
    manager: string
    live_state: NetworkBackup['live_state']
  }
  new_state: NetworkState
}

/** `POST /network/rollback` does NOT answer with `backup` — it reports
 *  what it restored FROM, under a different key and without `manager`.
 *  Typing it as `NetworkApplyResult` made `data.backup.id` compile while
 *  being `undefined` at runtime. */
export interface NetworkRollbackResult {
  ok: boolean
  restored_from: {
    id: string
    created_at: string
    live_state: NetworkBackup['live_state']
  }
  new_state: NetworkState
}

export type WifiBand = '2.4' | '5'
export type WifiSurvey = {
  radios: { name: string; model?: string | null; driver: string | null; phy: string; concurrent: boolean; channels: Record<WifiBand, number[]> }[]
  dual: [string, string] | null
  resources?: { cpu: number; cores: number; total: number; free: number }
  measurements?: {
    name: string; ap: boolean; channel: number | null; width: number | null; clients: number | null
    scan: 'off' | 'complete' | 'unavailable'
    bands: {
      band: WifiBand; recommended: number | null; basis: 'busy' | 'neighbours' | null
      rows: { channel: number; busy: number | null; count: number }[]
    }[]
  }[]
}

export const networkApi = {
  wifiSurvey: (ports: string[], wan: string, analyze = false, scan = false) =>
    http.post<WifiSurvey>('/network/wifi/survey', { ports, wan, analyze, scan }, { timeout: 65000 }).then(r => r.data),
  interfaces: () =>
    http.get<InterfaceInventory>('/network/interfaces').then(r => r.data),
  setupInterfaces: () =>
    http.get<InterfaceInventory>('/network/interfaces', { params: { setup: true } }).then(r => r.data),
  routerMode: () =>
    http.get<RouterModeStatus>('/network/router-mode').then(r => r.data),
  diagnoseWan: () =>
    http.get<{ findings: WanFinding[] }>('/network/router-mode/diagnose').then(r => r.data),
  routerModePending: () =>
    http.get<{ pending: boolean; deadline?: string; seconds_left: number; lan?: LanTrial; wifi?: boolean }>(
      '/network/router-mode/pending').then(r => r.data),
  lanStatus: () =>
    http.get<{ address: string; link: string; covered: boolean }>('/network/lan').then(r => r.data),
  previewLan: (address: string) =>
    http.post<LanPreview>('/network/lan/preview', { address }).then(r => r.data),
  applyLan: (preview: LanPreview) =>
    http.post<LanTrial>('/network/lan/apply', { address: preview.new, revision: preview.revision },
      { timeout: 70_000 }).then(r => r.data),
  resolveLan: (id: string, keep: boolean) =>
    http.post(keep ? '/network/lan/confirm' : '/network/lan/rollback', { trial_id: id }, { timeout: 70_000 }),
  confirmRouterMode: () =>
    http.post<{ confirmed: boolean }>('/network/router-mode/confirm').then(r => r.data),
  getState: async (): Promise<NetworkState> => {
    const r = await http.get('/network/state')
    return r.data
  },

  /** Pre-flight reachability check on a candidate gateway. Frontend
   *  calls this before submitting `apply` so the operator gets an
   *  early "this IP doesn't ping" warning instead of a half-applied
   *  config that leaves them without internet. */
  probe: async (ip: string): Promise<NetworkProbeResult> => {
    const r = await http.get('/network/probe', { params: { ip } })
    return r.data
  },

  /** Persist + apply gateway/DNS changes. Backend snapshots the
   *  current state first; the returned `backup.id` is what `rollback`
   *  defaults to (newest), but specific ids work too. */
  apply: async (body: { gateway?: string; dns?: string[] }): Promise<NetworkApplyResult> => {
    const r = await http.post('/network/apply', body)
    return r.data
  },

  /** Restore a previous configuration. Empty body = newest backup. */
  rollback: async (backup_id?: string): Promise<NetworkRollbackResult> => {
    const r = await http.post('/network/rollback', { backup_id })
    return r.data
  },

  listBackups: async (): Promise<{ items: NetworkBackup[]; count: number }> => {
    const r = await http.get('/network/backups')
    return r.data
  },

  /** Delete one backup by id. Idempotent. */
  deleteBackup: async (id: string): Promise<void> => {
    await http.delete(`/network/backups/${encodeURIComponent(id)}`)
  },

  /** Wipe all backups. UI is expected to confirm first. */
  clearBackups: async (): Promise<{ ok: boolean; removed: number }> => {
    const r = await http.delete('/network/backups')
    return r.data
  },
}

// ── WebSocket log stream ──────────────────────────────────────────────────────

export function createLogSocket(onLine: (line: string) => void): WebSocket {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const wsBase = `${proto}//${window.location.host}/api`
  const token = localStorage.getItem('pitun_token') || ''
  const ws = new WebSocket(`${wsBase}/logs/stream?token=${encodeURIComponent(token)}`)
  ws.onmessage = (e) => {
    if (e.data) onLine(e.data as string)
  }
  return ws
}

// ── AI assistant ──────────────────────────────────────────────────────────────

export type AssistantProvider = 'openrouter' | 'openai' | 'anthropic' | 'local'

export interface AssistantSettings {
  enabled: boolean
  provider: AssistantProvider
  model: string
  base_url: string
  default_base_url: string
  egress: 'active' | 'direct'
  small_mode: 'auto' | 'on' | 'off'
  small_active: boolean
  web_search: boolean
  voice_mode: 'browser' | 'provider' | 'server' | 'off'
  stt_url: string
  stt_model: string
  voice_lang: string
  mcp_enabled: boolean
  screenshot_days: number
  monthly_token_limit: number
  has_key: Record<AssistantProvider, boolean>
  usage: { input: number; output: number; cost: number; requests: number }
  providers: AssistantProvider[]
}

export interface AssistantSettingsPatch {
  enabled?: boolean
  provider?: AssistantProvider
  model?: string
  base_url?: string
  egress?: 'active' | 'direct'
  small_mode?: 'auto' | 'on' | 'off'
  web_search?: boolean
  voice_mode?: 'browser' | 'provider' | 'server' | 'off'
  stt_url?: string
  stt_model?: string
  voice_lang?: string
  mcp_enabled?: boolean
  screenshot_days?: number
  monthly_token_limit?: number
  api_key?: string
}

export interface AssistantModel {
  id: string
  name: string
  context?: number | null
  tools?: boolean
  vision?: boolean
  prompt_price?: number | null
  completion_price?: number | null
}

export interface AssistantPlanStep {
  method: string
  path: string
  query?: Record<string, unknown> | null
  body?: unknown
  note?: string
  no_undo?: boolean
}

export interface AssistantPlan {
  id: number
  conversation_id: number
  title: string
  summary: string
  steps: AssistantPlanStep[]
  before: unknown[]
  status: 'pending' | 'running' | 'executed' | 'failed' | 'rejected' | 'undone'
  results: { status: number; ok: boolean; body: unknown }[]
  decided_by?: string | null
  can_undo?: boolean
  undo_skipped?: string[]
  undo_ok?: boolean
  undo_error?: unknown
}

export interface AssistantImage {
  media_type: string
  data: string // base64, no data: prefix
}

export interface AssistantFact {
  id: number
  text: string
  created_at: string
  confirmed: boolean
}

export interface AssistantLocalServer {
  base_url: string
  kind: string
  host: string
  port: number
  models: string[]
}

export interface AssistantMacroParam {
  type?: string
  description?: string
  enum?: string[]
  items?: { type?: string }
}

export interface AssistantMacro {
  name: string
  description: string
  parameters: { properties: Record<string, AssistantMacroParam>; required?: string[] }
}

export interface AssistantMcpToken {
  id: number
  name: string
  prefix: string
  scope: 'read' | 'plan'
  created_by: string
  created_at: string
  last_used_at: string | null
}

export interface AssistantPendingPlan {
  id: number
  title: string
  status: string
  conversation_id: number
  conversation_title: string
  source: 'chat' | 'mcp'
}

export interface AssistantJob {
  plan_id: number
  step: number
  job_id: string
  status: string
  line: string
}

export type AssistantItem =
  | { kind: 'sources'; articles: { id: string; title: string }[] }
  | { kind: 'user' | 'assistant' | 'note'; text: string; images?: string[]; images_removed?: number }
  | { kind: 'form'; macro: string; args: Record<string, unknown>; reason?: string; fid?: number }
  | { kind: 'tool'; name: string; summary: string; ok?: boolean }
  | { kind: 'plan'; plan: AssistantPlan }
  | { kind: 'error'; text: string }

export type AssistantEvent =
  | { type: 'sources'; articles: { id: string; title: string }[] }
  | { type: 'message'; text: string }
  | { type: 'user_masked'; text: string }
  | { type: 'tool'; name: string; summary: string }
  | { type: 'tool_done'; name: string; ok: boolean }
  | { type: 'plan'; plan: AssistantPlan }
  | { type: 'usage'; input: number; output: number; cost: number }
  | ({ type: 'job' } & AssistantJob)
  | { type: 'form'; macro: string; args: Record<string, unknown>; reason?: string }
  | { type: 'error'; message: string }
  | { type: 'done' }

/** POST and read an NDJSON event stream (fetch, so the Bearer header carries auth). */
async function ndjson<E>(path: string, body: unknown, onEvent: (e: E) => void, signal?: AbortSignal) {
  const token = localStorage.getItem('pitun_token')
  const resp = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  })
  if (!resp.ok || !resp.body) {
    let detail = `HTTP ${resp.status}`
    try {
      const j = await resp.json()
      if (j?.detail) detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch { /* not json */ }
    throw new Error(detail)
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) {
      buf += decoder.decode()
      if (buf.trim()) { try { onEvent(JSON.parse(buf.trim()) as E) } catch { /* partial */ } }
      break
    }
    buf += decoder.decode(value, { stream: true })
    let nl: number
    while ((nl = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, nl).trim()
      buf = buf.slice(nl + 1)
      if (line) {
        try { onEvent(JSON.parse(line) as E) } catch { /* skip partial */ }
      }
    }
  }
}

export const assistantApi = {
  settings: () => http.get<AssistantSettings>('/assistant/settings').then(r => r.data),
  patchSettings: (data: AssistantSettingsPatch) =>
    http.patch<AssistantSettings>('/assistant/settings', data).then(r => r.data),
  test: () =>
    http.post<{ ok: boolean; tool_calling: boolean; error: string | null; note?: string | null }>(
      '/assistant/test', undefined, { timeout: 200_000 }).then(r => r.data),
  models: () => http.get<AssistantModel[]>('/assistant/models', { timeout: 60_000 }).then(r => r.data),
  conversations: () =>
    http.get<{ id: number; title: string; updated_at: string }[]>('/assistant/conversations').then(r => r.data),
  createConversation: () =>
    http.post<{ id: number; title: string }>('/assistant/conversations').then(r => r.data),
  conversation: (id: number) =>
    http.get<{ id: number; title: string; items: AssistantItem[] }>(`/assistant/conversations/${id}`).then(r => r.data),
  deleteConversation: (id: number) => http.delete(`/assistant/conversations/${id}`),
  send: (id: number, text: string, images: AssistantImage[], onEvent: (e: AssistantEvent) => void,
    signal?: AbortSignal) =>
    ndjson<AssistantEvent>(`/assistant/conversations/${id}/messages`, { text, images }, onEvent, signal),
  decide: (planId: number, decision: 'approve' | 'reject', onEvent: (e: AssistantEvent) => void,
    signal?: AbortSignal) =>
    ndjson<AssistantEvent>(`/assistant/plans/${planId}/${decision}`, undefined, onEvent, signal),
  transcribe: (audio: Blob, language: string) => {
    const fd = new FormData()
    fd.append('audio', audio, audio.type.includes('ogg') ? 'speech.ogg' : audio.type.includes('mp4') ? 'speech.m4a' : 'speech.webm')
    fd.append('language', language)
    return http.post<{ text: string }>('/assistant/transcribe', fd, { timeout: 150_000 }).then(r => r.data.text)
  },
  mcpTokens: () => http.get<AssistantMcpToken[]>('/assistant/mcp/tokens').then(r => r.data),
  createMcpToken: (name: string, scope: 'read' | 'plan') =>
    http.post<AssistantMcpToken & { token: string }>('/assistant/mcp/tokens', { name, scope }).then(r => r.data),
  revokeMcpToken: (id: number) => http.delete(`/assistant/mcp/tokens/${id}`),
  pendingPlans: () => http.get<AssistantPendingPlan[]>('/assistant/plans', { params: { status: 'pending' } }).then(r => r.data),
  macros: () => http.get<AssistantMacro[]>('/assistant/macros').then(r => r.data),
  runMacro: (id: number, name: string, args: Record<string, unknown>, onEvent: (e: AssistantEvent) => void,
    signal?: AbortSignal) =>
    ndjson<AssistantEvent>(`/assistant/conversations/${id}/macro`, { name, args }, onEvent, signal),
  undo: (planId: number) =>
    http.post<AssistantPlan>(`/assistant/plans/${planId}/undo`, undefined, { timeout: 120_000 }).then(r => r.data),
  facts: () => http.get<AssistantFact[]>('/assistant/facts').then(r => r.data),
  addFact: (text: string) => http.post<AssistantFact>('/assistant/facts', { text }).then(r => r.data),
  confirmFact: (id: number) => http.post(`/assistant/facts/${id}/confirm`),
  deleteFact: (id: number) => http.delete(`/assistant/facts/${id}`),
  discover: () =>
    http.get<AssistantLocalServer[]>('/assistant/discover', { timeout: 60_000 }).then(r => r.data),
}
