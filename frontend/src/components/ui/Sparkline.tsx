import { useId } from 'react'

interface SparklineProps {
  data: (number | null)[]
  width?: number
  height?: number
  color?: string
  fill?: boolean
  className?: string
}

/** Lightweight SVG sparkline – avoids mounting a full chart for tiny trend hints. */
export function Sparkline({ data, width = 96, height = 28, color = 'var(--color-navy)', fill = true, className }: SparklineProps) {
  const gradientId = useId()
  const values = data.filter((value): value is number => value !== null)
  if (!values.length) return null

  const min = Math.min(...values)
  const span = Math.max(...values) - min || 1
  const pad = 2
  const step = (width - pad * 2) / Math.max(data.length - 1, 1)
  const points = data.map((value, i) => value === null ? null : [
    pad + i * step, pad + (height - pad * 2) * (1 - (value - min) / span),
  ] as const)
  const line = points.map((point, i) => point ? `${points[i - 1] ? 'L' : 'M'}${point[0]},${point[1]}` : '').join(' ')
  const first = points[0]
  const last = points.at(-1)
  const area = fill && first && last && values.length === points.length && points.length > 1
    ? `${line} L${last[0]},${height} L${first[0]},${height} Z` : null

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className={className} aria-hidden="true">
      {area && (
        <>
          <defs>
            <linearGradient id={gradientId} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.14} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <path d={area} fill={`url(#${gradientId})`} />
        </>
      )}
      <path d={line} fill="none" stroke={color} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
      {points.map((point, i) => point && (!points[i + 1] || !points[i - 1]) &&
        <circle key={i} cx={point[0]} cy={point[1]} r={2} fill={color} />)}
    </svg>
  )
}
