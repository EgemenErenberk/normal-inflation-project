# Düşük bellekli motor ve Linux doğrulaması

## Uygulama

`postgres_index` salt okunur bağlantıda SQLAlchemy Core `yield_per` kullanır. PostgreSQL sürücüsü için bu seçenek sunucu tarafı imleci ve sabit istemci tamponunu birlikte seçer. Sonuç nesnesi, normal bitişte ve kesintide kapanır. `--batch-rows` varsayılanı 8.192, `--cache-entries` varsayılanı 16.384. FDW sorgularının yedi günlük aralığı ve ürün başına sorgu süzgeci korunur. Meta veri sorguları en fazla 5.000 kimlik taşır. Sınırlı bellek önbelleğinden çıkarılan kimlikler, o kaynak çalıştırmasına ait geçici SQLite dosyasında tutulur. Böylece aynı ürünün her dilimde FDW üzerinden tekrar aranması önlenir.

Bir parçadaki gözlemler, kaynak grubu ile kanonik COICOP bölümü ve gün temelinde ayrılır. Her parçanın dosya adı farklıdır. Aynı güne ve kaleme düşen bütün kaynak parçaları motor girişinde korunur. Motor ayrıca aynı günün tek dosyalı önceki düzenini okumaya devam eder. Günlük Parquet dosyalarını Pandas ile birleştirip ikinci bir kopya yazma aşaması kaldırıldı. Tek bölümlü hesapta bölüm kopyası ve gereksiz sınıflama dizileri atlanır. Ürün anahtarları çıkarılır çıkarılmaz ham çerçeve serbest bırakılır. Eşleştirme, birim, gözlem eşiği, uç değer, zincir ve sepet formülleri korunur.

`groups.json` kaynak başına gözlem, sınıflandırılmış gözlem, geçici Parquet ve SQLite boyutlarını kaydeder. Kısmi kaynak hatasında o kaynağın parçaları hesaplamaya alınmaz. Standart Python kesintileri ve istisnalarında geçici dizin temizlenir. SIGKILL durumunda sonraki çalıştırma, önceki dizini tekrar kullanmadan yeni bir dizin açmalıdır.

Parçalı okuma çıkarım belleğini sınırlar. Hesaplama hâlâ bir COICOP bölümünün dönemini kompakt biçimde bellekte tutar. Çok yoğun bir bölümde ürün anahtarları ve doldurulmuş günler yeni tepeyi belirleyebilir. Üretim kabulü için cgroup ölçümü gerekir.

## Yerel karşılaştırma

Her komutu ayrı bir süreçte çalıştırın. Betik, `--streamed` verilmediğinde taban commit’teki ilgili kodu Git’ten okuyarak aynı sentetik girdiyi işler. PostgreSQL bağlantısı kullanılmaz.

```sh
python -m scripts.profile_index_baseline --rows 900000 --products 120000 --chunks 3
python -m scripts.profile_index_baseline --rows 900000 --products 120000 --chunks 3 --streamed
python -m scripts.profile_index_baseline --calculation --products 6000 --days 65
python -m scripts.profile_index_baseline --calculation --products 6000 --days 65 --streamed
```

| Aşama | Gözlem | Eski tepe RSS | Yeni tepe RSS | Duvar süresi | CPU süresi |
| --- | ---: | ---: | ---: | ---: | ---: |
| Çıkarım | 2.700.000 | 392,81 MiB | 154,10 MiB | 4,20 → 23,11 sn | 4,09 → 22,77 sn |
| Aylık motor | 390.000 | 267,22 MiB | 263,57 MiB | 3,79 → 3,12 sn | 3,36 → 2,58 sn |

Çıkarım örneğinde eski Parquet 19,89 MiB, yeni Parquet 18,55 MiB ve geçici SQLite 17,51 MiB. Bu ölçüm eski üretim hattındaki ikinci günlük disk kopyasını içermiyor. Aylık motorun sabit sentetik dosya girdisi yaklaşık 2,77 MiB, çıktı boyutu iki sürümde de 81.999 bayt. Şubat, Mart ve Nisan endeksleri sırasıyla 100, 112 ve 112. Mart ve Nisan’da 6.000 eşleşme var. Ölçümler Windows süreç belleğine ait. Ağ gecikmesi, FDW sorgu maliyeti, 300 MiB Linux sınırı ve 600 saniye çalışma süresi bu deneyden doğrulanamaz.

## Linux benchmark komutları

Aşağıdaki komutlar repo ve mevcut salt okunur bağlantı ortamı hazırlandıktan sonra, paylaşılan sunucuda izinli benchmark penceresinde çalıştırılır. İki grup sırayla test edilir. Başlangıç kabul sonuçlarıyla aynı tarih penceresi korunur. Şubat 2026 üretim referansı bu deneyden ayrıdır.

```bash
repo="$HOME/normal-inflation-project"
runtime="$HOME/inflation-runtime"
python="$repo/.venv/bin/python"
mkdir -p "$runtime/benchmarks"
for code in 10 08; do
  run="engine-${code}-$(date -u +%Y%m%dT%H%M%SZ)"
  out="$runtime/benchmarks/$run"
  systemd-run --user --wait --pipe --unit="$run" \
    -p WorkingDirectory="$repo/backend" -p MemoryAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% \
    -p RuntimeMaxSec=600 -p Nice=10 \
    --setenv=PYTHONPATH="$repo" --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 \
    /usr/bin/time -v "$python" -m backend.app.services.postgres_index \
    --base 2026-11 --until 2026-11-30 --divisions "$code" --timeout 30 \
    --batch-rows 8192 --cache-entries 16384 --out "$out" \
    2>&1 | tee "$runtime/benchmarks/$run.log"
  status=${PIPESTATUS[0]}
  printf 'systemd-run exit=%s\n' "$status" | tee -a "$runtime/benchmarks/$run.log"
  journalctl --user -u "$run" --no-pager
  if [ -d "$out" ]; then du -sh "$out"; fi
  if [ -f "$out/groups.json" ]; then cat "$out/groups.json"; fi
done
```

`/usr/bin/time -v` süreç tepe RSS, duvar süresi ve CPU zamanı verir. systemd çıktısı ve journal cgroup/OOM durumunu gösterir. `groups.json` gözlemleri ve geçici dosya miktarlarını verir. `du` kalıcı çıktı alanını ölçer. Yarım kalan dizinin `du` sonucu kısmi çıktı olarak kaydedilir. Baseline Linux karşılaştırması için aynı komutları ayrı bir checkout ve yeni çıktı dizininde, eski motorda bulunmayan `--batch-rows` ve `--cache-entries` seçeneklerini çıkartarak kullanın.

## Artımlı hesap tasarımı

Kaynak ve ay başına veriyi veya yeniden kullanılabilir aylık ara çıktıyı, sorgu penceresini, kaynak doğrulama durumunu ve girdi özetini kaydedin. Checkpoint ancak tüm gerekli kaynaklar ve hesap çıktıları doğrulandıktan sonra ilerlesin. Geç gelen kayıt ve geçmiş güncelleme için ingestion dosyası kimliği, `blob_sha` ve aktarım zamanını inceleyin. Kayıt defteri dışında değiştirilen ham fiyatlar için güvenilir satır düzeyi değişiklik akışı doğrulanana kadar bu sinyaller tek başına yeterli değildir. Kaynak ve ay bölümlerini döngüyle yeniden okuyup içerik özetini karşılaştırın. Etkilenen kanonik kalemleri ve bağımlı bağlantıları ilk değişen aydan ileri yeniden hesaplayın. Gözlem sıklığı, paket çakışması veya sınıflama değişirse ilgili kaynak ve kalemin tarihçesini genişletin. Düzenli tam yeniden hesaplamayla sayısal eşitliği doğrulayın. Güvenilir değişiklik işareti olmayan bölümlerde tam yeniden hesaplama güvenli geri dönüş yolu olarak kalır.

## Üretim otomasyonu tasarımı

`~/inflation-runtime/{benchmarks,cache,results,staging,logs}` Git dışında kalır. Çalıştırıcı, kimlik bilgilerini loglara yazmadan üç saniye zaman aşımlı salt okunur bağlantı kontrolü yapar. `flock` ile tek çalışma sağlar. Benzersiz staging dizinine üretir ve beklenen kaynaklar, pencereler, sonlu değerler, dosya şemaları ve hesap eşitliğini kontrol eder. Bir aşama başarısızsa geçerli eski yayın kullanılmaya devam eder.

Doğrulanmış üç çıktı aynı dosya sisteminde değişmez bir sürüm dizinine taşınır. `results/current` bağlantısı atomik yeniden adlandırmayla o sürüme çevrilir. `BASKET_INDEX_PATH`, `PRELIMINARY_BASKET_PATH` ve `CATEGORY_INDEX_PATH` bu bağlantının altındaki mevcut sözleşmelere uygun hedefleri göstermelidir. Birden çok dosya okuyan API işlemleri için, sürüm dizinini istek başında bir kez çözümleme davranışı yayın öncesinde doğrulanmalıdır. Temizlik, kilit dışı ve yalnızca çalışma kimliği doğrulanmış staging ve emekliye ayrılmış sürüm dizinlerine uygulanır. Bu adımda yayın çalıştırıcısı ve servis etkinleştirilmedi.

Örnek kullanıcı servisi taslağı:

```ini
[Service]
Type=oneshot
WorkingDirectory=%h/normal-inflation-project/backend
Environment=PYTHONPATH=%h/normal-inflation-project
Environment=PGCONNECT_TIMEOUT=5
Environment=OMP_NUM_THREADS=1
Environment=OPENBLAS_NUM_THREADS=1
ExecStart=/usr/bin/flock -n %h/inflation-runtime/engine.lock %h/inflation-runtime/run-index
MemoryMax=300M
MemorySwapMax=0
CPUQuota=50%
RuntimeMaxSec=600
Nice=10
```

```ini
[Timer]
OnCalendar=*-*-* 05:30:00 Europe/Istanbul
Persistent=true
Unit=inflation-engine.service

[Install]
WantedBy=timers.target
```

`run-index` burada doğrulama ve yayın kapısı tamamlandığında eklenecek çalıştırıcıdır. Zamanlayıcının saati kaynakların mevcut aktarım penceresine göre kesinleştirilir.

## Bağımlılıklar

Python 3.12 ve daha eski ortamlar için mevcut iki pin korundu. Python 3.13 için SQLAlchemy 2.0.36 ve PyArrow 19.0.1 CPython 3.13 Linux wheel yayımlıyor. FastAPI, Pydantic, psycopg, NumPy, Pandas ve httpx için bu değişiklikte ek pin değiştirilmedi. Linux sonucu için gerçek venv sürümlerini `python -m pip freeze` ile benchmark loguna kaydedin. [SQLAlchemy 2.0.36](https://pypi.org/project/SQLAlchemy/2.0.36/#files) · [PyArrow 19.0.1](https://pypi.org/project/pyarrow/19.0.1/#files) · [Sabit tamponlu SQLAlchemy sonuçları](https://docs.sqlalchemy.org/en/20/core/connections.html#streaming-with-a-fixed-buffer-via-yield-per)

