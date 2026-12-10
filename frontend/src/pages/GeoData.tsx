import { useEffect, useRef, useState } from 'react'
import {
  Download, Globe, RefreshCw, CheckCircle, XCircle, Layers,
  AlertTriangle, Loader2,
} from 'lucide-react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { geodataApi } from '@/api/client'
import { useConfirm } from '@/components/ConfirmModal'
import { useSystemSettings, useUpdateSettings } from '@/hooks/useSystem'
import { useT } from '@/hooks/useT'
import { GEO_PROFILES, detectActiveProfile, getProfile, type GeoProfile } from '@/lib/geoProfiles'
import type { GeoUpdateProgress, GeoUpdateFileProgress, SystemSettings, SystemSettingsPatch } from '@/types'

function formatSize(bytes?: number | null): string {
  if (!bytes) return '—'
  if (bytes > 1e6) return `${(bytes / 1e6).toFixed(1)} MB`
  return `${(bytes / 1e3).toFixed(0)} KB`
}

export function GeoData() {
  const t = useT()
  const qc = useQueryClient()
  const [customGeoipUrl, setCustomGeoipUrl] = useState('')
  const [customGeositeUrl, setCustomGeositeUrl] = useState('')
  const [customMmdbUrl, setCustomMmdbUrl] = useState('')

  const { data: geo } = useQuery({
    queryKey: ['geodata', 'status'],
    queryFn: () => geodataApi.status(),
    refetchInterval: 10_000,
  })

  const { data: sysSettings, isError: settingsError } = useSystemSettings()
  const updateSettings = useUpdateSettings()

  const updateGeo = useMutation({
    mutationFn: (payload: { geoip_url?: string; geosite_url?: string; mmdb_url?: string; type?: string }) =>
      geodataApi.update(payload),
    onMutate: () => {
      // Pessimistic UI lock — flip our local "submitting" flag the
      // moment the user clicks. Without this, there's a tiny gap
      // between the POST landing 202 and the next progress-poll
      // tick (the poll fires at most 2 Hz and only AFTER the
      // previous response showed `active=true`) where the button
      // looks idle and the user can double-click. The backend
      // mutex would 409 the duplicate anyway since 1.3.5+, but
      // the UI confusion (two "100% · FAILED" rows on screen)
      // looked broken to operators. Locking on click + invalidate-
      // progress on success closes the gap on the UI side too.
      setLocalSubmitting(true)
    },
    onSuccess: () => {
      // Force an immediate progress fetch so `progress.active`
      // flips true right after the 202 — keeps the button visibly
      // disabled while the background job runs.
      qc.invalidateQueries({ queryKey: ['geodata', 'progress'] })
      // The final status is fetched when the progress job actually finishes.
    },
    onSettled: () => {
      // Release the local lock once the POST resolves. By this
      // point either `progress.active` is true (success path) or
      // the error is surfaced (409/network). Either way the
      // button's `disabled` keys onto the right signal.
      setLocalSubmitting(false)
    },
  })
  // Local "I just clicked, request still in flight" gate. Mirrors
  // mutation.isPending but flips ON via onMutate (BEFORE the POST
  // is even sent) so the button responds the same paint frame as
  // the click. Without this, a fast double-click can land a second
  // mutate() before React paints the disabled state.
  const [localSubmitting, setLocalSubmitting] = useState(false)

  // Live progress poll. `useGeoUpdateProgress` polls 2 Hz while
  // active and stops automatically once `active` flips to false (one
  // last cycle captures the final state). When idle and never run,
  // returns the canonical zero-state so the UI can suppress the
  // progress panel without a separate "has any job ever existed"
  // signal.
  const progress = useGeoUpdateProgress()
  // A cached, finished job has already been processed on a previous visit.
  const completedJob = useRef(progress?.active ? undefined : progress?.job_id)
  useEffect(() => {
    if (!progress?.job_id || progress.active || progress.job_id === completedJob.current) return
    completedJob.current = progress.job_id
    void qc.invalidateQueries({ queryKey: ['geodata', 'status'] })
    void qc.invalidateQueries({ queryKey: ['geo', 'categories'] })
  }, [progress, qc])

  const handleUpdateAll = () => {
    updateGeo.mutate({
      geoip_url: customGeoipUrl || undefined,
      geosite_url: customGeositeUrl || undefined,
      mmdb_url: customMmdbUrl || undefined,
      type: 'all',
    })
  }

  const handleUpdateSingle = (type: 'geoip' | 'geosite' | 'mmdb') => {
    updateGeo.mutate({
      geoip_url: type === 'geoip' ? (customGeoipUrl || undefined) : undefined,
      geosite_url: type === 'geosite' ? (customGeositeUrl || undefined) : undefined,
      mmdb_url: type === 'mmdb' ? (customMmdbUrl || undefined) : undefined,
      type,
    })
  }

  return (
    <div className="p-4 sm:p-6 space-y-6">
      <h1 className="text-xl font-bold text-gray-100">GeoData</h1>

      {/* Status cards */}
      <div className="grid gap-4 sm:grid-cols-3">
        {[
          {
            label: 'geoip.dat',
            exists: geo?.geoip_exists,
            size: geo?.geoip_size,
            mtime: geo?.geoip_mtime,
            type: 'geoip' as const,
          },
          {
            label: 'geosite.dat',
            exists: geo?.geosite_exists,
            size: geo?.geosite_size,
            mtime: geo?.geosite_mtime,
            type: 'geosite' as const,
          },
          {
            label: 'GeoLite2-Country.mmdb',
            exists: geo?.mmdb_exists,
            size: geo?.mmdb_size,
            mtime: geo?.mmdb_mtime,
            type: 'mmdb' as const,
          },
        ].map(({ label, exists, size, mtime, type }) => (
          <div key={label} className="rounded-xl border border-gray-800 bg-gray-900/30 p-4">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-medium text-gray-200 font-mono truncate pr-1">{label}</span>
              {exists
                ? <CheckCircle className="h-4 w-4 text-green-600 dark:text-green-400 shrink-0" />
                : <XCircle className="h-4 w-4 text-red-600 dark:text-red-400 shrink-0" />
              }
            </div>
            <div className="text-xs text-gray-500 space-y-0.5">
              <div>{t('Size', 'Размер')}: {formatSize(size)}</div>
              {mtime && (
                <div>{t('Updated', 'Обновлён')}: {new Date(mtime).toLocaleString()}</div>
              )}
              {!exists && <div className="text-red-600 dark:text-red-400">{t('File not found', 'Файл не найден')}</div>}
            </div>
            <button
              onClick={() => handleUpdateSingle(type)}
              disabled={localSubmitting || updateGeo.isPending || progress?.active || updateSettings.isPending}
              className="mt-3 flex items-center gap-1 rounded-sm px-2 py-1 text-xs bg-gray-700 text-gray-300 hover:bg-gray-600 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              <RefreshCw className={(updateGeo.isPending || progress?.active) ? 'h-3 w-3 animate-spin' : 'h-3 w-3'} />
              {t('Update', 'Обновить')}
            </button>
          </div>
        ))}
      </div>

      {/* mmdb info note */}
      <div className="rounded-lg border border-blue-200 dark:border-blue-800/40 bg-blue-50 dark:bg-blue-950/30 px-4 py-2.5 text-xs text-blue-700 dark:text-blue-300">
        {t(
          'GeoLite2 .mmdb is used for IP geolocation queries (requires xray version with mmdb support).',
          'GeoLite2 .mmdb используется для геолокации по IP (нужна версия xray с поддержкой mmdb).',
        )}
      </div>

      {/* Download section */}
      <div className="rounded-xl border border-gray-800 bg-gray-900/30 p-5 space-y-4">
        <h2 className="text-sm font-medium text-gray-300 flex items-center gap-2">
          <Download className="h-4 w-4" />
          {t('One-time download', 'Разовая загрузка')}
        </h2>
        <p className="text-xs text-gray-400">
          {t(
            'Links entered here apply only to this download. Leave a field empty to use its saved source.',
            'Ссылки из этого блока действуют только на текущую загрузку. Оставьте поле пустым, чтобы использовать сохранённый источник.',
          )}
        </p>

        <div className="space-y-3">
          <div>
            <label className="block text-xs font-medium text-gray-400 mb-1">
              GeoIP URL
            </label>
            <input
              value={customGeoipUrl}
              onChange={(e) => setCustomGeoipUrl(e.target.value)}
              placeholder={sysSettings?.geoip_url || 'https://…/geoip.dat'}
              className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 font-mono focus:border-brand-500 focus:outline-hidden"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-400 mb-1">
              GeoSite URL
            </label>
            <input
              value={customGeositeUrl}
              onChange={(e) => setCustomGeositeUrl(e.target.value)}
              placeholder={sysSettings?.geosite_url || 'https://…/geosite.dat'}
              className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 font-mono focus:border-brand-500 focus:outline-hidden"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-400 mb-1">
              GeoLite2 MMDB URL
            </label>
            <input
              value={customMmdbUrl}
              onChange={(e) => setCustomMmdbUrl(e.target.value)}
              placeholder={sysSettings?.geoip_mmdb_url || 'https://git.io/GeoLite2-Country.mmdb'}
              className="w-full rounded-sm bg-gray-800 border border-gray-700 px-3 py-1.5 text-sm text-gray-100 font-mono focus:border-brand-500 focus:outline-hidden"
            />
          </div>
        </div>

        <button
          onClick={handleUpdateAll}
          disabled={localSubmitting || updateGeo.isPending || progress?.active || updateSettings.isPending}
          className="flex items-center gap-2 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          <RefreshCw className={(localSubmitting || progress?.active) ? 'h-4 w-4 animate-spin' : 'h-4 w-4'} />
          {(localSubmitting || progress?.active) ? t('Downloading…', 'Загрузка…') : t('Download All', 'Загрузить всё')}
        </button>

        {updateGeo.isError && (() => {
          // The backend mutex (since 1.3.5) returns 409 with a
          // structured payload when a job is already running. Render
          // that as an informational note rather than a red error —
          // it's exactly the "your previous click is still running"
          // case the user expects.
          const err = updateGeo.error as { response?: { status?: number; data?: { detail?: { error?: string; job_id?: string } } } }
          if (err?.response?.status === 409) {
            const detail = err.response.data?.detail
            return (
              <p className="text-xs text-amber-700 dark:text-amber-300">
                {detail?.error ?? t('A geodata update is already in progress', 'Обновление geodata уже выполняется')}
                {detail?.job_id ? ` (job ${detail.job_id})` : ''}.{' '}
                {t('Wait for it to finish — progress is shown below.', 'Дождитесь завершения — прогресс показан ниже.')}
              </p>
            )
          }
          return <p className="text-xs text-red-600 dark:text-red-400">{t('Error', 'Ошибка')}: {String(updateGeo.error)}</p>
        })()}

        {/* Live progress — visible from the moment a job is in flight
            until ~1s after it finishes (so the user sees the green
            "done" bar before it disappears). Hidden entirely when no
            job has been run since backend boot. */}
        {progress && (progress.active || Object.keys(progress.files).length > 0) && (
          <GeoProgressPanel progress={progress} />
        )}
      </div>

      {sysSettings ? (
        <ProfilePicker settings={sysSettings} update={updateSettings} />
      ) : (
        <p role="status" className="text-sm text-gray-400">
          {settingsError ? t('Could not load saved sources.', 'Не удалось получить сохранённые источники.')
            : t('Loading profiles…', 'Загрузка профилей…')}
        </p>
      )}
    </div>
  )
}

// ── Profile picker ──────────────────────────────────────────────────────────

const SOURCE_FIELDS = [
  ['geoip_url', 'GeoIP URL'],
  ['geosite_url', 'GeoSite URL'],
  ['geoip_mmdb_url', 'GeoLite2 MMDB URL'],
] as const

function ProfilePicker({ settings, update }: {
  settings: SystemSettings
  update: ReturnType<typeof useUpdateSettings>
}) {
  const t = useT()
  const confirm = useConfirm()
  const [draft, setDraft] = useState<{ urls: GeoProfile['urls']; version?: string } | null>(null)
  const saved = {
    geoip_url: settings.geoip_url ?? '',
    geosite_url: settings.geosite_url ?? '',
    geoip_mmdb_url: settings.geoip_mmdb_url ?? '',
  }
  const fields = draft?.urls ?? saved
  const next = {
    geoip_url: fields.geoip_url.trim(),
    geosite_url: fields.geosite_url.trim(),
    geoip_mmdb_url: fields.geoip_mmdb_url.trim(),
  }
  const dirty = SOURCE_FIELDS.some(([key]) => saved[key] !== fields[key])
  const active = Object.values(saved).some(url => url.trim()) ? detectActiveProfile(saved) : null
  const custom = active === 'custom' || settings.has_custom_geo_profile
  const customLabel = t('Custom', 'Кастом')
  const name = (id: ReturnType<typeof detectActiveProfile>) => getProfile(id)?.label ?? customLabel
  const nextId = detectActiveProfile(next)
  const profiles: { id: GeoProfile['id'] | 'custom'; label: string; size: string;
    description: string; urls: GeoProfile['urls'] | null }[] = GEO_PROFILES.map(p => ({
    id: p.id, label: p.label, size: p.geositeSize, description: t(p.description, p.descriptionRu), urls: p.urls,
  }))
  if (custom) profiles.push({
    id: 'custom', label: customLabel, size: '', urls: null,
    description: active === 'custom'
      ? t('Your sources are in use. PiTun will keep them on this box when you switch profiles.',
          'Используются ваши ссылки. При смене профиля PiTun сохранит их на этой коробке.')
      : t('Restore your last saved GeoIP, GeoSite and GeoLite2 links on this box.',
          'Верните свои последние сохранённые ссылки на GeoIP, GeoSite и GeoLite2.'),
  })

  const apply = (urls: GeoProfile['urls'] | null, version = settings.geo_sources_version) => {
    const patch: SystemSettingsPatch = urls ? { ...urls } : { geo_profile_action: 'restore' }
    if (active === 'custom' && urls && detectActiveProfile(urls) !== 'custom') {
      patch.geo_profile_action = 'remember'
    }
    if (version) patch.expected_geo_version = version
    update.mutate(patch, { onSuccess: () => setDraft(null) })
  }

  const switchTo = async ({ label, urls }: typeof profiles[number]) => {
    if (dirty && !await confirm({
      title: t('Discard unsaved links?', 'Сбросить несохранённые ссылки?'),
      body: t(`Switching to “${label}” will discard your changes to the links below.`,
        `При переходе на «${label}» изменения в ссылках ниже пропадут.`),
      confirmLabel: t('Discard and switch', 'Сбросить и перейти'),
      cancelLabel: t('Keep editing', 'Продолжить редактирование'),
    })) return
    apply(urls)
  }

  return <>
    <section className="rounded-xl border border-gray-800 bg-gray-900/30 p-5 space-y-3">
      <h2 className="flex flex-wrap items-center gap-2 text-sm font-medium text-gray-300">
        <Layers className="h-4 w-4" />
        {t('Geo profile', 'Гео-профиль')}
        {active && <span className="ml-auto text-xs font-normal text-gray-400">
          {t('Active', 'Активный')} · <span className="text-gray-200">{name(active)}</span>
        </span>}
      </h2>
      <p className="text-xs leading-relaxed text-gray-400">
        {t('Choosing a profile changes the saved links below. To update the files now, clear the one-time links above and click “Download All”.',
          'При выборе профиля меняются сохранённые ссылки ниже. Чтобы обновить файлы сейчас, оставьте поля разовой загрузки пустыми и нажмите «Загрузить всё».')}
      </p>
      <div className={`grid gap-3 md:grid-cols-2 ${custom ? 'xl:grid-cols-4' : 'xl:grid-cols-3'}`}>
        {profiles.map(p => {
          const selected = active === p.id
          return (
            <article key={p.id} aria-label={p.label} aria-current={selected || undefined}
              className={`flex min-w-0 flex-col gap-2 rounded-lg border p-3 transition-colors ${selected
                ? 'border-brand-400 bg-brand-50 dark:bg-brand-600/10'
                : 'border-gray-800 bg-gray-900/40 hover:border-gray-700'}`}>
              <h3 className="flex flex-wrap items-center gap-2 text-sm font-semibold text-gray-100">
                {p.label}
                {p.size && <span className="text-[10px] uppercase tracking-wider text-gray-500">{p.size}</span>}
                {selected && (
                  <span className="rounded-sm bg-brand-100 px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-brand-700 dark:bg-brand-600/30 dark:text-brand-300">
                    {t('Active', 'Активный')}
                  </span>
                )}
              </h3>
              <p className="flex-1 text-xs leading-relaxed text-gray-400">{p.description}</p>
              {!selected && (
                <button type="button" disabled={update.isPending} onClick={() => switchTo(p)}
                  className="w-full rounded-md bg-gray-800 px-3 py-2 text-xs font-medium text-gray-200 transition-colors hover:bg-gray-700 disabled:opacity-50">
                  {p.id === 'custom' ? t('Restore my sources', 'Вернуть мои источники')
                    : t('Switch to this profile', 'Переключиться на профиль')}
                </button>
              )}
            </article>
          )
        })}
      </div>
      {active === 'custom' && <p className="text-xs text-gray-400">
        {t('Quick Add in Routing uses common categories for custom sources.',
          'Для своих источников в быстром добавлении правил маршрутизации доступны общие категории.')}
      </p>}
    </section>

    <form className="space-y-4 rounded-xl border border-gray-800 bg-gray-900/30 p-5"
      onSubmit={event => {
        event.preventDefault()
        if (dirty && !update.isPending) apply(next, draft?.version)
      }}>
      <h2 className="flex items-center gap-2 text-sm font-medium text-gray-300">
        <Globe className="h-4 w-4" /> {t('Saved sources', 'Сохранённые источники')}
      </h2>
      <p className="text-xs leading-relaxed text-gray-400">
        {t('These links are used for automatic and manual updates. Change one or more links and save to create or replace your Custom profile. An exact match selects a built-in profile.',
          'Эти ссылки используются при ручном и автоматическом обновлении. Измените одну или несколько ссылок и сохраните их, чтобы создать или заменить «Кастом». Если ссылки совпадут со встроенным профилем, выберется он.')}
      </p>
      {SOURCE_FIELDS.map(([key, label]) => (
        <div key={key}>
          <label htmlFor={`input-${key}`} className="mb-1 block text-xs font-medium text-gray-400">{label}</label>
          <input id={`input-${key}`} value={fields[key]} disabled={update.isPending}
            type="url" spellCheck={false} autoComplete="off"
            onChange={event => {
              const urls = { ...fields, [key]: event.target.value }
              setDraft(SOURCE_FIELDS.some(([k]) => urls[k] !== saved[k])
                ? { urls, version: draft?.version ?? settings.geo_sources_version } : null)
              update.reset()
            }}
            className="w-full min-w-0 rounded-md border border-gray-700 bg-gray-800 px-3 py-1.5 font-mono text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden" />
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" disabled={!dirty || !Object.values(next).some(Boolean) || update.isPending}
          className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50">
          {dirty ? t(`Save and activate “${name(nextId)}”`, `Сохранить и выбрать «${name(nextId)}»`)
            : t('Save sources', 'Сохранить источники')}
        </button>
        {dirty && <button type="button" disabled={update.isPending} onClick={() => { setDraft(null); update.reset() }}
          className="rounded-lg bg-gray-800 px-4 py-2 text-sm text-gray-200 hover:bg-gray-700">
          {t('Cancel', 'Отмена')}
        </button>}
        {update.isPending && <span role="status" className="text-xs text-gray-400">{t('Saving…', 'Сохранение…')}</span>}
        {!dirty && update.isSuccess && active && <span role="status" className="text-xs text-emerald-700 dark:text-emerald-400">
          {t(`Saved · ${name(active)}`, `Сохранено · ${name(active)}`)}
        </span>}
      </div>
      {update.isError && <p role="alert" className="text-sm text-red-600 dark:text-red-400">
        {t('Could not save the sources. They may have changed on another device. Refresh the page and try again.',
          'Не удалось сохранить источники. Возможно, их изменили на другом устройстве. Обновите страницу и попробуйте ещё раз.')}
      </p>}
    </form>
  </>
}


// ── Live update progress ────────────────────────────────────────────────────
//
// `useGeoUpdateProgress` polls `GET /api/geodata/update/progress` at
// 2 Hz only while a job is in flight, then drops to 0 (manual refetch
// only) once `active` flips false. This keeps the LAN traffic at
// idle ≈ zero while still surfacing real progress during a download.
//
// We always do one immediate refetch on mount in case a job started
// from another tab — covers the "user has GeoData open in two
// windows and clicked Update in one" edge case.

function useGeoUpdateProgress(): GeoUpdateProgress | undefined {
  const { data } = useQuery({
    queryKey: ['geodata', 'progress'],
    queryFn: () => geodataApi.progress(),
    refetchInterval: (query) => {
      const last = query.state.data as GeoUpdateProgress | undefined
      // Poll while active. After finish, do one more cycle (~500ms)
      // so the UI captures the final 'done' state, then stop.
      if (last?.active) return 500
      return false
    },
    refetchOnWindowFocus: true,
  })
  return data
}

const FILE_LABELS: Record<string, string> = {
  geoip: 'geoip.dat',
  geosite: 'geosite.dat',
  mmdb: 'GeoLite2-Country.mmdb',
}

function GeoProgressPanel({ progress }: { progress: GeoUpdateProgress }) {
  const entries = Object.entries(progress.files)
  if (entries.length === 0) return null

  const allDone = entries.every(([, f]) => f.stage === 'done')
  const anyFailed = entries.some(([, f]) => f.stage === 'failed')

  return (
    <div className="rounded-lg border border-gray-800 bg-gray-950/40 p-4 space-y-3">
      <div className="flex items-center gap-2 text-xs">
        {progress.active ? (
          <>
            <Loader2 className="h-3.5 w-3.5 animate-spin text-brand-400" />
            <span className="text-brand-300">Update in progress…</span>
          </>
        ) : anyFailed ? (
          <>
            <AlertTriangle className="h-3.5 w-3.5 text-red-600 dark:text-red-400" />
            <span className="text-red-700 dark:text-red-300">Update finished with errors</span>
          </>
        ) : allDone ? (
          <>
            <CheckCircle className="h-3.5 w-3.5 text-green-600 dark:text-green-400" />
            <span className="text-green-700 dark:text-green-300">Update complete</span>
            {progress.tag_cache_refreshed && (
              <span className="text-[10px] text-gray-500">· tag cache reloaded into xray</span>
            )}
          </>
        ) : null}
      </div>
      <div className="space-y-2">
        {entries.map(([name, file]) => (
          <FileProgressRow key={name} name={name} file={file} />
        ))}
      </div>
    </div>
  )
}

function FileProgressRow({ name, file }: { name: string; file: GeoUpdateFileProgress }) {
  const label = FILE_LABELS[name] ?? name
  // Determinate bar when we know `bytes_total`; striped indeterminate
  // otherwise. `failed` and `done` get terminal colours.
  const pct = file.bytes_total
    ? Math.min(100, Math.round((file.bytes_downloaded / file.bytes_total) * 100))
    : null

  const stageColour = {
    queued: 'text-gray-500',
    downloading: 'text-brand-300',
    verifying: 'text-brand-300',
    applying: 'text-brand-300',
    done: 'text-green-600 dark:text-green-400',
    failed: 'text-red-600 dark:text-red-400',
  }[file.stage] || 'text-gray-400'

  const barColour = file.stage === 'failed'
    ? 'bg-red-500/70'
    : file.stage === 'done'
      ? 'bg-green-500/80'
      : 'bg-brand-500/80'

  return (
    <div>
      <div className="flex items-center gap-2 text-xs mb-1">
        <span className="font-mono text-gray-300 w-44 truncate">{label}</span>
        <span className={`uppercase tracking-wider text-[10px] ${stageColour}`}>
          {file.stage}
        </span>
        <span className="ml-auto font-mono text-[11px] text-gray-500">
          {formatSize(file.bytes_downloaded)}
          {file.bytes_total ? ` / ${formatSize(file.bytes_total)}` : ''}
          {pct !== null ? ` · ${pct}%` : ''}
        </span>
      </div>
      <div className="h-1.5 rounded-sm bg-gray-800 overflow-hidden">
        {pct !== null ? (
          <div
            className={`h-full ${barColour} transition-all duration-300`}
            style={{ width: `${pct}%` }}
          />
        ) : file.stage === 'downloading' ? (
          // Indeterminate (no Content-Length): striped sliding bar.
          <div className="h-full w-1/3 bg-brand-500/60 animate-pulse" />
        ) : null}
      </div>
      {file.error && (
        <p className="mt-1 text-[11px] text-red-600 dark:text-red-400 wrap-break-word">
          {file.error}
        </p>
      )}
      {file.source_url && file.stage === 'failed' && (
        <p className="mt-0.5 text-[10px] text-gray-600 font-mono break-all">
          source: {file.source_url}
        </p>
      )}
    </div>
  )
}
