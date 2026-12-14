# Jevons ve RMS araştırma göstergeleri

## Hesaplama denetimi

Günlük gözlemler paket birimi ve ürün kimliği kurallarıyla normalize edilir. Artımlı motor aylık ürün fiyatlarını ve dönem eşleşmelerini Parquet olarak saklar. Yayın katmanı aynı SQLite taramasında pozitif, geçerli ve uç değer filtresini geçen fiyat oranlarının logaritma ve kare ortalamalarını çıkarır. Önceki genel karşılaştırma RMS kalem oranlarını kullanırken kategoriler geometrik kalem oranlarını kullanıyordu. [D-01 notu](methodology.md) Jevons’u önerir. Ayrı bir spec v0.5 dosyası bu checkout’ta bulunmadı.

Jevons her kalemde exp(mean(log(r))), RMS sqrt(mean(r²)) kullanır. TÜİK tablosundaki koşullu ağırlıklar hiyerarşide bir kez normalize edilir. Kalem değişimleri etkin ortak ağırlıklarla aritmetik olarak toplanır. Ortak kapsam, etkin ağırlık toplamının tam sepet ağırlığına oranıdır. Jevons başlığı kategorilerdeki kalem kimlikleri, ağırlıkları, oranları, kapsamı ve ağırlıklı kategori toplamıyla doğrulanır. Tolerans yüzde puan cinsinden 1e-10 mutlak ve 1e-12 bağıl toleranstır. Kategori geçerli kalem içermiyorsa pay ve paydaya katkısı olmaz. Köprü bağlantısı veya başka bir nedenle uygun kalem kümeleri ayrışıyorsa Jevons değeri boş kalır. RMS büyük pozitif fiyat oranlarına daha duyarlıdır. Resmî TÜFE’ye sayısal yakınlık yöntem doğrulaması için yeterli değildir.

## API ve dönem durumları

- GET /api/v1/preview/comparisons mevcut RMS method ve monthly_pct alanlarını korur. Yeni jevons nesnesi eklenir. Kategori endpoint’leri Jevons kalır.
- GET /api/v1/preview/history/research-series?start=2026-10&end=2026-12 ay başına primary (Jevons) ve alternative (RMS) döndürür. Yöntem sürümü, aylık oran, endeks seviyesi, kapsam, etkin ağırlık, kalem sayısı, kesim, revizyon, kabul zamanı ve eksiklik gerekçesi göstergeye bağlıdır. headline-level ve headline-series RMS anlamını korur.
- GET /api/v1/preview/history/period?end=2026-12&months=3&method=jevons Jevons birikimli değişimini ister. Varsayılan yöntem eski RMS sözleşmesini korur. Kategori istekleri kendi serilerini kullanır.
- observation_status gözlem döneminin kapanmasını, status endeks bağlantısının kabulünü belirtir. Kapanmış bir ayın öncü aylık tahmini ile kabul edilmiş endeks seviyesi birlikte bulunabilir. Geçici seviye sonraki aya dayanak olamaz.
- Eski RMS politikası PRELIMINARY_HEADLINE_POLICY_PATH ile geçerli kalır. Jevons için bağımsız incelemeyle hazırlanmış method=jevons ve base_period=2026-10 içeren politika PRELIMINARY_JEVONS_POLICY_PATH üzerinden tanımlanır. Onaylı sözleşme ve ağırlık özetleri kanıtla eşleşmelidir. Politika yoksa zincir seviyesi boş kalır. İki serinin de Ekim 2026 = 100 bazı ilk kapanmış bağlantı doğrulanınca gösterilir.

## Hazırlık ve geçmiş geçişi

Önce checkout, çalışan servis, aktif bundle, engine/archive kimlikleri, cutoff ve disk başlığını denetleyin. Kullanılabilecek komutlar git status --short, git rev-parse HEAD, df -h ve systemctl --user cat inflation-publication.service inflation-publication.timer. Aktif dashboard, history, politika ve current.json dosyalarını kısıtlı izinlerle yedekleyin ve SHA-256 özetlerini kaydedin. PostgreSQL şeması, gözlem arşivi ve engine checkpoint’leri için migration gerekmez.

Her kabul edilmiş legacy export için aşağıdaki komutları izole kopyalar üzerinde çalıştırın.

```bash
python -m backend.app.services.jevons_headline "$legacy_export" "$staging/jevons-export.json"
python -m backend.app.services.preliminary_history \
  --export "$staging/jevons-export.json" --history "$staging/history.json" --enrich-jevons
```

Araç yalnız eksiksiz kategori kalemleri ve eşleşen RMS sepet kanıtı varsa Jevons bağlantısını yeniden kurar. Import, aynı hesaplama anındaki eklemenin eski sonucu değiştirmediğini ve kaynak kanıtıyla birebir eşleştiğini doğrular. Eski RMS revizyonu ve onayı korunur. Kanıt eksikse ilgili ay boş kalır. Bir sonraki en küçük adım, yalnız o ayın uyumlu committed engine sürümündeki aylık ürün Parquet’lerinden export almaktır. Ham veri ancak bu ara çıktılar da yoksa değerlendirilir. Geçişte yeni bir rollover root kullanarak zenginleştirilmiş history kopyasını bootstrap girdisi yapın. Aktif versions dizinindeki dosyaları yerinde düzenlemeyin. Ayrı indeks inceleme belgesi gerektiren export yeni byte özeti için bağımsız incelemeye tabi kalır.

## Otomasyon ve devreye alma

Wrapper’da INFLATION_PUBLICATION_MODE=research seçildiğinde ortak flock altında tek artımlı hesaplama ve tek preview export çalışır. Mevcut publish-preliminary doğrulamaları ve atomik bundle aktivasyonu kullanılır. Varsayılan official yolu ve resmî yayın denetimi korunur. Sunucuda ayrı preview işi zaten varsa o işte aynı checkout’tan export almak yeterlidir. İkinci timer eklemeyin. Kapanışta mevcut preliminary_rollover activate ve drift inceleme süreci geçerlidir. Sonraki ağırlık yılı bağımsız doğrulanmış dosya gerektirir.

Operatör onayından sonra aşağıdaki adımları uygulayın.

1. İncelenen commit’i ayrı checkout’a alın ve mevcut backend bağımlılıklarıyla test edin. Gerçek veri ayarlarıyla frontend derleyin.
2. İzole bundle ve port üzerinde aşağıdaki istekleri doğrulayın. Aynı cutoff için eski RMS yanıtını, 13 kategoriyi ve iki seri durumunu karşılaştırın.
3. Backend için PRELIMINARY_ROLLOVER_ROOT ve onaylı politika yollarını ayarlayın. Wrapper kullanılıyorsa INFLATION_CODE_ROOT, INFLATION_RESEARCH_ROOT, mevcut pencereye uygun INFLATION_BASE ve bootstrap için INFLATION_ACTIVE_EXPORT, INFLATION_ACTIVE_STATE ile isteğe bağlı INFLATION_ACTIVE_HISTORY tanımlayın.
4. Mevcut yayın mekanizmasıyla backend ve frontend’i aynı sürümden yayınlayın. Yalnız ayrıca onaylandıysa mevcut servisi yeniden yükleyin. Cgroup, disk ve scratch limitleri korunur.
5. Yayın sonrasında aynı istekleri, grafik seçicisini, API hata durumunu ve logları kontrol edin.

```bash
cd frontend
npm ci
VITE_PRELIMINARY_DASHBOARD=true VITE_USE_MOCK_DATA=false npm run build
curl -fsS "$API/api/v1/preview/history/research-series?start=2026-10&end=2026-12"
curl -fsS "$API/api/v1/preview/comparisons?start=2026-11&end=2026-12"
curl -fsS "$API/api/v1/preview/categories?start=2026-10&end=2026-12"
```

Geri dönüşte önceki frontend/backend sürümünü ve rollover root ayarını geri yükleyin. Aynı root içindeki yayını geri almak için python -m backend.app.services.preliminary_rollover rollback --root "$root" --version "$known_good_version" kullanın. Eski kod için önceki bundle seçilmelidir. Üretim arşivi, veri ve checkpoint’ler korunur.

## Ölçüm sınırları

Yerel 4 Aralık 2026 artifact setinde 13 Parquet ve 1.427.911 aylık ürün satırı SQLite’a bir kez alındı. Mevcut istatistik, karşılaştırma ve kategori akışı 14,69 saniye sürdü. SQLite dosyası 183,16 MiB ve süreç tepe RSS’i 164,98 MiB idi. Bu kesimde uygun ortak kalem çıkmadı. Boş sepet için seçim ve uzlaştırma yaklaşık 1,57 ms/ay sürdü. Ayrı sentetik testte 13 kategoride 546 geçerli kalemin uzlaştırması 500 tekrarın medyanında 0,62 ms ve 41,5 KiB ek Python tahsis zirvesi kullandı. Bu ölçümler 119 sunucusundaki servis tepesini temsil etmez. Yeni yöntem ek SQLite tablosu ya da PostgreSQL taraması açmaz. 11 Aralık’taki QA rakamlarını doğrulamak için aynı kesime ait committed export/history gerekir. Mevcut ay sayısı resmî referansla anlamlı MAE/RMSE karşılaştırması için yetersiz.
