# Faz 4.2 kompakt gözlem motoru

## Mimari inceleme

Üretim ölçümünde kanonik bölüm 04 için 2.569.317 gözlem, 913.022.976 bayt SQLite, yaklaşık 427 saniye gözlem hazırlığı ve 229,12 MiB Python tepe RSS bildirildi. Bölüm 05 de SQLite kotasına takıldı. Faz 4.1 mühürlü çıkarımı ve tamamlanan 01–04 bölümlerini tekrar kullanabiliyordu. Bu nedenle ilk değişiklik fiyat hesap formülüne veya PostgreSQL penceresine değil, disk üzerindeki gözlem temsilini hedefliyor.

Eski SQLite şemasında her gözlem JSON kimliğini, kaynak kodunu, kalem kodunu ve ürün adını tekrar yazıyordu. JSON kimliği ikinci kez `raw_identity` B-tree indeksinde tutuluyordu. Yeni tasarımda kaynak, kalem, özgün ad ve normalleştirilmiş ad alanları sözlüklerde saklanıyor. Bir ürün kimliği, kaynak, kalem ve normalleştirilmiş ad tamsayılarının tam eşitliğiyle belirleniyor. Normalleştirilmiş ad da `(basis, unit, key)` alanlarının tam eşitliğiyle seçiliyor. Kayan noktalı fiyat `REAL` olarak, özgün gözlem sırası ayrı tamsayı olarak korunuyor. Gözlemin `(identity, seq)` birincil anahtarı doğrudan `WITHOUT ROWID` tablosunu sıralıyor. İkinci ham veri indeksi ve gözlem başına JSON üretimi kaldırıldı.

Kaynak sıklığı bütün kanonik bölümün gözlenen günleri üzerinden belirlenmeye devam ediyor. Aynı ürünün tüm gözlemleri  bölümlenmeden önce bir araya geliyor. Aynı gün tekrarları, paket çakışması, otel rezervasyon süresi, ağırlık, fiyat bağı, Jevons ve zincir aşamaları mevcut kodu kullanıyor. Çıktı dosyalarının şeması ve API sözleşmesi korunuyor. Bağımsız kimliklerin işlenme sırası değişebildiği için Parquet dosyalarının bayt olarak aynı olması beklenmez. Eşdeğerlik bileşik satır anahtarlarıyla ve `rtol=1e-12, atol=1e-12` ile kontrol edilir.

Faz 4.1 kaynak/ay bazında sıkıştırılmış günlük Parquet, sağlaması alınmış çıkarım ve bölüm checkpoint'leri kullanıyor. Yeni SQLite hâlâ bir kanonik bölümdeki tüm ham gözlemleri barındırıyor. Ham tablonun işlemesi gözlem sayısıyla büyümeye devam ediyor. Her ürünün metinleri bir kez saklandığından kazanç, ad uzunluğuna ve kaç kez tekrar ettiğine bağlıdır. Ürün sonuç tablosu ve yayıncının ayrı SQLite gruplamaları sonraki inceleme konularıdır. Süreç RSS'sinde belirgin iyileşme görülmediği için bu aşamada alt süreç eklenmedi.

## Yerel karşılaştırma

Windows üzerinde aynı 1.170.000 sentetik gözlem, 18.000 ürün ve 65 gün. Eski motor çalışma ağacı değiştirilmeden `309b5cc` içinden yüklenir. Her mod ayrı Python sürecidir. İki işlem de 8.489.715 baytlık girdi kullandı.

| Ölçüm | Faz 4.1 | Kompakt gözlem |
| --- | ---: | ---: |
| Gözlem hazırlığı | 51,33 sn | 31,06 sn |
| Ürün hesaplama | yaklaşık 12,31 sn | 12,45 sn |
| Gözlem hazırlığı sonunda SQLite | 320.958.464 bayt | 29.396.992 bayt |
| Tepe SQLite | 324.071.424 bayt | 32.509.952 bayt |
| Toplam geçen süre | 63,81 sn | 43,66 sn |
| CPU | 62,53 sn | 42,84 sn |
| Python tepe RSS | 186,95 MiB | 187,62 MiB |
| Sonuç dosyaları | 450.513 bayt | 457.013 bayt |

İki motorun şubat, mart ve nisan seviyeleri aynı hassasiyette 100, 112, 112. Mart ve nisanda 18.000 eşleşme var. Bu bir COICOP kalemi için hesap motoru deneyidir. Veritabanı aktarımı sıfır, geçici veri karşılaştırması SQLite ana dosyasının ölçümüdür. SQLite görünmez spill dosyaları ve cgroup dosya önbelleği bu tablonun kapsamı dışındadır. Tepe toplam geçici disk ve canlı aktarım süresi Linux üzerinde ayrıca ölçülmelidir.

### Üretimdeki bölüm 04'e yakın gözlem sayısı

Bu ayrı sentetik deney 2.569.320 gözlem, 39.528 seri ve 161 hesap parçası kullanır. Gözlem sayısı üretimdeki bölüm 04'e yakın olsa da ürün çeşitliliği ve veri yapısı sentetiktir.

| Ölçüm | Faz 4.1 | Kompakt gözlem |
| --- | ---: | ---: |
| Gözlem hazırlığı | 136,75 sn | 78,97 sn |
| Gözlem hazırlığı sonunda SQLite | 706.953.216 bayt | 65.703.936 bayt |
| Ürün hesaplama | yaklaşık 29,3 sn | 25,74 sn |
| Tepe SQLite | 713.809.920 bayt | 72.560.640 bayt |
| Toplam geçen süre | 166,23 sn | 104,91 sn |
| CPU | 163,42 sn | 103,11 sn |
| Python tepe RSS | 198,93 MiB | 197,79 MiB |
| Sonuç dosyaları | 959.682 bayt | 975.089 bayt |
| Bilinen geçici dosyaların üst sınırı | 730.937.572 bayt | 89.703.699 bayt |

Girdi iki tarafta 16.167.970 bayt. Geçici dosya üst sınırı girdi + tepe SQLite ana dosyası + sonuç dosyaları toplamıdır. PostgreSQL çağrısı ve hizmet cgroup ölçümü yoktur. İki motorun kalem endeksleri yine 100, 112, 112. Mart ve nisanda 39.528 eşleşme var.

```bash
python -m scripts.profile_index_baseline --calculation --bounded --baseline-bounded \
  --baseline-revision 309b5cc --products 18000 --days 65 --name-prefix-repeats 1
python -m scripts.profile_index_baseline --calculation --bounded \
  --products 18000 --days 65 --name-prefix-repeats 1
python -m scripts.profile_index_baseline --calculation --bounded --baseline-bounded \
  --baseline-revision 309b5cc --products 39528 --days 65 --name-prefix-repeats 1
python -m scripts.profile_index_baseline --calculation --bounded \
  --products 39528 --days 65 --name-prefix-repeats 1
```

## Doğrulama durumunu ayrı köke alma

Yeni plan, kod parmak izini doğru şekilde değişmiş görür. Üretim doğrulama kökünde `--restart` çalıştırmayın. Aşağıdaki klonlama komutu kaynak kökün hazır ve boşta olduğunu doğrular. Eski motor dosyasının `309b5cc` özetiyle, kalan yöntem ve kod dosyalarının güncel yapılandırmayla eşleşmesini ister. Çıkarımın dosya sağlamalarını, bölüm girdi imzalarını, çıktı sağlamalarını ve gerekli Parquet sütunlarını kontrol eder. Yeni kökte plan güncellenir. Parquet verileri aynı dosya sisteminde hard link ile paylaşılır. Yarım hesap ve SQLite dosyaları taşınmaz. Kaynak kökteki dosya içerikleri ile işaretçiler korunur. İki kökün Parquet dosyaları elle düzenlenmemelidir.

```bash
work="$HOME/inflation-engine-test"
repo="$HOME/normal-inflation-project"
runtime="$HOME/inflation-runtime"
original="$runtime/phase41-validation"
isolated="$runtime/phase42-validation"
py="$repo/venv/bin/python"

cd "$work"
"$py" -m backend.app.services.migrate_compact_checkpoints --source "$original" --target "$isolated"

unit="inflation-compact-$(date -u +%Y%m%dT%H%M%S)-$$"
systemd-run --user --wait --pipe --unit="$unit" \
  -p WorkingDirectory="$repo/backend" -p MemoryAccounting=yes -p CPUAccounting=yes \
  -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=3h -p Nice=10 \
  --setenv=PYTHONPATH="$work" --setenv=PYTHONUNBUFFERED=1 --setenv=OMP_NUM_THREADS=1 \
  --setenv=OPENBLAS_NUM_THREADS=1 \
  "$py" -u -m backend.app.services.incremental_index \
  --state "$isolated" --sources 01 02 03 04 05 06 07 08 09 10 11 12 13 \
  --base 2026-11 --until 2026-11-30 --timeout 60 --batch-rows 8192 --partition-rows 16000 \
  --scratch-mib 768 --disk-mib 1536 --min-free-mib 256 --keep-versions 2
```

Gerçek doğrulama kökü başka bir path'teyse yalnızca `original` değişkenini değiştirin. PostgreSQL sağlayıcı kimliğinin eşleşmesi için aynı bağlantı ayarları kullanılmalıdır. Tamamlanmış ilk dört bölüm varsa `extraction_resumed` ve `division_resumed` görünür. `database_rows_extracted=0` beklenir. Python RSS ve SQLite ölçümlerini JSON aşama loglarıyla, toplam hizmet belleğini ve swap'ı systemd muhasebesiyle karşılaştırın. Tam kapsam eşdeğerliğinde ürün anahtarı `period_type, period, sub_category_number, key` olmalıdır. Aktif servis ayarı değiştirilmediği için geri dönüş eski kod ve eski kökü kullanmaktır. Klon bağımsız bir test köküdür.

## Sonraki aşamalar

- Bölüm 05 veya başka bir bölüm kompakt SQLite ile hâlâ sınıra girerse, bir kez taranmış girdi dosyalarını deterministik kimlik bölümlerine ayırmak gerekir. Faz 4.1'in kalıcı bölüm sonuçlarının altına ürün bölümü checkpoint'leri eklenebilir. Bölümün tamamına ait kaynak sıklığı önceden çıkarılmalı. R18 ve otel kimlikleri bölümler arası parçalanmamalı. Jevons hesabı gerekli kalem-ay toplamları ve sayımlarından yapılmalı. Köprüler için aynı ürünün bağımlı dönem fiyatlarına erişim korunmalı.
- Yerel Kasım karşılaştırma arşivi Ekim 2026 bazlıdır. Çıktı şeması eski yayıncı tarafından okunabilir ve kullanıcı tarafından bildirilen RMS karşılaştırmasının kaynağıdır. Kasım bazlı üretim durumuna aktarım için bütün kaynak-ay girdi parmak izleri, tarihsel revizyon kanıtı ve yöntem/ağırlık sürümü eşleşmesi doğrulanmadı. Bu nedenle çıktı arşivinden bootstrap eklenmedi. Doğrulanmış Phase 4.1 çıkarımını klonlamak ayrı bir yoldur.
- Mevcut fiyat ve ürün meta veri sorguları, tüm kaynaklarda ekleme, güncelleme ve silmeyi bildiren güvenilir bir cursor sağlamıyor. Kesin mutabakat bütün pencereyi okumaya devam eder. İleride yakın dönemi yeniden okuyan ve önceki mühürlü ayları kullanan sonuç ancak geçici önizleme olabilir. Zamanlanmış tam mutabakat eski ayların düzeltme ve silmelerini yakalamalıdır. Kesin artımlı çıkarım için fiyat ve meta veri değişiklikleri, silinen satırın dönemi ve eski/yeni COICOP eşlemesi aynı doğrulanabilir kaynak sınırına bağlanmalıdır.
