import { useState } from 'react'
import * as React from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  Cloud, Plus, Pencil, Trash2, Activity, ActivitySquare,
  Clock, Wifi, WifiOff,
  HelpCircle, Shield, Network,
  Sparkles, Link2,
  FileDown, FileUp,
  Rocket, ListChecks, Users, Trash,
  Layers,
} from 'lucide-react'

import { serversApi } from '@/api/client'
import { ServerForm } from '@/components/ServerForm'
import { useConfirm, useNotice } from '@/components/ConfirmModal'
import { DeployModal } from '@/components/DeployModal'
import { ManageClientsModal } from '@/components/ManageClientsModal'
import { UninstallModal } from '@/components/UninstallModal'
import { DirectToggle } from '@/components/DirectToggle'
import {
  useServers,
  useCreateServer,
  useUpdateServer,
  useDeleteServer,
  useTestServer,
  useTestAllServers,
  useDeployments,
  useCreateNodeFromDeployment,
  useDeploymentClients,
} from '@/hooks/useServers'
import { useT } from '@/hooks/useT'
import { AskAssistant } from '@/components/AskAssistant'
import type { Server, ServerCreate, ServerUpdate, ServerDeployment, ServerDeploymentProtocol } from '@/types'

export function Servers() {
  const t = useT()
  const confirm = useConfirm()

  const { data: servers = [], isLoading } = useServers()
  const createServer = useCreateServer()
  const updateServer = useUpdateServer()
  const deleteServer = useDeleteServer()
  const testServer = useTestServer()
  const testAll = useTestAllServers()

  // Page-level "Direct connection" — governs every server op launched
  // from this page (test, test-all, deploy, uninstall, WG clients).
  // Off = through the active node (default); on = SO_MARK bypass, for
  // reaching a box while the active node is down.
  const [direct, setDirect] = useState(false)

  const [showForm, setShowForm] = useState(false)
  const [editing, setEditing] = useState<Server | null>(null)
  const [deployTarget, setDeployTarget] = useState<Server | null>(null)
  // Manage WireGuard clients (since v1.3.0-beta.4) — only available on
  // servers that have a WG ServerDeployment row.
  const [clientsTarget, setClientsTarget] = useState<Server | null>(null)
  // Uninstall modal (since v1.3.0-beta.6) — wipes server-side state
  // for one protocol. Tracks both target server AND protocol because
  // a server can have multiple deployments and the user must be
  // explicit about which one to nuke.
  const [uninstallTarget, setUninstallTarget] = useState<{
    server: Server; protocol: ServerDeploymentProtocol
  } | null>(null)

  const openAdd = () => {
    setEditing(null)
    setShowForm(true)
  }

  const openEdit = (s: Server) => {
    setEditing(s)
    setShowForm(true)
  }

  const closeForm = () => {
    setShowForm(false)
    setEditing(null)
  }

  const handleSubmit = async (data: ServerCreate | ServerUpdate) => {
    if (editing) {
      await updateServer.mutateAsync({ id: editing.id, data })
    } else {
      await createServer.mutateAsync(data as ServerCreate)
    }
  }

  const handleDelete = async (s: Server) => {
    const ok = await confirm({
      title: t('Delete server?', 'Удалить сервер?'),
      body: t(
        `"${s.name}" will be removed from PiTun. Linked nodes will lose their server reference but will keep working.`,
        `"${s.name}" будет удалён из PiTun. Привязанные ноды потеряют ссылку на сервер, но продолжат работать.`,
      ),
      confirmLabel: t('Delete', 'Удалить'),
      danger: true,
    })
    if (ok) deleteServer.mutate(s.id)
  }

  return (
    <div className="p-4 md:p-6 max-lg:flex max-lg:flex-col">
      <header className="mb-5 flex flex-wrap items-center gap-3">
        <Cloud className="h-6 w-6 text-brand-400" />
        <h1 className="text-2xl font-semibold text-gray-100">
          {t('Servers', 'Серверы')}
        </h1>
        <p className="text-sm text-gray-500 hidden md:block">
          {t(
            'Manage VPS connections and install services over SSH',
            'Управление VPS и установка сервисов по SSH',
          )}
        </p>
        <div className="ml-auto flex gap-2 flex-wrap">
          {/* Server-tasks history — async deploy log, accessible only
              from this page (per the v1.3.0 design — not in the main
              sidebar). Show the link once the user has registered
              at least one server, otherwise it's just noise. */}
          {servers.length > 0 && (
            <Link
              to="/server-tasks"
              className="rounded-lg border border-gray-700 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800 transition-colors flex items-center gap-1.5"
              title={t('Recent install / deploy jobs', 'Недавние задачи установки / деплоя')}
            >
              <ListChecks className="h-4 w-4" />
              {t('Tasks', 'Задачи')}
            </Link>
          )}
          {servers.length > 0 && (
            <DirectToggle checked={direct} onChange={setDirect} className="px-1" />
          )}
          <button
            onClick={() => testAll.mutate(direct)}
            disabled={testAll.isPending || servers.length === 0}
            className="rounded-lg border border-gray-700 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800 disabled:opacity-50 transition-colors flex items-center gap-1.5"
            title={t('Test SSH connection on every server', 'Проверить SSH-соединение со всеми серверами')}
          >
            <ActivitySquare className="h-4 w-4" />
            {testAll.isPending ? t('Pinging…', 'Проверка…') : t('Test all', 'Проверить все')}
          </button>
          <ServersJsonIO />
          <button
            onClick={openAdd}
            className="rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-500 transition-colors flex items-center gap-1.5"
          >
            <Plus className="h-4 w-4" />
            {t('Add server', 'Добавить')}
          </button>
        </div>
      </header>

      <ConnectionGuide />

      {/* Empty state */}
      {!isLoading && servers.length === 0 && (
        <div className="rounded-2xl border border-dashed border-gray-800 bg-gray-900/30 p-10 text-center">
          <Cloud className="h-10 w-10 text-gray-600 mx-auto mb-3" />
          <h2 className="text-lg font-medium text-gray-300">
            {t('No servers yet', 'Серверов пока нет')}
          </h2>
          <p className="mt-1 text-sm text-gray-500 max-w-md mx-auto">
            {t(
              'Enter the server address and SSH credentials. Adding a server does not start an installation.',
              'Укажите адрес сервера и данные для входа по SSH. При добавлении сервера установка не запускается.',
            )}
          </p>
          <button
            onClick={openAdd}
            className="mt-4 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-500 inline-flex items-center gap-2"
          >
            <Plus className="h-4 w-4" />
            {t('Add the first server', 'Добавить первый сервер')}
          </button>
        </div>
      )}

      {/* Stack each row on narrow screens so the installer stays in view. */}
      {servers.length > 0 && (
        <div className="rounded-2xl border border-gray-800 bg-gray-900/30 overflow-x-auto">
          <table className="w-full text-sm max-xl:block">
            <thead className="text-xs uppercase tracking-wider text-gray-500 bg-gray-900/60 max-xl:sr-only">
              <tr>
                <th className="px-4 py-3 text-left">{t('Status', 'Статус')}</th>
                <th className="px-4 py-3 text-left">{t('Name', 'Название')}</th>
                <th className="px-4 py-3 text-left">{t('Address', 'Адрес')}</th>
                <th className="px-4 py-3 text-left">{t('Auth', 'Авторизация')}</th>
                <th className="px-4 py-3 text-left">{t('Last check', 'Последняя проверка')}</th>
                <th className="px-4 py-3"></th>
              </tr>
            </thead>
            <tbody className="max-xl:block">
              {servers.map((s) => (
                <ServerRow
                  key={s.id}
                  server={s}
                  testing={testServer.isPending && testServer.variables?.id === s.id}
                  onTest={() => testServer.mutate({ id: s.id, direct })}
                  onEdit={() => openEdit(s)}
                  onDelete={() => handleDelete(s)}
                  onDeploy={() => setDeployTarget(s)}
                  onManageClients={() => setClientsTarget(s)}
                  onUninstall={(protocol) => setUninstallTarget({ server: s, protocol })}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {showForm && (
        <ServerForm
          initial={editing}
          onClose={closeForm}
          onSubmit={handleSubmit}
        />
      )}

      {deployTarget && (
        <DeployModal
          server={deployTarget}
          initialDirect={direct}
          onClose={() => setDeployTarget(null)}
        />
      )}

      {clientsTarget && (
        <ManageClientsModal
          server={clientsTarget}
          direct={direct}
          onClose={() => setClientsTarget(null)}
        />
      )}

      {uninstallTarget && (
        <UninstallModal
          server={uninstallTarget.server}
          protocol={uninstallTarget.protocol}
          direct={direct}
          onClose={() => setUninstallTarget(null)}
          onRedeploy={() => {
            // After successful uninstall, jump straight into deploy
            // for the same server — typical "wipe → reinstall fresh"
            // flow during template / config testing.
            setDeployTarget(uninstallTarget.server)
            setUninstallTarget(null)
          }}
        />
      )}
    </div>
  )
}

function ConnectionGuide() {
  const t = useT()
  const options = [
    {
      name: 'NaiveProxy',
      icon: Shield,
      color: 'bg-brand-500/10 text-brand-700 dark:text-brand-400',
      subtitle: t('HTTPS proxy', 'Прокси через HTTPS'),
      description: t(
        'PiTun sets up Caddy on the VPS, obtains a TLS certificate and adds a node. Traffic sent to that node travels over HTTPS. Point a domain at the VPS first.',
        'PiTun установит Caddy на VPS, получит TLS-сертификат и добавит ноду. Выбранный трафик пойдёт через неё по HTTPS. Заранее направьте домен на VPS.',
      ),
    },
    {
      name: 'WireGuard',
      icon: Network,
      color: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
      subtitle: t('VPN tunnel', 'VPN-туннель'),
      description: t(
        'PiTun sets up a VPN on the VPS and creates keys for the first client. Add it to Nodes to route traffic through the tunnel. Each phone or computer can have its own configuration.',
        'PiTun настроит VPN на VPS и создаст ключи первого клиента. Добавьте его в «Ноды», чтобы направить трафик через туннель. Для каждого телефона или ПК можно скачать отдельную конфигурацию.',
      ),
    },
    {
      name: 'x-ui-pro / 3x-ui',
      icon: Layers,
      color: 'bg-purple-500/10 text-purple-700 dark:text-purple-300',
      subtitle: t('Xray management panel', 'Панель управления Xray'),
      description: t(
        'PiTun installs the panel on the VPS and connects it to the X-ui page. There you can create connections, manage clients and export them to Nodes.',
        'PiTun установит панель на VPS и подключит её к разделу X-ui. Там можно создавать подключения, управлять клиентами и экспортировать их в «Ноды».',
      ),
    },
  ]
  return (
    <section className="mb-5 max-lg:order-last max-lg:mt-5" aria-labelledby="connection-guide">
      <h2 id="connection-guide" className="mb-3 text-sm font-semibold text-gray-200">
        {t('Connection options', 'Варианты подключения')}
      </h2>
      <div className="grid gap-3 lg:grid-cols-3">
        {options.map(({ name, icon: Icon, color, subtitle, description }) => (
          <article key={name} className="rounded-2xl border border-gray-800 bg-surface-raised p-4">
            <div className="flex items-center gap-3">
              <span className={`rounded-xl p-2.5 ${color}`}>
                <Icon className="size-5" aria-hidden="true" />
              </span>
              <div>
                <h3 className="text-sm font-semibold text-gray-100">{name}</h3>
                <p className="mt-0.5 text-xs text-gray-400">{subtitle}</p>
              </div>
            </div>
            <p className="mt-3 text-sm leading-relaxed text-gray-300">{description}</p>
          </article>
        ))}
      </div>
      <p className="mt-3 flex items-start gap-2 text-sm text-gray-300">
        <Rocket className="mt-0.5 size-4 shrink-0 text-brand-700 dark:text-brand-400" aria-hidden="true" />
        {t(
          'After adding a server, select “Install” in its row. Choose a connection type and review the settings before starting the installation over SSH.',
          'После добавления сервера нажмите «Установить» в его строке. В мастере выберите тип подключения и проверьте настройки перед запуском установки по SSH.',
        )}
      </p>
    </section>
  )
}

// ── Row ─────────────────────────────────────────────────────────────────────

interface RowProps {
  server: Server
  testing: boolean
  onTest: () => void
  onEdit: () => void
  onDelete: () => void
  onDeploy: () => void
  onManageClients: () => void
  /** Open the uninstall modal for the chosen protocol. Only invoked
   * when at least one deployment exists. */
  onUninstall: (protocol: ServerDeploymentProtocol) => void
}

// onManageClients is wired through ServerRow → WireGuardBadge so the
// summary line on the row carries its own jump-to-modal affordance,
// keeping the icon column tidy.
function ServerRow({
  server, testing, onTest, onEdit, onDelete, onDeploy, onManageClients,
  onUninstall,
}: RowProps) {
  const t = useT()
  const lastCheck = server.last_check
    ? new Date(server.last_check).toLocaleString()
    : null

  // Pull this server's deployments so we can show a "naive configured"
  // badge + "Create node" action right on the row. One query per row is
  // fine — the list is short (typical user has 1-5 servers) and the
  // payload is tiny (1 row per protocol per server).
  const { data: deployments = [] } = useDeployments(server.id)
  const naive = deployments.find((d) => d.protocol === 'naive')
  const wireguard = deployments.find((d) => d.protocol === 'wireguard')
  const xui = deployments.find((d) => d.protocol === 'xui')
  const createNode = useCreateNodeFromDeployment()

  const handleCreateNode = () => {
    createNode.mutate({ serverId: server.id, protocol: 'naive' })
  }

  return (
    <tr className="border-t border-gray-800/60 hover:bg-gray-900/40 max-xl:first:border-t-0 max-xl:flex max-xl:flex-wrap max-xl:items-center max-xl:gap-x-3 max-xl:gap-y-2 max-xl:p-4">
      <td className="xl:px-4 xl:py-3">
        <StatusBadge status={server.status} latency={server.latency_ms ?? null} />
      </td>
      <td className="max-xl:order-first max-xl:grow max-xl:min-w-0 max-xl:[overflow-wrap:anywhere] xl:px-4 xl:py-3">
        <div className="font-medium text-gray-100">{server.name}</div>
        {server.description && (
          <div className="text-xs text-gray-500 mt-0.5 line-clamp-1">{server.description}</div>
        )}
        {(naive || wireguard || xui) && (
          <div className="mt-1 flex flex-col items-start gap-1">
            {naive && <DeploymentBadge deployment={naive} onCreateNode={handleCreateNode} pending={createNode.isPending} />}
            {wireguard && <WireGuardBadge serverId={server.id} onManageClients={onManageClients} />}
            {xui && <XuiBadge deployment={xui} />}
          </div>
        )}
      </td>
      <td className="max-xl:basis-full xl:px-4 xl:py-3">
        <div className="text-gray-300 font-mono text-xs max-xl:break-all">
          {server.user}@{server.host}:{server.port}
        </div>
      </td>
      <td className="xl:px-4 xl:py-3">
        <span className="rounded-sm bg-gray-800 px-2 py-0.5 text-xs text-gray-400">
          {server.auth_type === 'password' ? t('password', 'пароль') : t('key', 'ключ')}
        </span>
      </td>
      <td className="xl:px-4 xl:py-3 text-xs text-gray-500 max-xl:[overflow-wrap:anywhere]">
        {server.last_check_error ? (
          <span className="text-red-600 dark:text-red-400" title={server.last_check_error}>
            {server.last_check_error.slice(0, 40)}{server.last_check_error.length > 40 ? '…' : ''}
          </span>
        ) : lastCheck ? (
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3" />
            {lastCheck}
          </span>
        ) : (
          <span className="text-gray-600 max-xl:hidden">—</span>
        )}
      </td>
      <td className="max-xl:basis-full xl:px-4 xl:py-3">
        <div className="flex items-center justify-end gap-1 max-xl:flex-wrap max-xl:pt-1">
          <AskAssistant compact prompt={t(
            `Check the saved status and last connection test of server #${server.id}. Suggest what to verify without starting SSH or changing anything.`,
            `Проверь сохранённый статус и последнюю проверку подключения сервера №${server.id}. Подскажи, что проверить, без запуска SSH и изменений.`,
          )} />
          <IconBtn
            onClick={onTest}
            title={t('Test SSH connection', 'Проверить SSH')}
            disabled={testing}
            icon={Activity}
            spinning={testing}
          />
          <button
            type="button"
            onClick={onDeploy}
            title={server.status === 'offline'
              ? t('Check the SSH connection first', 'Сначала проверьте подключение по SSH')
              : t('Open the installer', 'Открыть мастер установки')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-brand-500/10 px-2.5 py-1.5 text-xs font-medium text-brand-700 dark:text-brand-400 transition-colors hover:bg-brand-500/20 disabled:cursor-not-allowed disabled:opacity-50 max-xl:order-first max-xl:mr-auto max-xl:min-h-9"
            disabled={server.status === 'offline'}
          >
            <Rocket className="size-4" aria-hidden="true" />
            {t('Install', 'Установить')}
          </button>
          {wireguard && (
            <IconBtn
              onClick={onManageClients}
              title={t('Manage WireGuard clients', 'Управление клиентами WireGuard')}
              icon={Users}
            />
          )}
          {/* Per-protocol "Wipe" buttons (since v1.3.0-beta.6) — one
              icon per ServerDeployment that exists. Distinct from the
              row-level Delete (Trash2) below: that drops the Server
              record from PiTun's DB; this one runs an SSH-driven
              uninstall script that wipes the actual VPS state.
              Hidden entirely when no deployment is set up so the
              icon strip stays compact for fresh servers. */}
          {naive && (
            <IconBtn
              onClick={() => onUninstall('naive')}
              title={t('Wipe NaiveProxy from VPS', 'Удалить NaiveProxy с VPS')}
              icon={Trash}
              danger
              disabled={server.status === 'offline'}
            />
          )}
          {wireguard && (
            <IconBtn
              onClick={() => onUninstall('wireguard')}
              title={t('Wipe WireGuard from VPS', 'Удалить WireGuard с VPS')}
              icon={Trash}
              danger
              disabled={server.status === 'offline'}
            />
          )}
          {xui && (
            <IconBtn
              onClick={() => onUninstall('xui')}
              title={t('Wipe x-ui from VPS', 'Удалить x-ui с VPS')}
              icon={Trash}
              danger
              disabled={server.status === 'offline'}
            />
          )}
          <IconBtn
            onClick={onEdit}
            title={t('Edit', 'Редактировать')}
            icon={Pencil}
          />
          <IconBtn
            onClick={onDelete}
            title={t('Delete', 'Удалить')}
            icon={Trash2}
            danger
          />
        </div>
      </td>
    </tr>
  )
}

function StatusBadge({ status, latency }: { status: string; latency: number | null }) {
  const t = useT()
  if (status === 'online') {
    return (
      <span className="inline-flex items-center gap-1 text-green-600 dark:text-green-400 text-xs">
        <Wifi className="h-3.5 w-3.5" />
        <span>{t('online', 'онлайн')}</span>
        {latency !== null && (
          <span className="text-gray-500">({latency}ms)</span>
        )}
      </span>
    )
  }
  if (status === 'offline') {
    return (
      <span className="inline-flex items-center gap-1 text-red-600 dark:text-red-400 text-xs">
        <WifiOff className="h-3.5 w-3.5" />
        <span>{t('offline', 'офлайн')}</span>
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 text-gray-500 text-xs">
      <HelpCircle className="h-3.5 w-3.5" />
      <span>{t('unknown', 'неизвестно')}</span>
    </span>
  )
}

// ── Deployment status badge under the server name ──────────────────────────
//
// Shown when a deployment plan exists for this server. Three visual states:
//   1. Has plan, no node yet → "Naive configured · Create node →" (clickable)
//   2. Has plan + linked node → "Naive deployed · linked to Node #X" (info only)
//   3. Status === 'failed' → "Naive setup failed" (red, info only)

function DeploymentBadge({
  deployment,
  onCreateNode,
  pending,
}: {
  deployment: import('@/types').ServerDeployment
  onCreateNode: () => void
  pending: boolean
}) {
  const t = useT()
  const updated = deployment.updated_at
    ? new Date(deployment.updated_at).toLocaleDateString()
    : null

  if (deployment.last_node_id) {
    return (
      <div className="mt-1 inline-flex items-center gap-1.5 text-[11px] text-blue-600 dark:text-blue-400">
        <Link2 className="h-3 w-3" />
        <span>
          {t('Naive deployed', 'Naive развернут')} ·{' '}
          {t('linked to Node', 'привязан к Node')} #{deployment.last_node_id}
        </span>
      </div>
    )
  }

  if (deployment.status === 'failed') {
    return (
      <div className="mt-1 text-[11px] text-red-600 dark:text-red-400">
        {t('Naive setup failed', 'Установка Naive не удалась')}
      </div>
    )
  }

  // configured — has plan, no node yet, offer one-click creation
  return (
    <div className="inline-flex items-center gap-2 text-[11px]">
      <span className="text-gray-500">
        <Sparkles className="inline h-3 w-3 mr-1 text-yellow-500" />
        {t('Naive configured', 'Naive настроен')}
        {updated && <span className="text-gray-600"> · {updated}</span>}
      </span>
      <button
        onClick={onCreateNode}
        disabled={pending}
        className="rounded-sm bg-brand-50 dark:bg-brand-600/20 hover:bg-brand-50 text-brand-700 dark:bg-brand-600/30 dark:text-brand-300 px-1.5 py-0.5 text-[11px] font-medium disabled:opacity-50 transition-colors"
        title={t(
          'Create a node from the saved plan once NaiveProxy is installed on the VPS',
          'Создать ноду из сохранённого плана после установки NaiveProxy на VPS',
        )}
      >
        {pending ? t('Creating…', 'Создание…') : t('Create node →', 'Создать Node →')}
      </button>
    </div>
  )
}


// WireGuard's parallel to DeploymentBadge. Multi-client by nature, so
// instead of "Create node" it links to the Clients modal where the
// admin can add / sync / export peers individually.
function WireGuardBadge({
  serverId, onManageClients,
}: {
  serverId: number
  onManageClients: () => void
}) {
  const t = useT()
  // Cheap query — same one ManageClientsModal uses, so it's cached.
  const { data } = useDeploymentClients(serverId)
  const total = data?.clients.length ?? 0
  const orphans = data?.clients.filter((c) => c.status === 'orphan').length ?? 0
  return (
    <div className="inline-flex items-center gap-2 text-[11px]">
      <span className="text-gray-500">
        <Sparkles className="inline h-3 w-3 mr-1 text-yellow-500" />
        {t('WireGuard configured', 'WireGuard настроен')}
        {data && <span className="text-gray-600"> · {t(`${total} client(s)`, `${total} клиент(ов)`)}</span>}
        {orphans > 0 && (
          <span className="text-yellow-600 dark:text-yellow-400"> · {t(`${orphans} orphan`, `${orphans} осиротевш.`)}</span>
        )}
      </span>
      <button
        onClick={onManageClients}
        className="rounded-sm bg-brand-50 dark:bg-brand-600/20 hover:bg-brand-50 text-brand-700 dark:bg-brand-600/30 dark:text-brand-300 px-1.5 py-0.5 text-[11px] font-medium transition-colors"
        title={t('Open Clients modal', 'Открыть модалку клиентов')}
      >
        {t('Clients →', 'Клиенты →')}
      </button>
    </div>
  )
}

// x-ui's parallel to WireGuardBadge. Multi-client like WG (one VPS
// hosts many vless / trojan / socks inbounds, each with N clients)
// but the management UI lives on its own page (`/xui`) rather than a
// modal — too much surface for the table view. We just surface the
// deployment status + a "Manage" jump-link.
function XuiBadge({ deployment }: { deployment: ServerDeployment }) {
  const t = useT()
  const cfg = (deployment.config ?? {}) as { domain?: string; mode?: string }
  const mode = cfg.mode || 'bare'
  return (
    <div className="inline-flex items-center gap-2 text-[11px]">
      <span className="text-gray-500">
        <Sparkles className="inline h-3 w-3 mr-1 text-yellow-500" />
        {t('x-ui configured', 'x-ui настроен')}
        <span className="text-gray-600 font-mono"> · {mode}</span>
        {cfg.domain && (
          <span className="text-gray-600"> · {cfg.domain}</span>
        )}
      </span>
      <Link
        to="/xui"
        className="rounded-sm bg-brand-50 dark:bg-brand-600/20 hover:bg-brand-50 text-brand-700 dark:bg-brand-600/30 dark:text-brand-300 px-1.5 py-0.5 text-[11px] font-medium transition-colors"
        title={t('Open x-ui page', 'Открыть страницу x-ui')}
      >
        {t('Manage →', 'Управление →')}
      </Link>
    </div>
  )
}


function IconBtn({
  onClick,
  title,
  icon: Icon,
  disabled,
  danger,
  spinning,
}: {
  onClick: () => void
  title: string
  icon: typeof Activity
  disabled?: boolean
  danger?: boolean
  spinning?: boolean
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={`rounded p-1.5 transition-colors disabled:opacity-50 ${
        danger
          ? 'text-gray-500 hover:bg-red-50 dark:hover:bg-red-900/30 hover:text-red-400'
          : 'text-gray-500 hover:bg-gray-800 hover:text-gray-200'
      }`}
    >
      <Icon className={`h-4 w-4 ${spinning ? 'animate-spin' : ''}`} />
    </button>
  )
}

// ── JSON backup / restore ───────────────────────────────────────────────────
//
// Mirror of NodesJsonIO with one extra concern: SSH credentials. The
// export endpoint accepts `?include_secrets=true`, but we ask the user
// explicitly via a confirm dialog before opting in — leaking a JSON
// file with plaintext SSH passwords/keys would be much worse than
// leaking a list of node configs. Default = strip secrets.

function ServersJsonIO() {
  const notice = useNotice()
  const t = useT()
  const fileRef = React.useRef<HTMLInputElement | null>(null)
  const qc = useQueryClient()
  const confirm = useConfirm()

  const handleExport = async () => {
    const includeSecrets = await confirm({
      title: t('Export servers — include secrets?', 'Экспорт серверов — включить секреты?'),
      body: (
        <>
          <p className="mb-2 text-sm text-gray-300">
            {t(
              'Should the export include SSH passwords / private keys?',
              'Включать ли в экспорт SSH-пароли и приватные ключи?',
            )}
          </p>
          <ul className="text-xs text-gray-400 space-y-1 list-disc list-inside">
            <li>
              <b className="text-gray-200">{t('Cancel:', 'Отмена:')}</b>{' '}
              {t('exclude secrets — re-enter them after import.', 'без секретов — придётся ввести заново.')}
            </li>
            <li>
              <b className="text-gray-200">OK:</b>{' '}
              {t(
                'include secrets in plaintext — round-trip backup, treat the file like a password vault.',
                'секреты в plaintext — полный backup, относись к файлу как к хранилищу паролей.',
              )}
            </li>
          </ul>
        </>
      ),
      confirmLabel: t('Include secrets', 'Включить'),
      cancelLabel: t('No secrets', 'Без секретов'),
      danger: true,
    })

    try {
      await serversApi.exportJSON(includeSecrets)
    } catch (err: unknown) {
      void notice(t('Export failed', 'Ошибка экспорта'), err instanceof Error ? err.message : String(err))
    }
  }

  const handlePickFile = () => fileRef.current?.click()

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    let bundle: unknown
    try {
      const text = await file.text()
      bundle = JSON.parse(text)
    } catch {
      void notice(t('Invalid JSON file', 'Некорректный файл JSON'))
      return
    }

    const replace = await confirm({
      title: t('Import servers', 'Импорт серверов'),
      body: (
        <>
          <p className="mb-2 text-sm text-gray-300">
            {t('How should this bundle be applied?', 'Как применить этот файл?')}
          </p>
          <ul className="text-xs text-gray-400 space-y-1 list-disc list-inside">
            <li><b className="text-gray-200">Cancel:</b> {t('add new servers only, skip ones already here.', 'добавить только новые, существующие пропустить.')}</li>
            <li><b className="text-gray-200">{t('Overwrite duplicates', 'Перезаписать дубли')}:</b> {t('servers that match by name+host+port are replaced by the file; all other servers stay untouched.', 'серверы с совпадением name+host+port заменяются данными из файла; остальные серверы не затрагиваются.')}</li>
          </ul>
          <p className="mt-3 text-xs text-gray-500">
            {t('Nothing is ever deleted. A file without secrets keeps the passwords you already have.', 'Ничего не удаляется. Файл без секретов не затирает уже сохранённые пароли.')}
          </p>
        </>
      ),
      confirmLabel: t('Overwrite duplicates', 'Перезаписать дубли'),
      cancelLabel: t('Add new only', 'Только новые'),
    })

    try {
      const result = await serversApi.importJSON(bundle, replace)
      qc.invalidateQueries({ queryKey: ['servers'] })
      qc.invalidateQueries({ queryKey: ['xui', 'servers'] })
      const errSuffix = result.errors?.length
        ? `\nErrors:\n${result.errors.slice(0, 5).join('\n')}`
        : ''
      const secretsNote = !result.has_secrets && result.imported > 0
        ? `\n${t('Note: bundle had no secrets — credentials are blank, edit each server to set them.', 'Внимание: в файле нет секретов — заполни их вручную.')}`
        : ''
      void notice(t('Import complete', 'Импорт завершён'),
        t(`Imported: ${result.imported}, overwritten: ${result.overwritten ?? 0}, skipped: ${result.skipped}`,
          `Добавлено: ${result.imported}, заменено: ${result.overwritten ?? 0}, пропущено: ${result.skipped}`) + errSuffix + secretsNote,
      )
    } catch (err: unknown) {
      void notice(t('Import failed', 'Ошибка импорта'), err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <>
      <input
        ref={fileRef}
        type="file"
        accept="application/json,.json"
        onChange={handleFile}
        className="hidden"
      />
      <button
        onClick={handleExport}
        className="rounded-lg border border-gray-700 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800 transition-colors flex items-center gap-1.5"
        title={t('Download all servers as a JSON backup', 'Скачать все серверы как JSON-бэкап')}
      >
        <FileDown className="h-4 w-4" />
        {t('Export', 'Экспорт')}
      </button>
      <button
        onClick={handlePickFile}
        className="rounded-lg border border-gray-700 px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800 transition-colors flex items-center gap-1.5"
        title={t('Restore servers from a JSON backup', 'Восстановить серверы из JSON-бэкапа')}
      >
        <FileUp className="h-4 w-4" />
        {t('Import', 'Импорт')}
      </button>
    </>
  )
}
