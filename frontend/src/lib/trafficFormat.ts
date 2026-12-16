export function formatUptime(seconds?: number | null, ru = false): string {
  if (!seconds) return '—'
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = Math.floor(seconds % 60)
  if (ru) return h ? `${h} ч ${m} мин` : m ? `${m} мин ${s} с` : `${s} с`
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m ${s}s`
  return `${s}s`
}

export function formatBytes(bytes?: number | null, locale?: string): string {
  if (locale && bytes != null) {
    const unit = bytes >= 1e9 ? 3 : bytes >= 1e6 ? 2 : bytes >= 1e3 ? 1 : 0
    const suffix = locale === 'ru' ? ['Б', 'КБ', 'МБ', 'ГБ'] : ['B', 'KB', 'MB', 'GB']
    return (bytes / (1000 ** unit)).toLocaleString(locale, { maximumFractionDigits: unit === 3 ? 2 : 1 }) + ' ' + suffix[unit]
  }
  if (!bytes) return '—'
  if (bytes > 1e9) return `${(bytes / 1e9).toFixed(1)} GB`
  if (bytes > 1e6) return `${(bytes / 1e6).toFixed(1)} MB`
  return `${(bytes / 1e3).toFixed(0)} KB`
}
