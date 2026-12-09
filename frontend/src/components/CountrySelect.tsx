import { useMemo } from 'react'
import { SearchableSelect } from './SearchableSelect'
import { useT } from '@/hooks/useT'
import { useAppStore } from '@/store'
import { COUNTRY_CODES, countryFlag, countryName } from '@/lib/countries'

/**
 * ISO-3166 country picker, searchable by name or code.
 *
 * The regulatory domain decides which channels and power levels the radio may
 * use, and getting it wrong produces silence rather than an error — hostapd
 * comes up with no usable channels. A two-letter text box asks the operator to
 * recall that "DE" is Germany and, worse, accepts any two letters at all.
 *
 * Names come from the browser's own `Intl.DisplayNames`, so they are localised
 * without shipping a translation table, and flags are derived from the code
 * itself (regional indicator characters). No dependency, no list to maintain.
 */
export function CountrySelect({
  value, onChange, id,
}: {
  value: string
  onChange: (code: string) => void
  id?: string
}) {
  const t = useT()
  const lang = useAppStore((s) => s.lang)
  const options = useMemo(() => COUNTRY_CODES
    .map(code => ({ code, name: countryName(code, lang) }))
    .sort((a, b) => a.name.localeCompare(b.name, lang))
    .map(({ code, name }) => ({ value: code, label: `${countryFlag(code)} ${name} · ${code}` })), [lang])

  return <SearchableSelect
    id={id} value={value} onChange={onChange} options={options}
    placeholder={value || t('Select a country…', 'Выберите страну…')}
    searchPlaceholder={t('Search by name or code', 'Поиск по названию или коду')}
    className="w-full rounded-lg bg-gray-950 border border-gray-800 px-3 py-2 text-sm text-gray-100 hover:border-gray-700"
  />
}
