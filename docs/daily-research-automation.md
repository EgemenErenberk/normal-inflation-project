# Günlük Jevons ve RMS yayını

## Üretim öncesi koşullar

119 sunucusundaki etkin dashboard’u, history’yi, iki politika dosyasını, engine/archive işaretçilerini ve yayımlanan artifact kimliklerini kaydedin. Mevcut snapshot’ın SHA-256 özetlerini alın. 11 Aralık 2026 kesimi ve Kasım kabul edilmiş seviyeleri smoke test için referanstır. Etkin dosyaları ve arşiv sürümlerini yerinde değiştirmeyin.

Bu akış mevcut change-aware arşiv ve engine sürümü gerektirir. Postgres bağlantısı salt okunurdur. DB şeması, engine formatı, yöntem ve resmi yayın guard’ı değişmez. Research komutları mevcut global inflation-pipeline.lock dosyasını paylaşır. Elle başlatılan archive, engine, rollover ve GC işlemlerini de aynı dış kilitle koordine edin. Plan dosyalarını el ile silmeyin ve --restart kullanmayın.

## Upstream sözleşmesi

INFLATION_READINESS_MODE=database-only ile otomasyon manifest olmadan çalışır. Varsayılan manifest modu mevcut upstream sözleşmesini kullanır.

Database-only modunda dört şemanın ingestion kayıtları ve dosya tarihleri salt okunur sorgulanır. Önceki gün 23.30 UTC ve mevcut gün 06.30 UTC döngülerinin başarılı tamamlanması gerekir. Başarılı sıfır dosyalı run mevcut dosya kataloğunu kullanabilir. Cutoff dört son dosya tarihinin minimumudur. Katalog tamamlanması ve tam veri kapsamı doğrulanamaz. Bu durum günlük logda ve research generation içindeki rollover.json dosyasının readiness alanında belirtilir. Aktif cutoff gerilemez.

Motor çalışmadan önce ve yayın öncesinde aynı committed arşivin ingestion metadata snapshot’ı canlı katalogla birebir karşılaştırılır. Run kimlikleri, run metadata’sı ve son dosya tarihleri yeniden kontrol edilir. s201 run 28 dahil mevcut recovery denetimleri uygulanır. Ek metadata okumaları süreyi uzatabilir. FDW genelinde tek snapshot garantisi yoktur. Son okuma ile işaretçinin değişmesi arasındaki kısa pencerede eşzamanlı yazım riski vardır.

Upstream koordinatörü dört şemada önceki gün 23.30 UTC ve yayın günü 06.30 UTC ingestion döngüleri, dosya keşfi ve commit sonrası katalog güncellemeleri tamamlanınca manifesti atomik olarak üretir. Planlı sıfır dosyalı işler için de başarılı run kaydı gerekir. Loader’ın success kaydı dosya keşfinin ve tarih kapsamının tamamlandığını tek başına ispatlamaz. Manifesti güvenilen upstream hesabı geçici dosyaya yazıp rename ile etkinleştirir ve pipeline hesabına salt okunur erişim verir. Canlı manifest üretimi henüz doğrulanmadı.

Format 1 alanları şunlardır.

- cycle UTC ISO-8601 zamanıdır. Örnek 2026-12-15T06:30:00Z.
- Pipeline başladığı UTC günü sabitler. Gece yarısı geçilse bile son kontrol aynı döngü gününü kullanır. Yeni ingestion kaydı, değişen manifest veya katalog uyuşmazlığı son kontrolde yayını durdurur.
- published_at tüm katalog ve DB commit’lerinden sonraki UTC zamandır.
- schemas tam olarak public, s119, s201 ve s88 anahtarlarını içerir. Her biri run_id, catalog_complete (true), complete_through, latest_file_date, latest_date_file_count alanlarını taşır.
- complete_through upstream’in o güne kadar olan beklenen kapsamın tamamlandığını doğruladığı tarihtir. latest_file_date ve sayısı şemanın mevcut kataloğunu temsil eder. Bunlar o günkü run’ın işlediği dosya sayısı değildir. Başarılı sıfır dosyalı bir iş eski katalog sınırıyla geçerlidir. Geçmiş dosyası bulunmayan bir şema için güvenli cutoff çıkarılamaz.

En son run kimliği ve UTC zamanları DB’den karşılaştırılır. Başarısız veya devam eden geçerli gün işi, eksik manifest ve katalog uyuşmazlığı işi durdurur. Dört şema için cutoff, ispatlanan tam kapsam ile o şemanın son dosya gününden küçük olanların minimumudur. 11 Aralık’taki veya daha sonraki aktif kesimin öncesine gidilmez. Son dosya tarihi tek başına kapsam kanıtı değildir. Katalog ve hata kayıtları yayından önce tekrar okunur. FDW üzerinde global snapshot garantisi yoktur. Upstream ekip, manifestten sonra yayını etkileyen eşzamanlı yeni loader veya katalog yazımlarını koordineli biçimde önlemelidir. Pipeline son kontrolü ile işaretçinin değişmesi arasındaki pencere buna dahildir.

Geçmiş başarısız run’lar için mevcut archive recovery kanıtı ve denetimi geçerlidir. Son kontrolde DB’deki başarısız satırlar immutable archive kataloğuna karşı okunur. Yeni veya değişmiş hata satırı yayını engeller. s201 run 28, arşivde doğrulanmış recovery kanıtı yoksa yayını engeller. Henüz doğrulanmış kabul edilmemelidir. Approver, replay kapsamını, doğru run kimliklerini ve tarihler ile kategori kapsamını bağımsız doğrulamalıdır. Onaylı belgenin yolu gerekirse INFLATION_RECOVERY_EVIDENCE üzerinden tanımlanır.

## Yapılandırma

Operatör, onaydan sonra mevcut checkout’ta incelenmiş dalı kurar. User unit mevcut wrapper’ı o checkout’tan başlatır. EnvironmentFile, shell genişletmesi yapmadığından aşağıdaki yolları kullanıcı hesabının mutlak yollarıyla doldurun. Dosyaya 0600 izin verin. Kimlik bilgilerini bu dosyaya taşımayın. DB tüneli ve mevcut backend/.env çözümlemesi korunur.

```ini
INFLATION_RUNTIME=/home/USER/inflation-runtime
INFLATION_CODE_ROOT=/home/USER/normal-inflation-project
INFLATION_DB_WORKDIR=/home/USER/normal-inflation-project/backend
INFLATION_PYTHON=/home/USER/normal-inflation-project/venv/bin/python
INFLATION_ENGINE_STATE=/home/USER/inflation-runtime/phase47-isolated/production-state
INFLATION_RESEARCH_ROOT=/home/USER/inflation-runtime/research-daily
INFLATION_ACTIVE_STATE=/home/USER/inflation-runtime/phase47-isolated/production-state
INFLATION_ACTIVE_EXPORT=/home/USER/inflation-runtime/dual-method-review/jevons-export.json
INFLATION_ACTIVE_HISTORY=/home/USER/inflation-runtime/dual-method-review/history.json
INFLATION_READINESS_MODE=database-only
# strict is the default. Set provisional only for database-only research.
INFLATION_RECOVERY_MODE=strict
# Yalnız INFLATION_READINESS_MODE=manifest için:
# INFLATION_READINESS_MANIFEST=/path/to/upstream/daily-catalog-ready.json
PRELIMINARY_HEADLINE_POLICY_PATH=/path/to/existing-rms-policy.json
PRELIMINARY_JEVONS_POLICY_PATH=/path/to/existing-jevons-policy.json
INFLATION_BASE=2026-11
# Operatörün doğruladığı tablolar YYYY_weights.csv adıyla bu dizine konur
INFLATION_WEIGHTS_DIR=/path/to/verified/weights
# İsteğe bağlı. Eksik yıl için yalnız aylık araştırma tahminini açar
INFLATION_PREVIOUS_YEAR_WEIGHT_PREVIEW=0
INFLATION_MIN_FREE_MIB=256
INFLATION_ARCHIVE_DISK_MIB=1792
INFLATION_ENGINE_DISK_MIB=2304
INFLATION_ENGINE_SCRATCH_MIB=768
INFLATION_PUBLICATION_SCRATCH_MIB=384
INFLATION_RESEARCH_BUNDLE_MIB=32
INFLATION_READINESS_ATTEMPTS=6
INFLATION_READINESS_DELAY=300
```

İlk yayına kadar backend mevcut export ve history’yi kullanır. Başarılı atomik bootstrap sonrasında dashboard API için PRELIMINARY_ROLLOVER_ROOT yeni research root’a yöneltilir. Aynı RMS/Jevons politika yollarını koruyun. Service 300 MiB RAM, 0 swap ve %50 CPU ile sınırlıdır. 08.00 UTC Türkiye’de 11.00’dir. Ek süre katalog işlemlerine zaman tanır. Katalog tamamlanması saatin ilerlemesiyle doğrulanmış sayılmaz. Readiness için varsayılan beş aralıkla en fazla 25 dakika beklenir, DB statement timeout ayrıca uygulanır.

## Kurulum ve doğrulama

### İsteğe bağlı geçici ingestion kurtarma

Database-only araştırma servisi için environment dosyasında INFLATION_RECOVERY_MODE=provisional seçilebilir. Pipeline, aynı şemada bitmiş bir hatadan sonra başlayan ve tamamlanan başarılı run’ı eşler. İki planlı ingestion penceresi, güncel katalog ve mevcut change-aware metadata baseline denetlenir. Tamamlanmamış veya çözümlenmemiş hata yayını durdurur. Değişen katalog ve run kayıtları son kontrolde yayını engeller.

İlk kez eşlenen her hata için şemanın tüm raw kategorileri mevcut hesaplama penceresinde yeniden okunur. Aynı run kayıtları değişmedikçe tekrar zorunlu recovery replay yapılmaz. Exact run satırları, coverage_verified=false ve catalog_completed=false bilgileri arşivde saklanır. Research yayın nesli ve API, etkilenen run kimliklerini gösterir. Uygun aylık tahminler geçici araştırma endeksi seviyeleri üretebilir. Sonraki geçerli seviyeler, doğrulanmamış kurtarma bağımlılıklarını devralır ve grafikte kesikli çizgiyle gösterilir. Bağımsız doğrulama sonrasında kabul edilen yeni revizyon, o ayın ve sonraki seviyelerin mevcut geçmişten yeniden zincirlenmesini sağlar. Takvim ayı geçişi aynı denetime tabidir.

Bağımsız inceleme tamamlandığında mevcut operator-approved recovery JSON belgesini INFLATION_RECOVERY_EVIDENCE üzerinden verin. Mevcut strict denetimleri, tam şema replay’i ve yeni atomik arşiv kaydı uygulanır. Önceden yayımlanmış nesiller ve geçici revizyon geçmişi saklanır. Yalnızca strict ayarına dönmek geçici kaydı onaylamaz. Uyuşmayan veya farklı modda mühürlenmiş bir recovery checkpoint’i korunur ve operatör incelemesi gerekir.

Aşağıdaki komutlar operatör ve ayrı üretim onayı içindir. Yerel geliştirmede çalıştırılmadı. Önce üretimden ayrı köklerde fixture’larla test edin. Elinizdeki 969 MiB boş alanda bir üretim işinin tamamlanacağı garanti değildir. Disk preflight minimum 256 MiB ve atomik bundle için iki bütçe payı ister. Archive, engine ve export mevcut çalışma/rezerv kontrollerini her aşamada uygular. Retention, bilinen tüm rollover generation’ları, aktif export/history, superseded revizyonlar ve engine manifestlerinin işaret ettiği sürümleri korur. Bu pin’ler nedeniyle alan dolar ve günlük iş güvenle durabilir. Harici başka yayın kökleri varsa önce referansları envantere alın. Otomatik/manuel GC’yi bağımsız çalıştırmayın.

```bash
cd ~/normal-inflation-project
git status --short
git rev-parse HEAD
df -h ~/inflation-runtime
bash -n deploy/run-inflation-publication.sh
systemd-analyze calendar '*-*-* 08:00:00 UTC'
install -d -m 700 ~/.config/systemd/user
install -m 644 deploy/systemd/inflation-research.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
# Yalnız readiness/recovery onaylandıktan ve kaynak başlığı doğrulandıktan sonra
systemctl --user start inflation-research.service
journalctl --user -u inflation-research.service -n 100
systemctl --user enable --now inflation-research.timer
systemctl --user list-timers inflation-research.timer
```

Başarılı deneme sonrasında yeni current.json’ın tek generation’a işaret ettiğini ve o dizinde hem dashboard.json hem history.json olduğunu kontrol edin. /api/v1/preview/history/research-series?start=2026-10&end=2026-12 yanıtında Kasım’ın her iki kabul edilmiş seviyesini, Aralık cutoff’ını, kapsamı ve yöntemi eski çıktı ile kıyaslayın. Resmî yayına research artifact bağlanmamalıdır. İlk deneme başarısızsa API’yi yeni köke yöneltmeyin.

## Ay değişimi, durdurma ve geri dönüş

Günlük iş hedef ayı ortak gözlem cutoff’ından seçer. İlk yayın sonrasında aktif state ve baz atomik nesilden okunur. Sonraki ay state’i runtime altındaki research-months/YYYY-MM dizininde hazırlanır. Önceki arşivin aynı dosya sistemindeki doğrulanmış örtüşmesi hardlink ile kullanılır. Kapanış beklenirken yeni ayın uygun öncü adayı yayımlanabilir ve önceki ay temel çıktısı saklanır.

Cutoff planlanan kapanış tarihine ulaştığında günlük iş, önceki state için kesin kapanış cutoff’ıyla kapanış adayını hazırlar ve mevcut activate yoluyla iki ayı tek nesilde işler. Cutoff geç gelirse kapanış adayı yine planlanan güne sabitlenir. Uyumsuz checkpoint veya atlanan aylarda iş mevcut yayını koruyarak durur. Tarihsel drift oluşursa mevcut INFLATION_DRIFT_REVIEW denetimi geçerlidir. İlk günlerde observation eşikleri yüzünden uygun aday oluşmayabilir.

Yıllık tablolar INFLATION_WEIGHTS_DIR altında YYYY_weights.csv adıyla kullanılabilir. Mevcut INFLATION_WEIGHT_YEAR ve INFLATION_WEIGHTS_PATH ikilisi tek bir yıl için öncelikli seçimdir. Tabloların yıl bilgisi ve SHA-256 kimliği export sırasında doğrulanır. Yeni yıl tablosu eksikse INFLATION_PREVIOUS_YEAR_WEIGHT_PREVIEW=1 ile açıkça etiketlenmiş Jevons ve RMS aylık tahmini oluşturulabilir. Önceki yılın tablosu da yoksa işlem durur. Geçici ağırlıklar kabul edilmiş endeks bağlantısına dönüşmez. Gerçek yıllık tablo geldiğinde yeni aylık çıktı önceki tahminin revizyonunu saklar. Yıllar arası endeks zinciri için bağımsız politika ve bağlantı kanıtı gerekir. Mevcut 2026 endeksleri korunur.

İki state aynı anda tutulduğunda fiziksel boş alan ve bundle başlığı yeniden denetlenir. Disk veya yöntem kontrolleri başarısızsa mevcut yayın işaretçisi korunur. Kapanış adayının hesaplanması için state’ler ayrı kalır ve yayın geçmişinin referans verdiği arşivler korunur.

Bir aşama başarısızsa önceki dashboard/history işaretçisi korunur. Checkpoint var ise aynı pencereye devam edilir. Uyumsuz pencere korunur ve manuel inceleme gerekir. Yanlış yayında önce timer’ı durdurun, sonra mevcut rollback komutunu ya da bootstrap öncesi API yollarını kullanın.

```bash
systemctl --user disable --now inflation-research.timer
~/normal-inflation-project/venv/bin/python -m backend.app.services.preliminary_rollover rollback \
  --root "$RESEARCH_ROOT" --version "$LAST_GOOD_VERSION"
```

İşaretçi, engine ve archive sürümlerini silmeyin. Geri yükleme tamamlanınca iki politika, Kasım seviyeleri ve cutoff yeniden denetlenmelidir.
