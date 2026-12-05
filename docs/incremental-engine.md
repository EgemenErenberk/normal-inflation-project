# Faz 3 artımlı enflasyon hesabı

Faz 2 için referans, kullanıcının paylaştığı Linux ölçümüdür. Kaynak 10'da altı karşılaştırma ve kaynak 08'de 22 karşılaştırma geçti. Kaynak 08, 1.127.413 sınıflandırılmış gözlemi 300 MiB cgroup sınırında sıfır hesaplama swap kullanımıyla yaklaşık 299,5 saniyede işledi. Faz 3 için ayrı ölçüm gerekir.

## Kaynak mutabakatı

PostgreSQL yolu mevcut yerel ve FDW sorgularını, yedi günlük FDW aralıklarını, akışlı imleçleri ve disk tabanlı ürün meta verisini kullanır. Kaynak grubu ile kanonik COICOP bölümünü ayrı tutar. İşlem salt okunur ve REPEATABLE READ'dir. Bağlı veri kaynaklarının tek bir ortak anlık görüntü sağladığı canlı ortamda doğrulanmalıdır.

Depodaki şema erişiminde ekleme, güncelleme, silme ve ürün meta verisi değişikliklerinin tümü için güvenilir bir değişiklik kaydı görülmedi. Yerel canlı katalog denemesi zaman aşımına uğradı. Bu nedenle PostgreSQL yolu referanstan önceki ayın başından kesim tarihine kadar bütün seçili kaynakları her çalışmada yeniden okur. Bu yol veritabanı aktarımını azaltmaz. Güvenilir bir değişiklik akışı doğrulanırsa kaynak adaptörü daha sonra yalnızca değişen blokları sağlayabilir. Gözlem tarihi ve aktarım zaman damgası tek başına güvenli checkpoint değildir.

Her blok kaynak, ay ve kanonik bölüm kimliğiyle tutulur. SHA-256 parmak izi, hesaplamada kullanılan sekiz alanı ve bölüm gününü içeren sıralı kayıt akışından üretilir. Tekrar eden satırlar, dosya ve batch sınırları boyunca göz önünde tutulur. Sıra, eski motorun ilk gözlemden seçtiği kaynak öznitelikleri nedeniyle korunur. PostgreSQL'in aynı kayıtları farklı sırada döndürmesi ek hesaplamaya yol açabilir. Blok girişi kaybolduğunda veya ürün başka bir kanonik bölüme taşındığında hem eski hem yeni bölüm etkilenir. Hatalı bir kaynak sorgusu tüm sürümü durdurur.

## Hesaplama ve durum

- Değişmeyen kanonik bölümün aylık ürün ve kalem Parquet dosyaları önceki sürümden sabit bağla kullanılır. Değişmeyen kaynak-ay-bölüm girdileri de aynı şekilde yeniden kullanılır. Girdi, kapsam ve kesim aynıysa mevcut sürüm kimliği korunur.
- Bir bölüm değiştiğinde Faz 2 o bölümün tam pencere hesabını yapar. Bu muhafazakâr sınır dönemler arası ileri doldurma, R18 miktar çakışmaları, otel rezervasyon süresi, kaynak gözlem sıklığı, fiyat eşleştirme, uç değer, Jevons, köprü ve sonraki zincir seviyelerini birlikte korur. Bir bölüm içindeki ürün veya ay için daha dar yeniden hesaplama henüz uygulanmadı.
- Ay dizisi referans ayından önce başlar. Baz ayını, kaynak grubunu veya kesim tarihini geriye almak için ayrı durum dizini kullanılır. Hesap veya girdi sözleşmesindeki kod değişiklikleri kapsamı yeniden hesaplatır. `--full` karşılaştırma için tüm bölümleri zorla hesaplar.
- `versions/<id>/state.json` şema sürümünü, yöntem ve yapılandırmayı, kaynağı, işlenen ayları, sayımları, parmak izlerini ve bölüm bazında kaynak sıklığını saklar. `status=complete` istenen kaynak/tarih sorgularının tamamlandığını gösterir. `scope` tüm kaynakları kapsayan bir çalışma ile kaynak alt kümesini ayırır. Bu durum resmî endeksin veya bir ayın yayıma uygunluğu anlamına gelmez.
- Dizin kilidi eşzamanlı yazmayı engeller. Aday sürüm tamamlanıp diske yazılınca `current.json` atomik olarak değiştirilir. Okuyucular işaretçiyi bir kere okuyup o sürümü kullanmalıdır. Süreç kesilirse önceki sürüm kullanılabilir. Bir sonraki çalışma yalnızca kalmış aday sürümü temizler. Tamamlanmış sürümler korunur ve depolama bütçesine dahildir.
- Varsayılan durum bütçesi 2.048 MiB, tek hesap SQLite kotası 768 MiB. Bir bölüm sırasında çalışma alanı ayrılır. Sayaç sabit bağları bir kez sayar. Çıktı ve disk kullanımının aşama ölçümleri örneklenir. SQLite dış sıralama ve dosya sistemi ek yükü kesin kota hesabının dışındadır. Birikmiş sürümler bütçeye ulaştığında yeni çalışma durur. Otomatik saklama veya silme yapılandırılmadı.

## Veri kalitesi

Bir ürün serisi birden fazla COICOP kaleminde gözlendi. Aylık ürün çıktısının karşılaştırma anahtarı `period_type, period, sub_category_number, key` olmalıdır. Birden fazla kaleme düşen kayıtlar korunur. Kaynak eşlemesinin düzeltilmesi ve etkisinin ölçülmesi ayrı bir veri kalitesi çalışmasıdır.

## Linux doğrulaması

Komutları güncel test worktree'sinden çalıştırın. Durum dizinleri Git dışındadır. Geçmişi aynı girdiyle karşılaştırmak için önce salt okunur aşama arşivini kullanın. Operatör onay bayrağı, Faz 1 kaynak 08 çıkarım günlüğünde 1.127.413 sınıflandırılmış gözlem doğrulandıktan sonra verilir.

```bash
repo="$HOME/normal-inflation-project"
work="$HOME/inflation-engine-test"
runtime="$HOME/inflation-runtime"
py="$repo/venv/bin/python"
source08="$runtime/benchmarks/optimized-08-20261205-095526/tmptapesty7/source-08"
run_id="$(date -u +%Y%m%dT%H%M%S)-$$"
scratch="$runtime/phase3-validation/$run_id"
mkdir -p "$scratch"

run_index() {
  local label="$1" cwd="$2" status
  shift 2
  systemd-run --user --wait --pipe --unit="inflation-phase3-$run_id-$label" \
    -p WorkingDirectory="$cwd" -p MemoryAccounting=yes -p CPUAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=600 -p Nice=10 \
    --setenv=PYTHONPATH="$work" --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 \
    "$py" -m backend.app.services.incremental_index "$@" 2>&1 | tee "$scratch/$label.log"
  status=${PIPESTATUS[0]}
  printf 'systemd-run exit=%s\n' "$status" | tee -a "$scratch/$label.log"
  return "$status"
}

offline=(--stage "$source08" --base 2026-11 --until 2026-11-30
         --expected-observations 1127413 --confirm-extraction-complete)
run_index initial "$work" --state "$scratch/incremental" "${offline[@]}" &&
run_index unchanged "$work" --state "$scratch/incremental" "${offline[@]}" &&
run_index full "$work" --state "$scratch/full" "${offline[@]}" --full

# Yetkili salt okunur PostgreSQL doğrulaması. Her kaynak ayrı çalışma dizinine gider.
for source in 10 08; do
  run_index "sql-$source" "$repo/backend" --state "$scratch/sql-$source" \
    --sources "$source" --base 2026-11 --until 2026-11-30 --timeout 30 || break
done

cd "$work"
"$py" -m pytest -q backend/tests
"$py" -m scripts.profile_incremental_index --products 40
```

Aynı kapsamı içeren iki doğrulanmış aşama arşiviyle yeni gün veya tarihsel düzeltme deneyinde `--stage`, beklenen gözlem sayısı ve gerekiyorsa `--until` güncellenir. Her iki arşiv aynı yöntemle biri önceki durumu kullanarak, diğeri ayrı durumda `--full` ile çalıştırılır. Tüm ürün sütunlarını yukarıdaki bileşik anahtarla, kalem sütunlarını `period_type, period, sub_category_number` anahtarıyla karşılaştırın. Kimlikler, sayılar ve bayraklar tam eşit, kayan noktalı değerler `rtol=1e-12` ve `atol=1e-12` toleransında olmalı. Günlükler süreç ve cgroup ölçümlerini verir. PostgreSQL'den dönen sayaç hesaplamaya uygun fiyat çerçevesine ulaşan satırları sayar. Çevrimdışı sayaç sıfırdır. PostgreSQL ve Linux Faz 3 kabulü gerçek ölçüm gerektirir.

## Yerel benchmark

Windows'ta 40 seri/kaynak-kalem çiftiyle sentetik çevrimdışı deney. Her ölçüm ayrı Python sürecine, senaryolar birbirini takip eden aynı durum dizinine aittir. Hücrelerde tam hesap → artımlı hesap gösterilir.

| Senaryo | Girdi satırı | Geçen süre (sn) | CPU (sn) | Tepe RSS (MiB) | Geçici tepe (bayt) | Birikmiş kalıcı disk (bayt) | Ürün / bölüm-ay |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| İlk çalıştırma | 2.040 | 3,731 → 3,649 | 3,156 → 3,453 | 124,62 → 125,15 | 551.339 → 551.345 | 305.929 → 305.929 | 120/4 → 120/4 |
| Değişiklik yok | 2.040 | 3,644 → 2,024 | 3,297 → 1,906 | 125,22 → 116,78 | 722.817 → 256.989 | 354.869 → 305.929 | 120/4 → 0/0 |
| Yeni gün | 2.160 | 3,916 → 3,335 | 3,594 → 3,094 | 125,16 → 125,54 | 639.266 → 639.273 | 585.213 → 536.273 | 120/4 → 120/4 |
| Tarihsel düzeltme | 2.160 | 3,544 → 2,893 | 3,266 → 2,703 | 125,23 → 125,19 | 699.788 → 699.794 | 694.675 → 623.186 | 120/4 → 80/2 |

Yeni gün iki bölüme de fiyat eklediği için her ikisi yeniden hesaplandı. Tarihsel düzeltme yalnızca kanonik 01'e dokundu. PostgreSQL satırı tüm koşularda sıfırdır. Süre ve bellek sonuçları Linux cgroup sınırlarının veya canlı PostgreSQL performansının ölçümü değildir.
