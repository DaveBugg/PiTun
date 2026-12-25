// ── Auth ──────────────────────────────────────────────────────────────────────
export interface LoginRequest {
  username: string
  password: string
}
export interface TokenResponse {
  access_token: string
  token_type: string
}
export interface ChangePasswordRequest {
  current_password: string
  new_password: string
}
export interface UserInfo {
  id: number
  username: string
}

// ── Node ──────────────────────────────────────────────────────────────────────

export type Protocol = 'vless' | 'vmess' | 'trojan' | 'ss' | 'wireguard' | 'socks' | 'hy2' | 'naive'
export type Transport = 'tcp' | 'ws' | 'grpc' | 'h2' | 'xhttp' | 'httpupgrade' | 'kcp' | 'quic'
export type TlsMode = 'none' | 'tls' | 'reality'

export interface Node {
  id: number
  name: string
  enabled: boolean
  protocol: Protocol
  address: string
  port: number
  uuid?: string
  password?: string
  transport: Transport
  tls: TlsMode
  sni?: string
  fingerprint: string
  alpn?: string
  allow_insecure: boolean
  pinned_cert_sha256?: string | null
  ws_path: string
  ws_host?: string
  ws_headers?: string
  grpc_service?: string
  grpc_mode: string
  grpc_authority?: string
  http_path: string
  http_host?: string
  kcp_seed?: string
  kcp_header: string
  reality_pbk?: string
  reality_sid?: string
  reality_spx?: string
  flow?: string
  wg_private_key?: string
  wg_public_key?: string
  wg_preshared_key?: string
  wg_endpoint?: string
  wg_mtu: number
  wg_reserved?: string
  wg_local_address?: string
  hy2_obfs?: string
  hy2_obfs_password?: string
  hy2_hop_ports?: string
  hy2_hop_interval?: string
  // NaiveProxy
  internal_port?: number
  naive_padding?: boolean
  group?: string
  note?: string
  subscription_id?: number
  latency_ms?: number
  last_check?: string
  is_online: boolean
  // Last speed reading (Mbps) + when it was taken. The UI greys/reddens a
  // reading older than ~6h.
  speed_mbps?: number | null
  speed_max_mbps?: number | null
  speed_tested_at?: string | null
  /** Exit identity read back through the tunnel by the speed / internet
   *  check. `country` (ISO-3166 alpha-2) drives the flag badge: it is where
   *  the traffic actually surfaces, so it beats anything inferred from the
   *  address — which for a chained node is the entry hop's country. */
  country?: string | null
  exit_ip?: string | null
  exit_checked_at?: string | null
  order: number
  chain_node_id?: number | null
  // Optional link to a Server (the VPS hosting this node's upstream).
  // Purely informational — does not affect routing/connection.
  server_id?: number | null
  // Optional link to a DeploymentClient — set on Nodes that were
  // exported from a multi-client server-side deployment (WireGuard).
  // Drives the "from server X" source label and the orphan badge.
  from_deployment_client_id?: number | null
  // True when the source DeploymentClient has been removed server-side
  // (sync detected the peer is gone) or via Remove client. The Node
  // keeps working but warns the admin that the upstream peer is dead.
  client_orphan?: boolean
  /** `chain_node_id` points at a node that no longer exists. Computed
   *  server-side on every read, so it also catches rows broken by an
   *  older version or an external DB edit. */
  chain_orphan?: boolean
}

export type NodeCreate = Omit<Node, 'id' | 'latency_ms' | 'last_check' | 'is_online'>
export type NodeUpdate = Partial<NodeCreate>

export interface NodeImportRequest {
  uris: string
  /** Override the parsed node's name when exactly one node parses
   *  (file upload "name from filename" toggle). */
  name_override?: string
}

/**
 * Paginated + filtered Node listing returned by `GET /api/nodes/page`
 * (since v1.3.3). `total` is the row count BEFORE pagination so the UI
 * can render "Showing 51–100 of 1256". Used by the Nodes page; other
 * call sites (reorder, export, NodeCircle) keep using `GET /api/nodes`
 * which returns the unbounded full list.
 */
export interface NodePage {
  items: Node[]
  total: number
  limit: number
  offset: number
}

/** Filter/pagination params for `GET /api/nodes/page`. */
export interface NodePageParams {
  limit?: number          // 0 = no limit (escape hatch for bulk-export)
  offset?: number
  subscription_id?: number
  /** When true: match only nodes with no subscription (`subscription_id IS NULL`). */
  local?: boolean
  protocol?: string
  enabled?: boolean
  online?: boolean
  group?: string
  search?: string
  /** Tiebreaker direction for the `id` column. Default `desc` shows
   *  newest-added Nodes first (natural for subscription imports). */
  direction?: 'asc' | 'desc'
}

export interface NodeImportResponse {
  imported: number
  skipped: number
  nodes: Node[]
  errors: string[]
}

// ── NaiveProxy sidecar ───────────────────────────────────────────────────────

export interface NaiveSidecarStatus {
  exists: boolean
  running: boolean
  status: string
  started_at?: string | null
  restart_count: number
  internal_port?: number | null
}

export interface NaiveSidecarLogs {
  node_id: number
  logs: string
}

// ── Routing ───────────────────────────────────────────────────────────────────

export type RuleType = 'mac' | 'src_ip' | 'dst_ip' | 'domain' | 'port' | 'protocol' | 'geoip' | 'geosite'
export type RuleAction = 'proxy' | 'direct' | 'block' | `node:${number}` | `balancer:${number}`

export interface RoutingRule {
  id: number
  name: string
  enabled: boolean
  rule_type: RuleType
  match_value: string
  action: RuleAction
  order: number
  /**
   * v1.4: per-device-group routing. `null` = global rule (applies to
   * every device — preserves v1.3.x behaviour). A number = rule
   * belongs to the RoutingSet with that id and only applies to
   * devices assigned to that set.
   */
  routing_set_id: number | null
}

/**
 * Create payload — `routing_set_id` is intentionally optional so legacy
 * call-sites (Quick-Add presets, V2Ray import, RuleEditor without
 * per-set context) don't need to know about v1.4 sets. Omitting the
 * field defaults the rule to `null` (global) on the backend, which is
 * the v1.3.x behaviour preserved by the migration.
 */
export type RoutingRuleCreate = Omit<RoutingRule, 'id' | 'routing_set_id'> & {
  routing_set_id?: number | null
}
export type RoutingRuleUpdate = Partial<RoutingRuleCreate>

// ── Routing sets (v1.4) ─────────────────────────────────────────────────────

/**
 * A named group of routing rules applied only to a selected list of
 * devices. See `backend/app/models.py:RoutingSet` and
 * `.claude_temp/DESIGN_routing_sets.md` for the full architecture.
 */
export interface RoutingSet {
  id: number
  name: string
  description: string | null
  order: number
  /**
   * Auto-allocated TCP+UDP TPROXY port (65500..65535). One port
   * serves both protocols via xray dokodemo-door with
   * `network: "tcp,udp"`. Loopback-only, never exposed to LAN.
   */
  tproxy_port: number
  created_at: string
}

export interface RoutingSetCreate {
  name: string
  description?: string | null
  order?: number
}

export interface RoutingSetUpdate {
  name?: string
  description?: string | null
  order?: number
}

/**
 * Surface for `GET /api/routing-sets/capacity`. Frontend uses
 * `available > 0` to enable the "+ New set" button.
 */
export interface RoutingSetCapacity {
  used: number
  maximum: number
  available: number
}

// ── Set-aware routing export / import (native PiTun envelope) ────────────────

/** One portable rule — everything needed to recreate a RoutingRule except
 *  its DB id and set membership (the destination is chosen at import). */
export interface RoutingPortRule {
  name: string
  enabled: boolean
  rule_type: RuleType
  match_value: string
  action: string
  order: number
}

/** One scope inside an export file: global rules, or a named set's rules. */
export interface RoutingExportScope {
  kind: 'global' | 'set'
  set_name?: string
  set_description?: string | null
  rules: RoutingPortRule[]
}

/** The file format written on export / read on import. */
export interface RoutingExportEnvelope {
  format: 'pitun-routing'
  version: 1
  exported_at: string
  scopes: RoutingExportScope[]
}

export interface RoutingImportDestination {
  kind: 'global' | 'set'
  set_id?: number | null
  new_set_name?: string | null
  new_set_description?: string | null
}

export interface RoutingImportConflict {
  key: string
  rule_type: string
  match_value: string
  incoming_action: string
  incoming_name: string
  existing_action: string
  existing_rule_ids: number[]
}

export interface RoutingImportPreviewResult {
  destination_label: string
  destination_exists: boolean
  total_in_file: number
  will_add: number
  identical_skipped: number
  collapsed_duplicates: number
  invalid_skipped: number
  conflicts: RoutingImportConflict[]
}

export interface RoutingImportResolution {
  key: string
  choice: 'keep' | 'replace'
}

export interface RoutingImportCommitResult {
  set_id: number | null
  set_name: string | null
  added: number
  skipped_identical: number
  replaced: number
  skipped_conflicts: number
  invalid_skipped: number
  collapsed_duplicates: number
}

/**
 * Body for `POST /api/routing-sets/devices/bulk` — reassign N devices
 * to a set (or to global with `routing_set_id: null`).
 */
export interface DeviceBulkSetAssign {
  device_ids: number[]
  routing_set_id: number | null
}

export interface BulkRuleCreate {
  rule_type: RuleType
  action: string
  values: string
  enabled?: boolean
}
export interface BulkRuleResult {
  created: number
  rule_ids: number[]
}

export interface ArpDevice {
  ip: string
  mac: string
  hostname?: string
  vendor?: string
  rule_action?: string
  /**
   * v1.4 (read-only here): if the MAC is a managed Device assigned
   * to a RoutingSet, these surface the set's id + name for badge
   * rendering. ARP view does NOT mutate set membership — that's
   * single-sourced from the Devices page. Clicking the badge in UI
   * deep-links there.
   */
  routing_set_id?: number | null
  routing_set_name?: string | null
}

// ── Subscription ──────────────────────────────────────────────────────────────

export interface DecodedLink {
  kind: string
  url: string
  host: string
  name?: string | null
}

export type LinkKeyKind = 'happ_crypt5' | 'happ_rsa' | 'v2raytun' | 'incy' | 'body_aes'

export interface LinkKey {
  id: string
  kind: LinkKeyKind
  name: string
  fingerprint: string
}

export interface LinkKeyCreate {
  kind: LinkKeyKind
  name: string
  value: string
}

export interface LinkKeyList {
  custom: LinkKey[]
  builtin: Record<LinkKeyKind, number>
}

export interface Subscription {
  id: number
  name: string
  url: string
  enabled: boolean
  ua: string
  // Optional override for the User-Agent header. When set, replaces
  // the UA derived from `ua`. Useful for panels with non-standard
  // fingerprint requirements.
  custom_ua?: string
  filter_regex?: string
  auto_update: boolean
  update_interval: number
  // When true, the backend generates a fresh random X-Hwid for each
  // refresh of this subscription. Off by default — most panels
  // device-bind on first HWID and rotating breaks them. Enable when
  // a panel starts HWID-throttling and returns degraded payloads to
  // the stable HWID.
  rotate_hwid?: boolean
  allow_insecure_tls?: boolean
  last_updated?: string
  node_count: number
  last_error?: string
  provider_notice?: string | null
}

export type SubscriptionCreate = Omit<Subscription, 'id' | 'last_updated' | 'node_count' | 'last_error' | 'provider_notice'>
export type SubscriptionUpdate = Partial<SubscriptionCreate>

// ── User-Agent templates ──────────────────────────────────────────────────────

/** The client fingerprint a subscription fetch presents. */
export interface UserAgentTemplate {
  id: number
  /** Stable slug in `Subscription.ua`; renaming re-points its subscriptions. */
  key: string
  name: string
  user_agent: string
  /**
   * Extra request headers merged over the base set. An empty value drops
   * that header instead of sending it blank. Transport-owned names
   * (`User-Agent`, `Host`, …) are rejected by the backend.
   */
  headers: Record<string, string>
  description?: string | null
  /** Set on seeded rows; drives a badge and a louder delete confirmation. */
  builtin: boolean
  /** Lower number = earlier in the dropdown. */
  order: number
  /** How many subscriptions currently reference this template's key. */
  usage_count: number
}

export type UserAgentTemplateCreate = Omit<
  UserAgentTemplate, 'id' | 'builtin' | 'usage_count'
>
export type UserAgentTemplateUpdate = Partial<UserAgentTemplateCreate>

export interface UserAgentTemplateImportResult {
  imported: number
  updated: number
  skipped: number
  errors: string[]
}

// ── System ────────────────────────────────────────────────────────────────────

export type ProxyMode = 'global' | 'rules' | 'bypass'

export interface SystemStatus {
  running: boolean
  pid?: number
  uptime_seconds?: number
  mode: ProxyMode
  active_node_id?: number
  active_node_name?: string
  nftables_active: boolean
  // `version` is the xray binary version; `app_version` is the backend
  // release from `backend/app/config.py:APP_VERSION`. Optional because
  // older backends don't send it — the sidebar hides the line if absent.
  version?: string
  app_version?: string
  // Last xray config validation error (since v1.2.7). Written by
  // `config_gen.write_config()` when `xray run -test` rejects the
  // generated config — typically a routing rule references a
  // geosite/geoip tag absent from the loaded .dat. Empty / undefined
  // means the most recent validation passed.
  last_xray_validation_error?: string | null
}

// Full version snapshot for the VersionPopover / Settings About tab.
// Populated live from `/api/system/versions` — PiTun-owned fields come
// from APP_VERSION, everything else is introspected at request time.
// Every field except `pitun.backend` is optional; the UI renders "—".
export interface SystemVersions {
  pitun: {
    backend: string
    naive_image?: string
  }
  runtime: {
    xray?: string
    python?: string
  }
  third_party: {
    nginx?: string
    socket_proxy?: string
  }
  host: {
    kernel?: string
    os?: string
    docker?: string
    arch?: string
  }
  data: {
    alembic_rev?: string
    geoip_mtime?: string     // ISO timestamp
    geosite_mtime?: string   // ISO timestamp
  }
}

export type SystemSettingsPatch = Partial<SystemSettings> & {
  geo_profile_action?: 'remember' | 'restore'
  expected_geo_version?: string
}

export interface SystemSettings {
  xray_handshake?: number
  xray_conn_idle?: number
  xray_uplink_only?: number
  xray_downlink_only?: number
  xray_tcp_keepalive_idle?: number
  xray_tcp_keepalive_interval?: number
  mode: ProxyMode
  operating_mode?: 'gateway' | 'router'
  lan_interface?: string
  lan_extra_interfaces?: string
  wan_interface?: string
  wan_mode?: string
  wan_vlan_id?: number
  wan_mac_clone?: string
  wan_static_address?: string
  wan_static_gateway?: string
  wan_static_dns?: string
  wan_pppoe_user?: string
  dhcp_enabled?: boolean
  dhcp_pool_start?: string
  dhcp_pool_end?: string
  wifi_enabled?: boolean
  active_node_id?: number
  failover_enabled: boolean
  failover_node_ids: number[]
  tproxy_port_tcp: number
  tproxy_port_udp: number
  socks_port: number
  http_port: number
  dns_port: number
  dns_mode: string
  dns_upstream: string
  dns_upstream_secondary?: string
  dns_fallback?: string
  fakedns_enabled?: boolean
  fakedns_pool?: string
  fakedns_pool_size?: number
  dns_sniffing?: boolean
  bypass_cn_dns?: boolean
  bypass_ru_dns?: boolean
  bypass_private: boolean
  log_level: string
  geoip_url: string
  geosite_url: string
  geoip_mmdb_url?: string
  has_custom_geo_profile?: boolean
  geo_sources_version?: string
  // TUN mode
  inbound_mode: 'tproxy' | 'tun' | 'both'
  tun_address?: string
  tun_mtu?: number
  tun_stack?: string
  tun_auto_route?: boolean
  tun_strict_route?: boolean
  // QUIC blocking
  block_quic?: boolean
  xui_panel_bypass?: boolean
  chain_drift_check?: boolean
  circle_http_probe?: boolean
  // Kill switch + auto restart
  kill_switch?: boolean
  auto_restart_xray?: boolean
  // DNS query logging
  dns_query_log_enabled?: boolean
  // Device routing
  device_routing_mode?: 'all' | 'include_only' | 'exclude_list'
  // Tun extras (backend settings we don't always render)
  tun_address6?: string
  tun_endpoint_nat?: boolean
  tun_sniff?: boolean
  // Network overrides (written from Settings page)
  interface?: string
  gateway_ip?: string
  lan_cidr?: string
  router_ip?: string
  // Health check
  health_interval?: number
  health_timeout?: number
  health_fail_threshold?: number
  health_full_check_interval?: number
  // TLS-ClientHello fragmentation (anti-DPI, client-side)
  xray_fragment_enabled?: boolean
  // Misc
  disable_ipv6?: boolean
  dns_over_tcp?: boolean
  dns_query_log_max?: number
  device_scan_interval?: number
  // LAN proxy auth (since v1.3.0-beta.6) — single (user, pass) pair
  // applied to BOTH explicit SOCKS5 and HTTP inbounds. TPROXY stays
  // passwordless. Plaintext on the wire by design (LAN-intruder
  // threat model — see backend SettingsRead docstring).
  lan_proxy_auth_enabled?: boolean
  lan_proxy_auth_user?: string
  lan_proxy_auth_pass?: string
}


// ── Geo update live progress (since v1.3.0-beta.6) ─────────────────────────
//
// Replaces the static "Download queued" toast with a real progress
// view: per-file stage + bytes counter + per-file error surface. The
// frontend polls `GET /api/geodata/update/progress` ~2 Hz while a
// job is active; `useGeoUpdateProgress(active)` flips that on/off.

export type GeoUpdateStage =
  | 'queued'
  | 'downloading'
  | 'verifying'
  | 'applying'
  | 'done'
  | 'failed'

export interface GeoUpdateFileProgress {
  stage: GeoUpdateStage
  bytes_downloaded: number
  bytes_total?: number | null
  started_at?: number | null
  finished_at?: number | null
  error?: string | null
  source_url?: string | null
}

export interface GeoUpdateProgress {
  job_id: string
  active: boolean
  started_at?: number | null
  finished_at?: number | null
  tag_cache_refreshed: boolean
  // Keys are 'geoip' | 'geosite' | 'mmdb' depending on what was
  // requested in this job.
  files: Record<string, GeoUpdateFileProgress>
  // GeoScheduler
  geo_auto_update?: boolean
  geo_update_interval_days?: number
  geo_update_window_start?: number
  geo_update_window_end?: number
  // IANA timezone (e.g. "Europe/Moscow") for display + scheduling.
  // Default "UTC" when unset.
  timezone?: string
}

// ── V2Ray / xray routing-rule shape (for JSON import) ───────────────────────
//
// The xray routing rule is a tagged union: many optional fields, one (or
// more) of which determines the match semantics. Previously typed as any[];
// this gives us at least structural type-safety at the import boundary so
// the frontend catches missing keys without needing full JSON-schema.
export interface V2RayRule {
  type?: string
  remarks?: string
  domain?: string[]
  ip?: string[]
  port?: string | number
  protocol?: string[]
  source?: string[]
  user?: string[]
  inboundTag?: string[]
  outboundTag?: string
  balancerTag?: string
  network?: string
  attrs?: Record<string, string>
  [k: string]: unknown   // escape hatch for fields we don't model yet
}

export interface V2RayImportRequest {
  rules: V2RayRule[]
  mode: 'as_is' | 'invert'
  clear_existing: boolean
}

export interface V2RayImportResult {
  imported: number
  skipped: number
  rule_ids: number[]
}

// ── GeoData ───────────────────────────────────────────────────────────────────

export interface GeoDataStatus {
  geoip_exists: boolean
  geoip_size?: number
  geoip_mtime?: string
  geosite_exists: boolean
  geosite_size?: number
  geosite_mtime?: string
  mmdb_exists: boolean
  mmdb_size?: number
  mmdb_mtime?: string
}

// ── DNS ───────────────────────────────────────────────────────────────────────

export interface DnsRule {
  id: number
  name: string
  enabled: boolean
  domain_match: string
  dns_server: string
  dns_type: 'plain' | 'doh' | 'dot'
  order: number
}

export type DnsRuleCreate = Omit<DnsRule, 'id'>
export type DnsRuleUpdate = Partial<DnsRuleCreate>

export interface DnsSettings {
  dns_mode: string
  dns_upstream: string
  dns_upstream_secondary?: string
  dns_fallback?: string
  dns_port: number
  fakedns_enabled: boolean
  fakedns_pool: string
  fakedns_pool_size: number
  dns_sniffing: boolean
  bypass_cn_dns: boolean
  bypass_ru_dns: boolean
  ru_dns_doh?: boolean | null
  dns_disable_fallback: boolean
  /** UseIP | UseIPv4 | UseIPv6 — UseIPv4 closes the IPv6 bypass leak. */
  dns_query_strategy?: string
  /** Comma-separated IPv4 fallback resolvers for the box's OWN DNS. */
  host_fallback_dns?: string
  /** "" = follow routing rules, "direct" = bypass proxy, "node-<id>" = via that node. */
  dns_outbound?: string
  dns_failover_pool?: string
}

export interface DnsTestNodeRequest {
  domain: string
  node_id: number
  /** DoH URL or host; backend defaults to the configured upstream. */
  server?: string
}

export interface DnsTestResult {
  resolved_ips: string[]
  latency_ms: number
  server_used: string
  error?: string
}

// ── Health ────────────────────────────────────────────────────────────────────

export interface HealthResult {
  node_id: number
  node_name: string
  is_online: boolean
  latency_ms?: number
  error?: string
}

export interface SpeedTestResult {
  node_id: number
  node_name: string
  download_mbps?: number
  error?: string
}

// ── DNS Query Log ──────────────────────────────────────────────────────────────

export interface DnsQueryLog {
  id: number
  timestamp: string
  domain: string
  resolved_ips: string[]
  server_used: string
  latency_ms?: number
  query_type: string
  cache_hit: boolean
  rule_matched?: string
}

export interface DnsQueryStats {
  total_queries: number
  unique_domains: number
  cache_hit_rate: number
  top_domains: Array<{ domain: string; count: number }>
  queries_last_hour: number
}

// ── Balancer Groups ────────────────────────────────────────────────────────────

export interface BalancerGroup {
  id: number
  name: string
  enabled: boolean
  node_ids: number[]
  strategy: 'leastPing' | 'random'
}
export type BalancerGroupCreate = Omit<BalancerGroup, 'id'>
export type BalancerGroupUpdate = Partial<BalancerGroupCreate>

// ── NodeCircle ───────────────────────────────────────────────────────────────
export interface NodeCircle {
  id: number
  name: string
  enabled: boolean
  node_ids: number[]
  mode: 'sequential' | 'random' | 'best' | 'speed'
  speed_top?: [number, number | null][]
  interval_min: number
  interval_max: number
  // Candidate filters (0 = disabled). max_latency_ms drops slow-RTT
  // candidates; min_speed_mbps drops candidates below the speed floor.
  max_latency_ms: number
  min_speed_mbps: number
  /** Linked Subscription: its refresh keeps this circle's membership in
   *  sync (manual members are preserved). null = managed by hand. */
  subscription_id?: number | null
  /** Every subscription the circle follows (subscription_id is the first). */
  subscription_ids?: number[]
  /** ISO codes whose nodes a linked circle never takes, whatever the subscription serves. */
  excluded_countries?: string[]
  /** Case-insensitive substrings applied only to linked subscription nodes. */
  excluded_name_parts?: string[]
  /** Nodes unticked by hand: remembered so a refresh does not put them back. */
  excluded_node_ids?: number[]
  current_index: number
  last_rotated?: string
  /** Rotate on every scheduled tick, even when the active node is healthy. */
  rotate_when_healthy?: boolean
  /** When the scheduler last looked at the circle, and what it decided. */
  last_checked?: string | null
  last_check_result?: string | null
  current_node_name?: string
}
export type AutoCheckScope = 'all' | 'subscription' | 'group' | 'nodes'

export interface AutoCheck {
  enabled: boolean
  interval_minutes: number
  scope_kind: AutoCheckScope
  // subscription id / group name / JSON "[1,2,3]"; empty for "all".
  scope_value: string
  last_sweep?: string | null
  // Live status from the backend (not stored).
  is_sweeping: boolean
  is_cancelling?: boolean
  sweep_done?: number
  sweep_total?: number
}

export type AutoCheckUpdate = Partial<Pick<AutoCheck, 'enabled' | 'interval_minutes' | 'scope_kind' | 'scope_value'>>

export type NodeCircleCreate = Omit<NodeCircle, 'id' | 'current_index' | 'last_rotated' | 'current_node_name' | 'last_checked' | 'last_check_result' | 'speed_top'>
export type NodeCircleUpdate = Partial<NodeCircleCreate>

// ── Device Management ─────────────────────────────────────────────────────────

export type DeviceRoutingPolicy = 'default' | 'include' | 'exclude'

export interface Device {
  id: number
  mac: string
  ip?: string
  hostname?: string
  name?: string
  vendor?: string
  first_seen: string
  last_seen: string
  is_online: boolean
  /** Fixed address handed out by PiTun's DHCP in router mode (null = none). */
  dhcp_reserved_ip?: string | null
  routing_policy: DeviceRoutingPolicy
  /**
   * v1.4: which RoutingSet this device belongs to. `null` = unassigned
   * (only global rules apply, v1.3.x behaviour).
   */
  routing_set_id: number | null
}

export interface DeviceUpdate {
  /** Fixed DHCP address for router mode. Send "" to clear. */
  dhcp_reserved_ip?: string | null
  name?: string
  routing_policy?: DeviceRoutingPolicy
  // null = unassign (move to global). Omit field entirely to leave alone.
  routing_set_id?: number | null
}

export interface DeviceBulkUpdate {
  device_ids: number[]
  routing_policy: DeviceRoutingPolicy
}

export interface DeviceScanResult {
  discovered: number
  updated: number
  total: number
}

export type ConnectionPeriod = '15m' | '1h' | '24h' | '7d'

export type CheckCause = 'internet' | 'node' | 'burst'

export interface ConnectionMarker {
  ts: number
  previous_id: number
  next_id: number
  reason: 'manual' | 'scheduled' | 'rotation' | 'failover'
  errors: number
  cause?: CheckCause
  failed_checks?: number
}

export interface ConnectionStream {
  state: 'running' | 'stopped' | 'disabled'
  nodes: Record<number, { attempts: number; errors: number[] }>
}

export interface ConnectionLive extends ConnectionStream {
  ts: number
  endpoints?: Record<number, ConnectionStream & { pid: number | null }>
  phase: { node_id: number; state: 'checking' | 'reserve' | 'unchanged' } | null
  last_switch: ConnectionMarker | null
}

export interface ConnectionSeries {
  start: number
  step: number
  until: number
  points: { attempts: number; errors: number }[]
  switches: ConnectionMarker[]
  checks?: { ts: number; node_id: number; cause: CheckCause; failures: number }[]
}

export interface SystemMetric {
  ts: string
  cpu: number
  ram_used: number
  ram_total: number
  disk_used: number
  disk_total: number
  net_sent: number
  net_recv: number
}

// ── Recent Events ────────────────────────────────────────────────────────────
//
// Backend writes ASCII English titles/details — frontend renders icons +
// localized labels via `EVENT_CATEGORY_META` in components/RecentEvents.tsx.
// New categories can be added on the backend without a frontend change;
// unknown categories fall back to a generic icon + the raw category code.

export type EventSeverity = 'info' | 'warning' | 'error'

export interface Event {
  id: number
  timestamp: string
  category: string
  severity: EventSeverity
  title: string
  details?: string
  entity_id?: number
}

// ── Server (managed VPS instances) ───────────────────────────────────────────
//
// SSH-reachable machine the user manages from PiTun. Phase 1 stores the
// connection info + pings via /api/servers/:id/test; Phase 2 will add
// scripted deploy ("install naive on this server"). The credentials are
// write-only at the API: GET responses include `has_password` etc rather
// than the secrets themselves, so we never see them in DevTools.

export type ServerAuthType = 'password' | 'key'
export type ServerStatus = 'online' | 'offline' | 'unknown'

export interface Server {
  id: number
  name: string
  description?: string | null
  host: string
  port: number
  user: string
  auth_type: ServerAuthType
  has_password: boolean
  has_private_key: boolean
  has_passphrase: boolean
  status: ServerStatus
  last_check?: string | null
  last_check_error?: string | null
  latency_ms?: number | null
  created_at?: string | null
  updated_at?: string | null
}

// On create the secret fields are sent as plain strings. Empty string is
// treated as "no value" by the backend.
export interface ServerCreate {
  name: string
  description?: string | null
  host: string
  port?: number
  user?: string
  auth_type?: ServerAuthType
  password?: string
  private_key?: string
  passphrase?: string
}

// PATCH semantics for secret fields:
//   field absent       — unchanged
//   field === ''       — unchanged (form submitted blank input by mistake)
//   field === null     — cleared
//   field with value   — replaced
export interface ServerUpdate {
  name?: string
  description?: string | null
  host?: string
  port?: number
  user?: string
  auth_type?: ServerAuthType
  password?: string | null
  private_key?: string | null
  passphrase?: string | null
}

export interface ServerTestResult {
  server_id: number
  ok: boolean
  latency_ms?: number | null
  error?: string | null
  remote_info?: string | null
}

export interface ServerTestAllResult {
  results: ServerTestResult[]
}

export interface ServerChainPresence {
  server_id: number
  local_chains: number
  own_marked_inbounds?: number | null
  foreign_marked_inbounds?: number | null
  legacy_chain_inbounds?: number | null
  error?: string | null
}

// ── Server deployments ──────────────────────────────────────────────────────
//
// A persistent record of "what credentials did the user pick last time
// they generated an install script for this server, for this protocol".
// Lets the modal pre-fill on re-open and powers "Create node from this
// deployment".

export type ServerDeploymentProtocol = 'naive' | 'wireguard' | 'xui'

export type ServerDeploymentStatus = 'configured' | 'deployed' | 'failed'

export interface NaiveDeploymentConfig {
  domain?: string
  email?: string
  naive_user?: string
  naive_pass?: string
  /** Decoy-site template id from `GET /api/templates`. When set,
   * the install script either curls a single-file template into
   * `/var/www/html/index.html` or git-clones a multi-file repo,
   * depending on the template's `kind`. Unset = script default
   * (currently `pacman` git repo). Since v1.3.0-beta.6. */
  template_id?: string
  /** Provision a hardened php-fpm jail on the VPS so dynamic
   * decoys (fake-2FA, fake login, etc.) can roundtrip POSTs and
   * survive view-source / DevTools inspection. Picking a template
   * with `requires_php=true` auto-enables this regardless of the
   * checkbox. Since v1.3.0-beta.6. */
  install_php?: boolean
  /** Move SSH listener to this port at install time. Empty / 22 =
   * leave sshd alone (script no-op). On successful deploy the
   * backend persists the value to `Server.port` so subsequent
   * SSH calls (uninstall, future redeploys) use the new port.
   * Since v1.3.0-beta.7. */
  ssh_port?: number
}


// ── Decoy-site templates (since v1.3.0-beta.6) ─────────────────────────────
//
// Curated gallery the user picks from in the Naive install forms.
// Backend resolves the id to the right env var (TEMPLATE_HTML_URL or
// DECOY_REPO) when generating the install script. See
// `backend/app/core/templates.py` for the source of truth.

export type DecoyTemplateKind = 'single_html' | 'single_php' | 'git_repo' | 'custom'

export interface DecoyTemplate {
  id: string
  label: string
  description: string
  kind: DecoyTemplateKind
  // True when the template ships server-side PHP. The picker shows a
  // "needs PHP" badge and the deploy form auto-enables INSTALL_PHP on
  // selection. Backend forces it on at deploy time regardless, so the
  // checkbox is purely informational.
  requires_php: boolean
  // Populated only when `kind === 'custom'` — used by the picker
  // to render delete buttons and a tooltip with the original
  // filename + upload date.
  custom_byte_size?: number
  custom_filename?: string | null
  custom_created_at?: string | null
}

/** WireGuard server-level state, persisted in `ServerDeployment.config_json`.
 * Per-peer state lives in `DeploymentClient` rows. */
export interface WireGuardDeploymentConfig {
  server_port?: number          // default 51820
  wg_network_4?: string         // default "10.66.66.0/24"
  wg_network_6?: string         // default "fd42:42:42::/64"
  dns_1?: string                // default "1.1.1.1"
  dns_2?: string                // default "1.0.0.1"
  allowed_ips?: string          // default "0.0.0.0/0,::/0"
  // For the deploy request only (not stored on the server-level row):
  client_name?: string          // first client to create on install
  server_pub_ip?: string        // autodetected on the VPS if absent
  /** Move SSH listener to this port at install time. Same semantics as
   * `NaiveDeploymentConfig.ssh_port`. Since v1.3.0-beta.7. */
  ssh_port?: number
  /** Route peer egress through an upstream SOCKS5 proxy (sing-box on the VPS). */
  outbound_socks?: OutboundSocksConfig
}

export interface OutboundSocksConfig {
  host: string
  port: number
  username?: string
  password?: string
  /** Proxy supports UDP ASSOCIATE — otherwise UDP is blocked server-side. */
  udp?: boolean
}

export interface WireGuardOutboundSocksState {
  enabled: boolean
  socks?: OutboundSocksConfig | null
}

export interface HttpsCertReissueResult {
  ok: boolean
  output: string
  nginx_reloaded: boolean
}

// ── Proxy endpoints (extra SOCKS5 flows) ────────────────────────────────────

export type ProxyEndpointMode = 'global' | 'routing_set'

export interface ProxyEndpoint {
  id: number
  name: string
  enabled: boolean
  socks_port: number
  mode: ProxyEndpointMode
  node_id?: number | null
  balancer_id?: number | null
  routing_set_id?: number | null
  order: number
  created_at?: string | null
  running: boolean
  pid?: number | null
  uptime?: number | null
  last_error?: string | null
  node_name?: string | null
  balancer_name?: string | null
  routing_set_name?: string | null
}

export interface ProxyEndpointCreate {
  name: string
  enabled?: boolean
  socks_port?: number   // 0/omitted = auto-allocate from 1081+
  mode?: ProxyEndpointMode
  node_id?: number | null
  balancer_id?: number | null
  routing_set_id?: number | null
}

export type ProxyEndpointUpdate = Partial<ProxyEndpointCreate>

// ── x-ui-pro / 3x-ui panel deploy + management (since v1.3.0-beta.7) ────────

export interface XuiDeploymentConfig {
  /** Empty / unset → bare upstream 3x-ui at the pinned version (no
   *  nginx, no Let's Encrypt, panel on self-signed cert; for Reality-
   *  only setups). Set → full x-ui-pro stack with nginx fakesite +
   *  Let's Encrypt cert at the apex domain. */
  domain?: string
  /** Let's Encrypt registration email (only meaningful when `domain`
   *  is set). Defaults to `admin@<domain>` server-side. */
  email?: string
  /** Move SSH listener to this port. Same semantics as the naive/wg
   *  fields. */
  ssh_port?: number
}

/** Decoded `xui://...` URI from the install script — used both at
 *  deploy-finalize and as the wire shape for `POST /api/xui/servers/
 *  import` when manually re-attaching a panel. */
export interface XuiServer {
  id: number
  server_id: number
  server_name: string
  server_host: string
  panel_port: number
  panel_basepath: string         // starts with `/`, no trailing `/`
  panel_user: string             // panel_pass is write-only via API
  domain?: string | null
  mode: 'bare' | 'xui-pro'
  last_check?: string | null
  last_check_error?: string | null
  created_at: string
  updated_at: string
}

/** One row of `GET /api/xui/servers/{id}/ports`. `listeners` / `ufw`
 *  are null when the SSH layer couldn't run (panel-only verdict). */
export interface XuiPortStatus {
  port: number
  status: 'free' | 'taken' | 'reserved'
  reason?: string | null
  inbounds: Array<{
    id: number
    remark: string
    protocol: string
    enabled: boolean
    known_here: boolean
  }>
  listeners?: string[] | null
  ufw?: 'allow' | 'closed' | 'inactive' | 'absent' | 'unknown' | null
}

export interface ProcessRow {
  name: string
  kind: 'process' | 'container' | 'service'
  cpu_percent: number | null
  mem_mb: number | null
  mem_limit_mb: number | null
  note: string
}

export interface ProcessesResponse {
  processes: ProcessRow[]
  host: { mem_total_mb: number; cpu_count: number }
  docker_error: string | null
}

export interface LimitPair { mem_mb: number | null; cpus: number | null }

export interface ResourceLimits {
  backend: LimitPair
  frontend: LimitPair
  nginx: LimitPair
  naive: LimitPair
  xray_mem_mb: number | null
}

export interface ResourceLimitsResponse {
  limits: ResourceLimits
  effective: Record<string, Array<{ container: string; mem_mb: number | null; cpus: number | null }>>
  docker_error: string | null
  host: { mem_mb: number; cpus: number }
  targets: Record<string, { label: string; min_mb: number }>
  xray_min_mb: number
}

export interface ResourceLimitsSaved {
  limits: ResourceLimits
  results: Array<{ target: string; container: string; ok: boolean; error: string | null }>
  docker_error: string | null
  xray_restart_needed: boolean
}

export interface DomainStatRow {
  domain: string
  hits: number
  first_seen: string
  last_seen: string
  ips: string[]
  node_ids: number[]
  subscribed: boolean
  ignored: boolean
}

export type DomainFilter = { domain: string; mode: 'hide' | 'ignore' | 'show' }

export interface DomainStatsConfig {
  exclude_nodes: boolean
  overrides: Record<string, 'hide' | 'ignore'>
  enabled: boolean
  retention_days: number
  max_rows: number
}

export interface DomainStatsSummary {
  rows: number
  total_hits: number
  approx_bytes: number
  oldest: string | null
  newest: string | null
  pending: number
  dropped: number
}

export interface DomainStatsPage {
  filters: {
    hidden_rows: number
    hidden_hits: number
    subscription_rows: number
    manual_rows: number
    node_hits: number
  }
  items: DomainStatRow[]
  total: number
  summary: DomainStatsSummary
  config: DomainStatsConfig
  log_level_ok: boolean
}

export interface DomainStatsQuery {
  hidden?: boolean
  exact?: boolean
  q?: string
  sort?: 'hits' | 'last_seen' | 'first_seen' | 'domain'
  order?: 'asc' | 'desc'
  min_hits?: number
  since_days?: number
  limit?: number
  offset?: number
}

export interface DestinationQuery {
  scope: string
  device: string
  route: string
  q: string
  hours: '24' | '168'
  sort: 'attempts' | 'errors' | 'last_seen'
  offset: number
  limit: number
}

export interface DestinationCounts {
  attempts: number
  errors: number
  last_seen: number
}

export interface DestinationRow extends DestinationCounts {
  host: string
  is_ip: boolean
  paths: (DestinationCounts & { route: string; network: 'tcp' | 'udp'; port: number; device: string })[]
}

export interface DestinationDevice {
  id?: number
  name?: string
  hostname?: string | null
  mac?: string
  ip?: string | null
  attempts?: number
}

export interface DestinationPage {
  enabled: boolean
  by_device: boolean
  devices: Record<string, DestinationDevice>
  log_level_ok: boolean
  degraded: boolean
  dropped: number
  max_rows: number
  interval: number
  at: number
  total: number
  attempts: number
  errors: number
  scopes: Record<string, string>
  routes: { tag: string; name: string; attempts: number }[]
  items: DestinationRow[]
}

export interface DomainRuleBody {
  destination?: string
  hidden?: boolean
  domains?: string[]
  query?: string
  min_hits?: number
  since_days?: number
  use: 'domains' | 'ips'
  use_parent?: boolean
  mode: 'new' | 'append'
  rule_id?: number
  name?: string
  action?: string
  routing_set_id?: number | null
}

export interface TrafficRoute {
  tag: string
  uplink: number
  downlink: number
  node: {
    id: number
    host: string
    port: number
    protocol: string
    country: string | null
    exit_ip: string | null
    exit_checked_at: string | null
  } | null
  hour: { attempts: number; errors: number } | null
}

export interface TrafficPeer {
  ip: string
  port: number
  count: number
  matches: { id: number; host: string; source: 'ip' | 'dns'; hidden: boolean }[]
}

export interface TrafficSnapshot {
  at: string
  uptime: number | null
  active_node_id: number | null
  routes: TrafficRoute[]
  peers: TrafficPeer[] | null
  sockets: number | null
  pairs: number | null
}

export interface DomainRuleResult {
  mode: 'new' | 'append'
  rule_id: number
  added: number
  already_present: number
}

export interface XuiXrayVersion {
  version: string
  tag: string
  newer: boolean
  current: boolean
  blocked: string | null
}

export interface XuiXrayInfo {
  panel_version: string | null
  xray_version: string | null
  xray_state: string | null
  xray_error: string | null
  versions: XuiXrayVersion[]
}

export interface XuiXrayUpdateResult {
  ok: boolean
  changed: boolean
  xray_version: string | null
  previous_version?: string | null
  state?: string | null
  message: string
}

export interface XuiPanelUpdateInfo {
  supported: boolean
  channel: string | null
  current: string | null
  latest: string | null
  update_available: boolean
  reason?: string
}

export interface XuiPanelUpdateResult {
  ok: boolean
  changed: boolean
  previous_version: string | null
  panel_version: string | null
  backup: string | null
  state?: string
  message: string
}

export interface XuiPortCheck {
  xui_server_id: number
  panel_error?: string | null
  ssh_error?: string | null
  ports: XuiPortStatus[]
}

/** Live inbound shape as returned by `GET /api/xui/servers/{id}/
 *  inbounds`. The panel's own structure — fields we DON'T touch from
 *  PiTun are passed through as `any` so future protocol additions
 *  don't break the frontend. */
export interface XuiInbound {
  id: number
  remark: string
  port: number
  protocol: string               // vless | trojan | shadowsocks | socks
  enable: boolean
  expiryTime?: number
  listen?: string
  settings: string               // JSON-in-JSON — panel's quirk
  streamSettings: string         // JSON-in-JSON
  sniffing: string               // JSON-in-JSON
  tag?: string
  up?: number
  down?: number
  total?: number
  // Parsed clientStats from /list (panel adds it for some endpoints).
  clientStats?: Array<{ email: string; total?: number; up?: number; down?: number }>
  // Backend-attached map of `{client_uuid_or_email: node_id}` for
  // clients PiTun has already exported as routable Nodes. Lets the
  // UI render an "→ Node #N" badge without a separate round-trip.
  _pitun_exports?: Record<string, number>
}

/** PiTun-managed XuiClient row — returned by `POST .../clients` and
 *  by the future `/sync` reconcile endpoint. */
export interface XuiClient {
  id: number
  xui_server_id: number
  inbound_remote_id: number
  client_uuid: string
  label: string                  // pi-XXXXXXXX format
  inbound_protocol: string
  inbound_port: number
  inbound_remark: string
  config: Record<string, unknown>  // full client object (uuid/flow/password/...)
  exported_node_id?: number | null
}

/** One inbound preset surface as `GET /api/xui/presets` returns it. */
export interface InboundPresetField {
  name: string
  label: string
  type: 'string' | 'int' | 'domain' | 'sni' | 'select'
  required: boolean
  default?: string | null
  help: string
  choices?: string[] | null
  placeholder: string
  // Runtime-resolved default. Currently the only supported value is
  // "panel_domain" — frontend pre-fills the input from the selected
  // XuiServer's `domain` attribute when the user picks the preset.
  default_from?: string | null
}

export interface InboundPreset {
  id: string
  label: string
  description: string
  needs_domain: boolean
  supports_reality: boolean
  protocol: 'vless' | 'trojan' | 'socks'
  fields: InboundPresetField[]
}

// ── Chains (since v1.3.0-beta.7) ────────────────────────────────────────────

export type ChainStatus = 'pending' | 'deployed' | 'degraded' | 'failed'

export interface ChainChannelRead {
  id: number
  chain_id: number
  name: string
  order: number
  exit_inbound_remote_id: number
  relay_inbound_remote_id: number
  exit_port: number
  relay_port: number
  exit_xhttp_path: string
  client_sni: string
  relay_inbound_remark: string
  exit_inbound_remark: string
  // Reality public material — for rendering VLESS URLs in the UI.
  exit_pbk: string
  exit_sid: string
  relay_pbk: string
  relay_sid: string
}

export interface ChainRead {
  id: number
  name: string
  exit_xui_server_id: number
  relay_xui_server_id: number
  exit_sni: string
  status: ChainStatus
  last_error?: string | null
  last_synced_at?: string | null
  created_at: string
  updated_at: string
  channels: ChainChannelRead[]
  relay_host: string
  exit_host: string
}

export interface ChainClientChannelRead {
  id: number
  channel_id: number
  channel_name: string
  client_uuid: string
  exported_node_id?: number | null
  /** Ready-to-paste VLESS URL the user pastes into their client. */
  vless_uri: string
}

export interface ChainClientRead {
  id: number
  chain_id: number
  label: string
  created_at: string
  channels: ChainClientChannelRead[]
}

/** Wire shape for POST /api/xui/chains. */
export interface ChainCreateChannelInput {
  name: string                  // alnum + `-` + `_`, max 64
  client_sni: string            // operator-chosen masquerade target
  exit_port?: number            // 0/undef = auto-pick
  relay_port?: number           // 0/undef = auto-pick
  exit_xhttp_path?: string      // empty = `/api/v1/<name>`
  relay_remark?: string         // empty = `<name.upper()>` (server-side suggests `VPN-<name>`-style; UI may override)
  exit_remark?: string          // empty = `<name.upper()>-Exit`
}

export type DeploymentConfig = NaiveDeploymentConfig | WireGuardDeploymentConfig | XuiDeploymentConfig

export interface ServerDeployment {
  id: number
  server_id: number
  protocol: ServerDeploymentProtocol
  config: DeploymentConfig
  status: ServerDeploymentStatus
  last_node_id?: number | null   // single-tunnel protocols only (naive)
  created_at?: string | null
  updated_at?: string | null
}

export interface ServerDeploymentUpsert {
  protocol: ServerDeploymentProtocol
  config: DeploymentConfig
}


// ── Multi-client protocols (WireGuard, since v1.3.0-beta.4) ─────────────────
//
// A DeploymentClient is one peer config on a server-side WG deployment.
// Sits between ServerDeployment and Node:
//   * Server adds peers (via "Add client" UI) → DeploymentClient rows
//   * Sync re-lists from the server, importing new peers + flagging
//     server-side-deleted ones as 'orphan'
//   * "Export to Node" creates a Node from this row's conf, linking
//     Node.from_deployment_client_id back here.

export type DeploymentClientStatus = 'available' | 'exported' | 'orphan'

/** Public read shape — does NOT include private key or PSK. */
export interface DeploymentClient {
  id: number
  deployment_id: number
  name: string
  wg_public_key?: string | null
  wg_endpoint?: string | null         // "host:port"
  wg_local_address?: string | null    // "10.66.66.2/24,fd42:...:2/64"
  wg_mtu: number
  dns_servers?: string | null         // "1.1.1.1,1.0.0.1"
  allowed_ips?: string | null         // "0.0.0.0/0,::/0"
  status: DeploymentClientStatus
  exported_node_ids: number[]
  created_at?: string | null
  last_synced_at?: string | null
}

export interface DeploymentClientList {
  clients: DeploymentClient[]
}

/** Full WG conf with private key — fetched on demand for download / QR. */
export interface DeploymentClientConf {
  name: string
  wg_conf: string
}

export interface DeploymentClientCreate {
  name: string
}

export interface DeploymentClientSyncResult {
  added: string[]
  unchanged: string[]
  orphaned: string[]
}

export interface ExportClientToNodeRequest {
  node_name?: string
  enabled?: boolean
  /** Bypass the idempotency check and create a duplicate Node even if
   * one already exists for this DeploymentClient. Default false —
   * repeat-clicking "Export to Node" returns the existing Node. */
  force?: boolean
}


// ── Server-tasks (Jobs) ─────────────────────────────────────────────────────
//
// Async job tracking for SSH-driven proxy deploys (since v1.3.0-beta.1).
// `POST /servers/{id}/deploy` no longer blocks for the duration of the
// install — it returns 202 + `DeployJobAccepted` immediately and the
// frontend follows progress via the `/server-tasks` API + WS stream.

export type JobKind = 'deploy'  // future: 'subscription_refresh' etc.
export type JobStatus = 'running' | 'succeeded' | 'failed' | 'cancelled'

/** 202 response shape for `POST /servers/{id}/deploy`. */
export interface DeployJobAccepted {
  job_id: string
  server_id: number
  protocol: ServerDeploymentProtocol
}

/** Result payload stored in `Job.result_json` for deploy jobs. The
 * `status` here is the *deploy outcome* (deployed / deployed_no_uri /
 * failed), distinct from the *job status* (succeeded / failed / cancelled
 * — the wrapper around the runner). On runner-level success, the job
 * status is `succeeded` and the deploy outcome lives in `result.status`. */
export interface DeployJobResult {
  deployment_id: number
  /** Set on single-tunnel deploys (naive). Null on multi-client (WG). */
  node_id: number | null
  /** Set on multi-client deploys (WG) — the freshly-created
   * DeploymentClient row's id. Null on single-tunnel (naive). Frontend
   * uses one or the other to render the post-deploy success affordance. */
  client_id: number | null
  status: 'deployed' | 'deployed_no_uri' | 'failed'
  exit_code: number
  duration_sec: number
  parsed_uri: string | null
  error: string | null
  connect_latency_ms: number | null
}

/** Lightweight projection used by the list endpoint. */
export interface JobSummary {
  id: string
  kind: JobKind
  target_id: number | null
  target_name: string | null
  protocol: string | null
  status: JobStatus
  started_at: string
  finished_at: string | null
  error: string | null
  result: DeployJobResult | Record<string, unknown> | null
}

/** Full row returned by `GET /server-tasks/{id}`. Includes log_tail (post-
 * finalize log snapshot) and config (echo of the start request). */
export interface JobRead extends JobSummary {
  log_tail: string | null
  config: Record<string, unknown> | null
}

export interface JobListResponse {
  jobs: JobSummary[]
}

/** Wire format of WS frames on `/server-tasks/{id}/stream`. */
export type JobStreamFrame =
  | { event: 'log'; kind: 'stdout' | 'stderr'; line: string }
  | { event: 'done'; status: JobStatus | 'unknown' }
