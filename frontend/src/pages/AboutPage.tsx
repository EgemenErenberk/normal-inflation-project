import { env } from '@/config/env'
import { Card, CardHeader } from '@/components/ui/Card'
import { PageIntro } from '@/components/layout/PageIntro'

const SECTIONS = [
  {
    title: 'Amaç',
    body: 'Enflasyon Analizi, Türkiye’de tüketici fiyatlarındaki değişimi ürün düzeyinde gözlemleyerek bağımsız, şeffaf ve tekrarlanabilir enflasyon göstergeleri üretmeyi amaçlayan bir araştırma platformudur.',
  },
  {
    title: 'Sınıflama',
    body: 'Ürünler COICOP 2018 (Bireysel Tüketimin Amaca Göre Sınıflandırması) standardına göre 13 ana harcama grubuna ve alt sınıflara eşlenir. Kategori ağırlıkları hane halkı tüketim harcaması yapısını temsil eder.',
  },
  {
    title: 'Ürün kimliği',
    body: 'Fiyat gözlemleri kaynak, standartlaştırılmış ürün adı ve fiyat birimiyle ürün serilerine bağlanır. Paket miktarı belirlenebildiğinde fiyatlar ortak birime çevrilir. Ürün serileri ilgili COICOP kalemine eşlenir.',
  },
]

const CALCULATION = [
  {
    title: 'Birincil yöntem · Jevons',
    body: 'Ardışık aylarda eşleşen ürünlerin fiyat oranları gözlem ve uç değer kontrollerinden geçirilir. Bir COICOP kaleminde pozitif oranların logaritmalarının ortalaması alınır, ardından üstel dönüşüm uygulanır. Kalem değişimleri TÜİK ağırlıklarıyla birleştirilir. Genel sonuç kategori sonuçlarıyla uzlaştırılır. Ortak kapsam, uygun kalemlerin ağırlık toplamının tam sepet ağırlığına oranıdır.',
  },
  {
    title: 'Deneysel yöntem · RMS',
    body: 'RMS, aynı eşleşmelerden gelen fiyat oranlarının karelerini ortalar ve karekökünü alır. Büyük fiyat artışlarına daha duyarlıdır. Kategoriler Jevons ile hesaplandığı için RMS genel tahmini onlardan türetilmez. TÜİK sonucuna yakınlık tek başına yöntem kalitesini göstermez.',
  },
  {
    title: 'Araştırma endeksleri',
    body: 'Her yöntem kendi onaylı aylık oranlarını Ekim 2026 = 100 bazına zincirler. Sepet kapsamı açıklanır. Ay içi endeks seviyeleri geçicidir ve sonraki aya dayanak oluşturmaz. Bu göstergeler bağımsız araştırma tahminleridir.',
  },
  {
    title: 'Tam sepet endeksi',
    body: 'Kalem düzeyindeki ürün fiyat oranları geometrik ortalamayla (Jevons) birleştirilir. Kalem endeksleri sepet ağırlıklarıyla toplanır. Genel endeks, sepetin tamamı için baz dönemine bağlı sonuç oluştuğunda gösterilir. Yıllık değişim için 12 ay önceki karşılaştırılabilir endeks gerekir.',
  },
]

export function AboutPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageIntro
        heading="h1"
        title="Hakkında"
        description="Platformun amacı, kullanılan sınıflama ve hesaplama yöntemi hakkında özet bilgi."
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-4 lg:col-span-2">
          {SECTIONS.map((s) => (
            <Card key={s.title} className="p-5">
              <h2 className="text-sm font-semibold text-navy">{s.title}</h2>
              <p className="mt-2 text-sm leading-relaxed text-muted text-pretty">{s.body}</p>
            </Card>
          ))}
          <Card className="p-5">
            <h2 className="text-sm font-semibold text-navy">Hesaplama</h2>
            {CALCULATION.map((method) => (
              <div key={method.title} className="mt-3">
                <h4 className="text-sm font-medium text-navy">{method.title}</h4>
                <p className="mt-1 text-sm leading-relaxed text-muted text-pretty">{method.body}</p>
              </div>
            ))}
          </Card>
        </div>
        <Card className="h-fit">
          <CardHeader title="Teknik Durum" />
          <dl className="divide-y divide-border text-sm">
            {[
              { k: 'Veri modu', v: env.useMockData ? 'Demo (mock) veri' : 'Canlı API' },
              { k: 'API adresi', v: env.apiBaseUrl },
              { k: 'Sınıflama', v: 'COICOP 2018' },
              { k: 'Para birimi', v: 'Türk lirası (TRY)' },
            ].map((row) => (
              <div key={row.k} className="flex items-center justify-between gap-3 px-5 py-3">
                <dt className="text-muted">{row.k}</dt>
                <dd className="num truncate text-right text-xs font-medium text-navy">{row.v}</dd>
              </div>
            ))}
          </dl>
          <p className="border-t border-border px-5 py-3 text-xs leading-relaxed text-subtle">
            Gerçek verilere geçmek için <code className="num text-ink">VITE_USE_MOCK_DATA=false</code> ve{' '}
            <code className="num text-ink">VITE_API_BASE_URL</code> değişkenlerini tanımlayın.
          </p>
        </Card>
      </div>
    </div>
  )
}
