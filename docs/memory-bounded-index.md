# Faz 2 bellek sınırlı enflasyon hesabı

Kaynak 08 çıkarımı Faz 1'de 1.127.413 sınıflandırılmış gözlem yazdı. Linux işi 01, 05, 06 ve 07 kanonik bölümlerinden sonra 300 MiB sınırında sonlandı. Tam bölümün ham gözlemlerini, ürün anahtarlarını ve fiziksel ileri doldurma satırlarını tutan hesaplama yolu bellek riski taşıyordu. OOM sırasında çalışan fonksiyon mevcut kayıtlardan belirlenemiyor. Çevrimdışı çalıştırıcıdaki `--reference` seçeneği bu yolu aşama loglarıyla incelemeye yarar.

## Hesaplama

- Parquet, varsayılan 8.192 satırlık gruplar halinde okunur. Normalleştirilmiş ürün kimliğinin bütün geçmişi aynı disk bölümünde buluşur. Paket çakışmaları, konaklama rezervasyon farkı ve R18 mevcut ürün anahtarı kodundan geçer.
- Hafta ve ay için ileri doldurulan günlerin dönemle kesişimi sayılır. Gözlenen günlerin fiyat ortalaması, geçerlilik, sadece doldurma içeren dönemler ve son gözlem tarihi referansla aynı kuralları kullanır. Günlük hesap mevcut ileri doldurma yolunu çalıştırır.
- Kaynak sıklığı tüm ilgili kanonik bölümün gözlenen günlerinden bulunur. Kalem Jevons oranı tüm geçerli, eşleşmiş ve uç değer olmayan ürünlerin birleştirilmiş log oranlarından hesaplanır. Zincir ve köprü kuralları korunur.
- Aylık ürün ve kalem Parquet dosyaları sepet, öncü ve kategori hesaplarının tekrar tüketebileceği ara çıktılardır. Tarihsel düzeltme tespiti, bağımlı dönemlerin yeniden hesabı ve yayımlama otomasyonu ayrı aşamalardır.
- Satır sınırı varsayılanı 16.000, SQLite sayfa önbelleği 8 MiB ve hesap veritabanı sınırı 1 GiB. Bir kimlik tek başına satır sınırını aşarsa çalışma hata verir. Bölüm geçişinde önceki tampon ile sıradaki kimliğin satırları kısa süre birlikte tutulabilir. SQLite dış sıralama dosyaları, girdi Parquet ve çıktı bu veritabanı kotasının dışındadır. Satır sınırları keyfi uzun metinler için bir bayt garantisi vermez.

## Yerel karşılaştırma

Windows, aynı 975.000 sentetik gözlem ve 15.000 ürün, ayrı Python süreçleri.

```bash
python -m scripts.profile_index_baseline --calculation --baseline-revision 53e04a4 --products 15000 --days 65
python -m scripts.profile_index_baseline --calculation --bounded --products 15000 --days 65
```

| Ölçüm | Faz 1 | Faz 2 |
| --- | ---: | ---: |
| Tepe süreç RSS | 453,36 MiB | 172,86 MiB |
| Duvar süresi | 5,432 sn | 59,755 sn |
| CPU süresi | 4,922 sn | 58,453 sn |
| Geçici girdi Parquet | 6.941.155 bayt | 6.941.155 bayt |
| Geçici hesap SQLite | 0 bayt | 155.779.072 bayt |
| Kalıcı çıktı | 178.448 bayt | 328.054 bayt |

Şubat, Mart ve Nisan endeksleri iki hesapta da gösterim hassasiyetinde 100, 112 ve 112. Mart ve Nisan'da 15.000 eşleşme var. Regresyon testleri metinler, sayımlar ve bayrakları bire bir, kayan noktalı değerleri mutlak ve bağıl `1e-12` toleransla karşılaştırır.

## Linux doğrulaması

Aşağıdaki Bash komutlarını güncel test worktree'siyle çalıştırın. Çıktılar her deney için yeni bir dizine gider. Süreç RSS ve SQLite boyutu, her aşamada hemen boşaltılan JSON loglarında bulunur. `systemd-run --wait` cgroup kaynak kullanımını ayrıca raporlar. Cgroup tepe belleği dosya önbelleğini de içerebilir. `du -sb` kalıcı çıktı boyutunu verir. Başarısız çalışmada geçerli sonuç işareti aranmalıdır.

```bash
repo="$HOME/normal-inflation-project"
work="$HOME/inflation-engine-test"
python="$repo/venv/bin/python"
runtime="$HOME/inflation-runtime"
input="$runtime/benchmarks/optimized-08-20261205-095526/tmptapesty7/source-08"
mkdir -p "$runtime/benchmarks"

bench() {
  local name="$1" cwd="$2" module="$3" unit out rc
  shift 3
  unit="inflation-${name}-$(date -u +%Y%m%dT%H%M%S)-${BASHPID}"
  out="$runtime/benchmarks/$unit"
  systemd-run --user --wait --pipe --unit="$unit" \
    -p WorkingDirectory="$cwd" -p MemoryAccounting=yes -p CPUAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% \
    -p RuntimeMaxSec=600 -p Nice=10 \
    --setenv=PYTHONPATH="$work" --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 \
    "$python" -m "$module" "$@" --out "$out" 2>&1 | tee "$out.log"
  rc=${PIPESTATUS[0]}
  printf 'systemd-run exit=%s\n' "$rc" | tee -a "$out.log"
  if [ -f "$out/benchmark.json" ] || [ -f "$out/groups.json" ]; then du -sb "$out"; fi
  return "$rc"
}

# Eski çıkarımın tamamlandığını Linux günlüğünden doğruladıktan sonra.
offline=(--stage "$input" --base 2026-11 --until 2026-11-30
         --expected-observations 1127413 --expected-bytes 33632739 --confirm-extraction-complete)
bench offline-canonical-08 "$work" backend.app.services.offline_index "${offline[@]}" --divisions 08
bench offline-source-08 "$work" backend.app.services.offline_index "${offline[@]}"

# OOM aşamasını araştırmak gerekirse aynı cgroup ayarlarıyla referans.
# bench reference-08 "$work" backend.app.services.offline_index "${offline[@]}" --divisions 08 --reference

# Mevcut backend/.env içindeki PostgreSQL bağlantısını kullanır.
for source in 10 08; do
  bench "postgres-$source" "$repo/backend" backend.app.services.postgres_index \
    --base 2026-11 --until 2026-11-30 --divisions "$source" --timeout 30 || break
done
```

`source-08` arşivi 08 dışındaki kanonik bölümlere de girdi sağlar. İki çevrimdışı deney de yalnızca bu kaynağı kapsar. Manifestli aşama kökü 13 kaynak grubunun tamamını doğrulayabiliyorsa rapor `all_source_groups` kapsamı gösterir. Kaynak 10 için 171.082 sınıflandırılmış gözlem ve altı karşılaştırılabilir kalemi kontrol edin. Kaynak 08 için 1.127.413 sınıflandırılmış gözlemi, mevcut altı kanonik bölümü, sıfır swap ve başarılı çıkışı kontrol edin. Çevrimdışı doğrulama çıkarım manifesti veya operatörün doğruladığı kayıt sayısı ister. Manifest yoksa dönem kapsamı için kaynak günlüğü gerekir. Gerçek Linux ölçümü tamamlanana kadar kabul açık kalır.
