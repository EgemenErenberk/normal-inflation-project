import type { CategoryInflation, CoicopCode, DateRange, InflationPoint, KpiMetric } from '@/types'
import { addMonths, monthsBetween } from '@/lib/utils'
import { ApiError, apiGet } from './apiClient'

interface CategoryReference {
  code: string
  name: string
  weight: number
}

interface InflationResult {
  basePeriod: string | null
  series: InflationPoint[]
}

export const readCategoryReference = (parent?: string) =>
  apiGet<CategoryReference[]>('/category-reference', { parent })

const readSeries = (range: DateRange, category = 'headline') =>
  apiGet<InflationResult>('/inflation', { start: range.start, end: range.end, category })

function chartSeries({ series }: InflationResult, range: DateRange): InflationPoint[] {
  if (!series.length) return []
  const byPeriod = new Map(series.map((point) => [point.period, point]))
  return Array.from({ length: monthsBetween(range.start, range.end) + 1 }, (_, i) => {
    const period = addMonths(range.start, i)
    return byPeriod.get(period) ?? { period, index: null, monthly: null, annual: null }
  })
}

function coverage(result: InflationResult, point: InflationPoint | undefined) {
  return {
    basePeriod: result.basePeriod,
    period: point?.period,
    weight: point?.coverage_pct ?? null,
    missingGroups: point?.missing_groups ?? [],
  }
}

function referencePoint(result: InflationResult) {
  return result.series.filter((point) => (point.coverage_pct ?? 0) > 0).at(-1) ?? result.series.at(-1)
}

function categoryRow(reference: CategoryReference, result: InflationResult, range: DateRange, period?: string) {
  const point = result.series.find((entry) => entry.period === period)
  const previous = period && result.series.find((entry) => entry.period === addMonths(period, -1))
  return {
    ...reference,
    shortName: reference.name,
    monthly: point?.monthly ?? null,
    annual: point?.annual ?? null,
    annualChange: point?.annual != null && previous && previous.annual != null ? point.annual - previous.annual : null,
    contribution: null,
    trend: chartSeries(result, range).map((entry) => entry.annual),
  }
}

export async function getLiveSummary(range: DateRange) {
  const previousPeriod = addMonths(range.start, -1)
  const extended = await readSeries({ ...range, start: previousPeriod })
  const result = { ...extended, series: extended.series.filter((entry) => entry.period >= range.start) }
  const point = referencePoint(result)
  const trend = chartSeries(result, range)
  const startIndex = extended.series.find((entry) => entry.period === previousPeriod)?.index
  const cumulative = (index: number | null | undefined) =>
    index != null && startIndex != null && startIndex > 0 ? 100 * (index / startIndex - 1) : null
  const previous = point && extended.series.find((entry) => entry.period === addMonths(point.period, -1))
  const delta = (key: 'annual' | 'monthly') => {
    const value = point?.[key]
    const prior = previous?.[key]
    return value != null && prior != null ? value - prior : null
  }
  const cards: Omit<KpiMetric, 'changeUnit'>[] = [
    { id: 'cumulative', label: 'Seçili dönem değişimi', value: cumulative(point?.index), unit: 'percent', trend: trend.map((entry) => cumulative(entry.index)), comparisonLabel: 'Dönem başlangıcından önceki aya göre', change: null, higherIsWorse: true },
    { id: 'monthly', label: 'Aylık değişim', value: point?.monthly ?? null, unit: 'percent', trend: trend.map((entry) => entry.monthly), comparisonLabel: 'Bir önceki aya göre', change: delta('monthly'), higherIsWorse: true },
    { id: 'annual', label: 'Yıllık değişim', value: point?.annual ?? null, unit: 'percent', trend: trend.map((entry) => entry.annual), comparisonLabel: point?.annual == null ? '12 ay önceye ait karşılaştırılabilir değer bulunmuyor.' : 'Bir yıl önceye göre', change: delta('annual'), higherIsWorse: true },
    { id: 'tracked-products', label: 'Takip edilen ürün', value: null, unit: 'count', trend: [], comparisonLabel: 'Endekse giren ürün adedi API’de bulunmuyor.', change: null, higherIsWorse: false },
    { id: 'index', label: 'Genel endeks seviyesi', value: point?.index ?? null, unit: 'count', trend: trend.map((entry) => entry.index), comparisonLabel: 'Baz dönem = 100', change: null, higherIsWorse: false },
  ]
  const metrics: KpiMetric[] = cards.map((metric) => ({ ...metric, changeUnit: 'pp' }))
  return { asOf: point?.period ?? null, isDemo: false, metrics, coverage: coverage(result, point) }
}

export async function getLiveTrend(range: DateRange) {
  return chartSeries(await readSeries(range), range)
}

export async function getLiveCategories(range: DateRange): Promise<CategoryInflation[]> {
  const [head, references] = await Promise.all([readSeries(range), readCategoryReference()])
  const period = referencePoint(head)?.period
  return Promise.all(references.map(async (ref) => ({
    ...categoryRow(ref, await readSeries(range, ref.code), range, period),
    code: ref.code as CoicopCode,
  })))
}

export async function getLiveCategory(code: string, range: DateRange) {
  const root = code.slice(0, 2)
  const [result, main, descendants, head] = await Promise.all([
    readSeries(range, code), readCategoryReference(), readCategoryReference(root), readSeries(range),
  ])
  const reference = [...main, ...descendants].find((ref) => ref.code === code)
  if (!reference) throw new ApiError('Kategori bulunamadı.', 404)
  const period = referencePoint(head)?.period
  const point = result.series.find((entry) => entry.period === period)
  const children = descendants.filter((ref) => ref.code.startsWith(code) && ref.code.length === code.length + 1)
  const subcategories = await Promise.all(children.map(async (ref) => ({
    ...ref,
    annual: (await readSeries(range, ref.code)).series.find((entry) => entry.period === period)?.annual ?? null,
  })))
  return {
    ...categoryRow(reference, result, range, period),
    index: point?.index ?? null,
    coverage: coverage(result, point),
    series: chartSeries(result, range),
    subcategories,
  }
}
