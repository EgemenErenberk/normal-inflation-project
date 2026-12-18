import type { PreliminaryComparison } from './preliminaryInflation'

export function previewMonths(rows: PreliminaryComparison[], selected?: string, historyLatest?: PreliminaryComparison | null) {
  const available = rows.filter((row) => row.status !== 'unavailable')
    .sort((a, b) => b.current.localeCompare(a.current))
  const windowLatest = available.find((row) => row.monthly_pct != null) ?? available[0]
  const latest = historyLatest ?? windowLatest
  const current = available.find((row) => row.current === selected) ?? windowLatest
  return { available, latest, current, previous: available.find((row) => row.current === current?.previous) }
}

export function previewStatus(status: PreliminaryComparison['status'], closed?: boolean | null) {
  if (status === 'partial_window') return 'Ay içi · geçici sonuç'
  if (status === 'provisional') return closed ? 'Gözlem dönemi kapalı · öncü tahmin' : 'Tamamlanan ay · öncü tahmin'
  return 'Karşılaştırılabilir sonuç yok'
}

export function headlineLevelLabel(status: string, hasRecoveryDependencies = false) {
  return status === 'accepted_closed' ? 'Kabul edilen kapanış seviyesi'
    : status === 'provisional' && hasRecoveryDependencies ? 'Geçici seviye · doğrulanmamış veri kurtarmasına bağlı'
    : status === 'provisional' ? 'Geçici seviye · sonraki aya baz oluşturmaz' : 'Seviye kullanılamıyor'
}

export function headlineLevelReason(reason: string | null) {
  switch (reason) {
    case 'before_base': return 'Bu dönem araştırma endeksinin bazından önce.'
    case 'missing_link': return 'Bu ay için doğrulanmış aylık bağlantı bulunmuyor.'
    case 'policy_not_approved': return 'Araştırma endeksinin zincir yöntemi henüz onaylanmadı.'
    case 'policy_unreadable': return 'Bu yöntemin onaylı endeks politikası okunamadı.'
    case 'missing_link_evidence': return 'Karşılaştırmanın sepet ve yöntem kanıtı eksik.'
    case 'jevons_not_available': return 'Bu bağlantı için uzlaştırılmış Jevons sonucu bulunmuyor.'
    case 'missing_previous_level': return 'Bir önceki uygun kapanış seviyesi bulunmuyor.'
    case 'insufficient_coverage':
    case 'insufficient_basket_overlap': return 'Sepet kapsamı veya ortak kalem ağırlığı onaylı eşiğe ulaşmadı.'
    case 'closed_revision_requires_review': return 'Kapanan ay revizyonu yeniden inceleme gerektiriyor.'
    case 'policy_incompatible': return 'Ağırlık veya hesaplama yöntemi onaylı zincirle uyumlu değil.'
    case 'previous_year_weights': return 'Önceki yıl ağırlıklarıyla hesaplanan geçici tahmin endeks zincirine alınmaz.'
    default: return 'Bu ay için doğrulanabilir endeks seviyesi yok.'
  }
}
