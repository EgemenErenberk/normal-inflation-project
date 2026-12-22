import { Link } from 'react-router-dom'
import { env } from '@/config/env'

const sections = [
  { id: 'olcum', title: 'Neyi ölçüyoruz?' },
  { id: 'hesaplama', title: 'Aylık değişim nasıl hesaplanır?' },
  { id: 'sepet', title: 'Sepet, kapsam ve katkı' },
  { id: 'endeks', title: 'Araştırma endeksi' },
  { id: 'sinirlar', title: 'Kaynaklar ve sınırlamalar' },
]

export function AboutPage() {
  return <article className="space-y-7">
    <header className="rounded-2xl border border-border bg-surface-muted px-5 py-7 sm:px-8 sm:py-9">
      <h1 className="text-3xl leading-tight font-semibold tracking-tight text-navy sm:text-4xl">Metodoloji ve hakkımızda</h1>
      <p className="mt-3 max-w-2xl text-sm leading-relaxed text-muted">
        Enflasyon Analizi, Türkiye’de tüketici fiyatlarındaki değişimi ürün düzeyinde izleyen bağımsız bir araştırma platformudur.
        Yayımlanan göstergeler araştırma amaçlıdır.
      </p>
    </header>
    <div className="grid items-start gap-5 lg:grid-cols-[15rem_minmax(0,1fr)] lg:gap-8">
      <nav aria-label="Metodoloji bölümleri" className="rounded-xl border border-border bg-surface p-4">
        <p className="mb-2 text-sm font-semibold">Bu sayfada</p>
        <ul className="flex flex-wrap gap-x-4 gap-y-1 lg:block">
          {sections.map((section) => <li key={section.id}>
            <a href={`#${section.id}`} className="footer-link inline-block py-1.5 text-sm">{section.title}</a>
          </li>)}
        </ul>
      </nav>
      <div className="min-w-0 max-w-3xl divide-y divide-border rounded-xl border border-border bg-surface">
        <section id="olcum" className="space-y-3 p-5 sm:p-7">
          <h2 className="text-xl font-semibold tracking-tight">{sections[0].title}</h2>
          <p className="text-sm leading-relaxed text-muted">
            Ölçüm, aynı ürünün karşılaştırılabilir fiyat gözlemlerine dayanır. Kaynak, standartlaştırılmış ürün adı ve fiyat birimi
            gözlemleri bir ürün serisine bağlar. Paket miktarı belirlenebildiğinde hesaplama ortak birimden yararlanır.
            Ürünler, COICOP 2018 sınıflamasının 13 ana harcama grubuna ve alt kalemlerine eşlenir.
          </p>
          <p className="text-sm leading-relaxed text-muted">
            <Link className="footer-link" to="/fiyatlar">Fiyat analizi</Link> belirli mağaza ve ürün gözlemlerini gösterir.
            Kalem enflasyonu ise eşleştirilen birden fazla gözlemin birleşik değişimidir.
          </p>
        </section>
        <section id="hesaplama" className="space-y-3 p-5 sm:p-7">
          <h2 className="text-xl font-semibold tracking-tight">{sections[1].title}</h2>
          <p className="text-sm leading-relaxed text-muted">
            Ardışık iki ayda eşleşen ürünlerin fiyat oranları gözlem ve uç değer kontrollerinden geçer.
            Jevons yöntemi bir kalemin geçerli fiyat oranlarını geometrik ortalamayla birleştirir.
            Bu çalışma, değişimi oranlar üzerinden özetlediği ve genel sonuç kategori katkılarıyla uzlaştırılabildiği için Jevons’u birincil yöntem olarak kullanır.
          </p>
          <details className="rounded-control border border-border bg-surface-muted px-3 py-2 text-sm">
            <summary className="min-h-8 cursor-pointer py-1 font-semibold text-accent">Deneysel RMS hangi farkı ölçer?</summary>
            <p className="py-2 leading-relaxed text-muted">
              RMS, geçerli fiyat oranlarının kareli ortalamasıdır ve büyük oranlara daha duyarlıdır.
              Deneysel karşılaştırma olarak yayımlanır. Kategori katkıları, genel Jevons sonucuyla birlikte yorumlanır.
              Resmî TÜFE’ye yakınlık tek başına bir yöntemin geçerliliğini kanıtlamaz.
            </p>
          </details>
        </section>
        <section id="sepet" className="space-y-3 p-5 sm:p-7">
          <h2 className="text-xl font-semibold tracking-tight">{sections[2].title}</h2>
          <p className="text-sm leading-relaxed text-muted">
            Geçerli kalem değişimleri harcama ağırlıklarıyla birleştirilir. Resmî referans ağırlıkları harcama gruplarına aittir.
            Yedi haneli kalemlerin payları bu ağırlıklardan dağıtılır. Kapsanan ağırlık, iki ayda da karşılaştırılabilen kısmı gösterir.
            Normalize katkı ağırlığı, bu kısmın karşılaştırılabilir genel sepet içindeki payıdır.
          </p>
          <p className="text-sm leading-relaxed text-muted">
            Eksik gözlem veya geçersiz eşleşme kapsamı düşürür. Yayınlar kullanılan ağırlık payını açıklar.
            Yüzde değişim, fiyat hareketinin büyüklüğünü gösterir. Yüzde puan katkı, o hareketin kalemin ağırlığıyla birlikte
            genel Jevons sonucunu ne kadar etkilediğini gösterir.
          </p>
          <Link className="footer-link text-sm" to="/kategoriler">Kategori karşılaştırmasını incele</Link>
        </section>
        <section id="endeks" className="space-y-3 p-5 sm:p-7">
          <h2 className="text-xl font-semibold tracking-tight">{sections[3].title}</h2>
          <p className="text-sm leading-relaxed text-muted">
            Araştırma endeksi, ilan edilen baz dönemi 100 kabul eder ve politika koşullarını karşılayan aylık bağlantılarla ilerler.
            Baz dönem ve kapsam ilgili grafikte gösterilir. Ay içi sonuç, yeni fiyatlar ve doğrulamalar geldikçe değişebilir.
            Geçici seviyeler, kapanmış ve kabul edilmiş seviyelerden ayrı işaretlenir. Doğrulanmamış kurtarmalara dayanan geçici
            bağlantılar bu sınırlamayı sonraki geçici seviyelere taşır.
          </p>
          <p className="text-sm leading-relaxed text-muted">
            Tam sepet endeksi için baz döneme bağlanan tam kapsamlı hesap gerekir. Yıllık değişim için
            12 ay önceki karşılaştırılabilir endeks kullanılır. Araştırma endeksi, resmî TÜFE yayınının yerini tutmaz.
          </p>
          {env.preliminaryDashboard && <Link className="footer-link text-sm" to="/arastirma">Araştırma yayımlarını incele</Link>}
        </section>
        <section id="sinirlar" className="space-y-3 p-5 sm:p-7">
          <h2 className="text-xl font-semibold tracking-tight">{sections[4].title}</h2>
          <p className="text-sm leading-relaxed text-muted">
            Kaynakların sıklığı ve ürün kapsamı farklıdır. Gözlem kesimi, hesaplama zamanı ve başarılı veri alımı ayrı olaylardır.
            Bir aktarımın başarılı olması tüm fiyatların veya kataloğun eksiksiz olduğunu göstermez.
          </p>
          <p className="text-sm leading-relaxed text-muted">
            Etkin Jevons politikası iç değerlendirme kaydı içerir. Bağımsız akademik onay doğrulanmamıştır.
            Sonuçlar veri kapsamı, sepet ağırlıkları ve ürün eşleştirmeleriyle birlikte değerlendirilmelidir.
          </p>
          <Link className="footer-link text-sm" to="/kaynaklar">Veri kaynaklarını incele</Link>
        </section>
      </div>
    </div>
  </article>
}
