import { QueryClient, type Query } from '@tanstack/react-query'

// Local lists can change through another page, browser or a background job.
// Keep cached rows on screen. Only the first subscriber needs to revalidate:
// a page of NodeCards can subscribe to servers and subscriptions dozens of times.
const liveLists = new Set([
  'nodes', 'devices', 'subscriptions', 'balancers', 'nodecircles',
  'routing', 'routing-sets', 'endpoints', 'server-tasks', 'geodata',
])

function refreshOnMount(query: Query) {
  const [scope, detail] = query.queryKey
  // Leave explicit probes and the existing telemetry timers alone.
  if (scope === 'diagnostics' || scope === 'wan-diagnose' || scope === 'domain-stats' ||
      (scope === 'system' && (detail === 'stats' || detail === 'metrics' || detail === 'versions')) ||
      (scope === 'xui' && detail === 'ports')) return false

  const live = (liveLists.has(String(scope)) && !(scope === 'nodes' && (typeof detail === 'number' || detail === 'active'))) ||
    (scope === 'servers' && detail === undefined) ||
    (scope === 'xui' && (detail === 'servers' || detail === 'chains')) ||
    (scope === 'dns' && detail === 'rules')

  // Remote panel reads and forms respect staleTime. Explicit invalidation
  // makes a cached read stale immediately, even while its page is closed.
  if (!live) return true
  return query.getObserversCount() <= 1 ? 'always' : false
}

export function createPanelQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 2,
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        refetchOnWindowFocus: false,
        refetchOnMount: refreshOnMount,
      },
    },
  })
}

/** A read started before an export must not win a race against the new list.
 * Inactive pages are marked stale without fetching every cached filter. */
export async function invalidateNodes(client: QueryClient) {
  const filter = { queryKey: ['nodes'] }
  await client.cancelQueries(filter)
  await client.invalidateQueries(filter)
}
