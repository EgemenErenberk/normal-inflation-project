import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { PriceObservation } from '@/types'
import { formatCurrency, formatDate, formatNumber, formatSignedPercent } from '@/lib/format'
import { CHART_COLORS, ChartTooltip, axisTickStyle } from './ChartTooltip'

const shortDate = new Intl.DateTimeFormat('tr-TR', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const longDate = new Intl.DateTimeFormat('tr-TR', { day: 'numeric', month: 'short', year: '2-digit', timeZone: 'UTC' })

export function PriceHistoryChart({ data, unit }: { data: PriceObservation[]; unit: string }) {
  const first = data[0]?.price ?? 0
  const times = data.map(({ date }) => Date.parse(date))
  const labels = data[0]?.date.slice(0, 4) === data.at(-1)?.date.slice(0, 4) ? shortDate : longDate
  const points: Array<{ time: number; price: number | null; date?: string }> = []
  data.forEach((row, i) => {
    // A chart-only break has no observation date or price. Keep sparse series proportional to elapsed time.
    if (i && times[i] - times[i - 1] > 86_400_000) {
      points.push({ time: (times[i - 1] + times[i]) / 2, price: null })
    }
    points.push({ ...row, time: times[i] })
  })

  return (
    <div className="h-64 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={points} margin={{ top: 8, right: labels === shortDate ? 26 : 38, left: 4, bottom: 4 }}>
          <defs>
            <linearGradient id="price-fill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor={CHART_COLORS.accent} stopOpacity={0.16} />
              <stop offset="100%" stopColor={CHART_COLORS.accent} stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke={CHART_COLORS.grid} />
          <XAxis
            dataKey="time"
            type="number"
            domain={['dataMin', 'dataMax']}
            ticks={times}
            tickFormatter={(time: number) => labels.format(time)}
            interval="preserveStartEnd"
            minTickGap={12}
            tick={axisTickStyle}
            tickLine={false}
            axisLine={{ stroke: CHART_COLORS.grid }}
            tickMargin={8}
          />
          <YAxis
            tickFormatter={(v: number) => `₺${formatNumber(v, 0)}`}
            tick={axisTickStyle}
            tickLine={false}
            axisLine={false}
            width={60}
            domain={['auto', 'auto']}
          />
          <Tooltip
            cursor={{ stroke: CHART_COLORS.muted }}
            content={({ active, payload }) => {
              const row = payload?.[0]?.payload as PriceObservation | undefined
              if (!row?.date || row.price == null) return null
              return (
                <ChartTooltip
                  active={active}
                  title={formatDate(row.date)}
                  rows={[{ label: `Fiyat (${unit})`, value: formatCurrency(row.price), color: CHART_COLORS.accent }]}
                  footer={first ? `İlk gözleme göre ${formatSignedPercent(((row.price - first) / first) * 100)}` : undefined}
                />
              )
            }}
          />
          <Area
            type="linear"
            connectNulls={false}
            dot={{ r: 2, fill: CHART_COLORS.accent }}
            dataKey="price"
            stroke={CHART_COLORS.accent}
            strokeWidth={2}
            fill="url(#price-fill)"
            isAnimationActive={false}
            activeDot={{ r: 4, strokeWidth: 2, stroke: '#fff' }}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
