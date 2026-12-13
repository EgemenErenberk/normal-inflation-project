import type { DateRangePreset } from '../types'

export const previewPeriods = {
  '3M': 3, '6M': 6, '1Y': 12, '2Y': 24, '3Y': 36,
} as const

export function previewPeriodMonths(preset: DateRangePreset) {
  return preset === 'ALL' ? 36 : previewPeriods[preset]
}

export function previewChartStart(end: string, preset: DateRangePreset) {
  const [year, month] = end.split('-').map(Number)
  const ordinal = year * 12 + month - previewPeriodMonths(preset)
  return `${Math.floor(ordinal / 12)}-${String(ordinal % 12 + 1).padStart(2, '0')}`
}

export const periodReason: Record<string, string> = {
  missing_months: 'Bu dönem için yeterli kesintisiz aylık geçmiş henüz yok.',
  no_validated_index: 'Bu dönem için karşılaştırılabilir, doğrulanmış bir endeks dizisi yok.',
  incompatible_index: 'Dönemlerin endeks bazı, yöntem veya ağırlıkları uyumlu değil.',
  invalid_chain: 'Bir önceki bağlantı eksik veya revize edildi. Endeks zinciri yeniden doğrulanmalı.',
  partial_window: 'Dönem tamamlanmadığı için birikimli değişim hesaplanamıyor.',
  no_comparable_items: 'Karşılaştırılabilir sepet sonucu bulunmuyor.',
}
