import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { formatDate, formatNumber, formatPercent, formatPeriod } from '@/lib/format'
import type { HeadlineSeriesPoint } from '@/services/preliminaryInflation'
import { headlineChartData } from '@/services/headlineChart'
import { headlineLevelLabel, headlineLevelReason } from '@/services/previewPresentation'
import { CHART_COLORS, ChartLegend, ChartTooltip, axisTickStyle } from './ChartTooltip'

export function HeadlineSeriesChart({ points, methodLabel }: { points: HeadlineSeriesPoint[]; methodLabel: string }) {
  const data = headlineChartData(points)
  return <div className="space-y-3">
    <ChartLegend items={[
      { label: 'Kabul edilen kapanış', color: CHART_COLORS.navy },
      { label: 'Geçici seviye', color: CHART_COLORS.accent, dashed: true },
    ]} />
    <div className="h-64 w-full sm:h-72">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 12, right: 30, bottom: 6, left: 0 }}>
          <CartesianGrid vertical={false} stroke={CHART_COLORS.grid} />
          <XAxis dataKey="period" tickFormatter={(month: string) => formatPeriod(month)}
            tick={axisTickStyle} minTickGap={24} tickMargin={8} />
          <YAxis domain={['auto', 'auto']} tickFormatter={(value: number) => formatNumber(value, 2)}
            tick={axisTickStyle} tickLine={false} axisLine={false} width={58} />
          <Tooltip filterNull={false} content={({ active, label }) => {
            const point = points.find((row) => row.period === label)
            if (!point) return null
            return <ChartTooltip active={active} title={`${formatPeriod(point.period, 'long')} · ${methodLabel}`}
              rows={[
                { label: 'Endeks seviyesi', value: formatNumber(point.level, 2), color: CHART_COLORS.navy },
                { label: 'Ortak kapsam', value: formatPercent(point.coverage_pct), color: CHART_COLORS.muted },
                { label: 'Veri kesimi', value: point.observation_cutoff ? formatDate(point.observation_cutoff) : '—', color: CHART_COLORS.muted },
                ...(point.recovery_dependencies?.length ? [{
                  label: 'Doğrulanmamış kurtarmalar',
                  value: point.recovery_dependencies.map((run) => `${run.schema_name} ${run.failed_run_id} → ${run.recovery_run_id}`).join(' · '),
                  color: CHART_COLORS.accent,
                }] : []),
              ]}
              footer={point.status === 'unavailable' ? headlineLevelReason(point.reason)
                : headlineLevelLabel(point.status, !!point.recovery_dependencies?.length)} />
          }} />
          <Line type="linear" dataKey="closed" stroke={CHART_COLORS.navy} strokeWidth={2}
            connectNulls={false} dot={{ r: 3 }} isAnimationActive={false} />
          <Line type="linear" dataKey="provisional" stroke={CHART_COLORS.accent} strokeWidth={2}
            strokeDasharray="6 4" connectNulls={false} dot={{ r: 3 }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  </div>
}
