import { useEffect } from 'react'
import { skipToken, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { subsApi } from '@/api/client'
import { invalidateNodes } from '@/lib/panelQueries'

type Pending = Record<number, { before: string | null; deadline: number }>
const pendingKey = ['subscription-refreshes']

export function trackSubscription(client: QueryClient, id: number, before: string | null) {
  client.setQueryData<Pending>(pendingKey, current => ({
    ...current, [id]: { before, deadline: Date.now() + 120_000 },
  }))
}

export function usePendingSubscriptions(): Pending {
  return useQuery<Pending>({ queryKey: pendingKey, queryFn: skipToken, initialData: {} }).data ?? {}
}

// A refresh returns 202. Keep one list observer across route changes until
// the accepted jobs finish, instead of polling once for each subscription.
export function SubscriptionRefreshTracker() {
  const pending = usePendingSubscriptions()
  return Object.keys(pending).length ? <WatchUpdates pending={pending} /> : null
}

function WatchUpdates({ pending }: { pending: Pending }) {
  const client = useQueryClient()
  const { data, dataUpdatedAt, errorUpdatedAt } = useQuery({
    queryKey: ['subscriptions'], queryFn: () => subsApi.list(), refetchInterval: 2000, retry: false,
  })
  useEffect(() => {
    const done = Object.keys(pending).map(Number).filter(id => {
      const job = pending[id]
      if (Date.now() >= job.deadline) return true
      if (!data) return false
      const row = data.find(sub => sub.id === id)
      return !row || (row.last_updated ?? null) !== job.before
    })
    if (!done.length) return
    client.setQueryData<Pending>(pendingKey, current => {
      const next = { ...current }
      for (const id of done) if (next[id] === pending[id]) delete next[id]
      return next
    })
    void invalidateNodes(client)
    void client.invalidateQueries({ queryKey: ['nodecircles'] })
  }, [client, data, dataUpdatedAt, errorUpdatedAt, pending])
  return null
}
