import { useEffect, useState, FormEvent } from 'react'
import { Check, Copy } from 'lucide-react'
import { authApi } from '@/api/client'
import { useT } from '@/hooks/useT'
import { copyToClipboard } from '@/lib/clipboard'

export function Login() {
  const t = useT()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [copyResult, setCopyResult] = useState<{ value: string; ok: boolean } | null>(null)

  useEffect(() => {
    if (!copyResult) return
    const timer = window.setTimeout(() => setCopyResult(null), copyResult.ok ? 1800 : 5000)
    return () => window.clearTimeout(timer)
  }, [copyResult])

  const defaultButton = (value: string, label: string) => (
    <button
      type="button"
      title={label}
      aria-label={`${label} (${value})`}
      className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-gray-700 bg-gray-900 px-2 py-1.5 font-mono text-gray-200 transition-colors hover:border-brand-500 hover:bg-brand-500/10 focus-visible:outline-2 focus-visible:outline-brand-500"
      onClick={async (event) => {
        const button = event.currentTarget
        const ok = await copyToClipboard(value)
        // The HTTP fallback moves focus to a temporary textarea.
        if (document.activeElement === document.body) button.focus({ preventScroll: true })
        setCopyResult({ value, ok })
      }}
    >
      {value}
      {copyResult?.ok && copyResult.value === value
        ? <Check size={14} aria-hidden="true" className="text-green-700 dark:text-green-400" />
        : <Copy size={14} aria-hidden="true" className="text-gray-400" />}
    </button>
  )

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const data = await authApi.login({ username, password })
      localStorage.setItem('pitun_token', data.access_token)
      if (window.location.pathname === '/settings' && window.location.hash === '#recovery-key') {
        window.location.reload()
      } else {
        window.location.href = '/'
      }
    } catch {
      setError(t('Invalid username or password', 'Неверное имя пользователя или пароль'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-gray-950 flex items-center justify-center p-4">
      <form onSubmit={handleSubmit} className="w-full max-w-sm space-y-5">
        <div className="text-center">
          <h1 className="text-2xl font-bold text-gray-100">PiTun</h1>
          <p className="text-sm text-gray-500 mt-1">{t('Sign in to manage your proxy', 'Войдите для управления прокси')}</p>
        </div>

        {error && (
          <div className="rounded-lg bg-red-50 dark:bg-red-900/30 border border-red-200 dark:border-red-700/50 px-4 py-2.5 text-sm text-red-700 dark:text-red-300">
            {error}
          </div>
        )}

        <div className="space-y-3">
          <div>
            <label className="block text-xs text-gray-500 mb-1.5">{t('Username', 'Имя пользователя')}</label>
            <input
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-lg bg-gray-900 border border-gray-800 px-3 py-2.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
              autoFocus
              required
            />
          </div>
          <div>
            <label className="block text-xs text-gray-500 mb-1.5">{t('Password', 'Пароль')}</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-lg bg-gray-900 border border-gray-800 px-3 py-2.5 text-sm text-gray-100 focus:border-brand-500 focus:outline-hidden"
              required
            />
          </div>
        </div>

        <button
          type="submit"
          disabled={loading}
          className="w-full rounded-lg bg-brand-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50 transition-colors"
        >
          {loading ? t('Signing in\u2026', '\u0412\u0445\u043e\u0434\u2026') : t('Sign In', '\u0412\u043e\u0439\u0442\u0438')}
        </button>

        <div className="text-center text-xs text-gray-400">
          <div className="flex flex-wrap items-center justify-center gap-2">
            {t('Default:', 'По умолчанию:')}
            <span className="inline-flex items-center gap-2">
              {defaultButton('admin', t('Copy username', 'Скопировать логин'))}
              <span aria-hidden="true">/</span>
              {defaultButton('password', t('Copy password', 'Скопировать пароль'))}
            </span>
          </div>
          <p role="status" className={copyResult?.ok === false ? 'mt-2 text-red-700 dark:text-red-300' : 'sr-only'}>
            {copyResult && (copyResult.ok
              ? t('Copied', 'Скопировано') + ' ' + copyResult.value
              : t('Could not copy. Enter the value manually.', 'Не удалось скопировать. Введите значение вручную.'))}
          </p>
        </div>
      </form>
    </div>
  )
}
