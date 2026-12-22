const LOCALE = 'tr-TR'

const numberFormatters = new Map<string, Intl.NumberFormat>()

function getNumberFormatter(min: number, max: number) {
  const key = `${min}-${max}`
  let formatter = numberFormatters.get(key)
  if (!formatter) {
    formatter = new Intl.NumberFormat(LOCALE, {
      minimumFractionDigits: min,
      maximumFractionDigits: max,
    })
    numberFormatters.set(key, formatter)
  }
  return formatter
}

export function formatNumber(value: number | null | undefined, digits = 0) {
  if (value == null || !Number.isFinite(value)) return '—'
  return getNumberFormatter(digits, digits).format(displayValue(value, digits))
}

function displayValue(value: number, digits: number) {
  return Math.abs(value) < 0.5 * 10 ** -digits ? 0 : value
}

/** Turkish convention puts the percent sign first: %2,45 */
export function formatPercent(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(value)) return '—'
  const display = displayValue(value, digits)
  const abs = getNumberFormatter(digits, digits).format(Math.abs(display))
  return `${display < 0 ? '−' : ''}%${abs}`
}

export function formatSignedPercent(value: number | null | undefined, digits = 2) {
  const percent = formatPercent(value, digits)
  return value != null && Number.isFinite(value) && displayValue(value, digits) > 0 ? `+${percent}` : percent
}

export function formatPoints(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(value)) return '—'
  const display = displayValue(value, digits)
  const abs = getNumberFormatter(digits, digits).format(Math.abs(display))
  const sign = display > 0 ? '+' : display < 0 ? '−' : ''
  return `${sign}${abs} puan`
}

const currencyFormatter = new Intl.NumberFormat(LOCALE, {
  style: 'currency',
  currency: 'TRY',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

export function formatCurrency(value: number) {
  return currencyFormatter.format(value)
}

const compactFormatter = new Intl.NumberFormat(LOCALE, {
  notation: 'compact',
  maximumFractionDigits: 1,
})

export function formatCompact(value: number) {
  return compactFormatter.format(value)
}

const monthShort = new Intl.DateTimeFormat(LOCALE, { month: 'short', year: 'numeric' })
const monthLong = new Intl.DateTimeFormat(LOCALE, { month: 'long', year: 'numeric' })
const dateOptions = { day: '2-digit', month: 'short', year: 'numeric' } as const
const dateFormatter = new Intl.DateTimeFormat(LOCALE, dateOptions)
const calendarDateFormatter = new Intl.DateTimeFormat(LOCALE, { ...dateOptions, timeZone: 'UTC' })
const dateTimeFormatter = new Intl.DateTimeFormat(LOCALE, {
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

function parseYearMonth(period: string) {
  const [y, m] = period.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, 15))
}

export function formatPeriod(period: string, style: 'short' | 'long' = 'short') {
  return (style === 'short' ? monthShort : monthLong).format(parseYearMonth(period))
}

export function formatDate(iso: string) {
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(iso)
  return (dateOnly ? calendarDateFormatter : dateFormatter).format(new Date(iso))
}

export function formatDateTime(iso: string) {
  return dateTimeFormatter.format(new Date(iso))
}
