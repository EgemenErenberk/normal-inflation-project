import type { HeadlineSeriesPoint } from './preliminaryInflation'

export function selectResearchSeries<T extends HeadlineSeriesPoint>(
  months: { primary: T; alternative: T }[], role: 'primary' | 'alternative',
) {
  return months.map((month) => month[role])
}

function nextMonth(period: string) {
  const [year, month] = period.split('-').map(Number)
  return month === 12 ? `${year + 1}-01` : `${year}-${String(month + 1).padStart(2, '0')}`
}

export function headlineChartData(points: HeadlineSeriesPoint[]) {
  return points.map((point, index) => {
    const next = points[index + 1]
    const closed = point.status === 'accepted_closed' ? point.level : null
    // Repeat the preceding closed point only as the start of a dashed segment.
    const startsProvisional = closed !== null && next?.status === 'provisional'
      && next.level !== null && next.period === nextMonth(point.period)
    return {
      ...point,
      closed,
      provisional: point.status === 'provisional' || startsProvisional ? point.level : null,
    }
  })
}
