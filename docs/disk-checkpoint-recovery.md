# Faz 4.1 disk bütçesi ve checkpoint

Faz 4.2'nin gözlem depolama ölçümleri ve doğrulama durumunu değiştirmeden devam etme adımları [kompakt motor rehberinde](compact-observation-engine.md) yer alır.

## Üretim hatasının nedeni

Önceki `check_disk(reserve)` üç değeri topluyordu: saklanan sürümlerin görünen dosya boyutları, `.pending` altındaki görünen boyutlar ve bölüm hesaplaması için 768 MiB'nin tamamı. `copy_files()` fiziksel kopya yerine `os.link()` kullanıyordu. Ancak iki ayrı dizin taraması aynı inode'u iki kez sayabiliyordu. İlk çalıştırmada önceki sürüm yoksa bu sürümler arası çift sayım oluşmaz. Yine de 1.536 MiB bütçe altında çıkarımdan sonra en az 768 MiB boş bütçe bekleniyordu. Hata metni, bütçe sınırının mı yoksa dosya sistemindeki boş alanın mı aşıldığını kaydetmiyordu. Hesaplama başlamadan oluşan hata sonrası `finally` çıkarımı siliyordu.

## Disk modeli

- Linux'ta `st_blocks × 512` ile ayrılmış bloklar ölçülür. Sürümler, checkpoint ve çalışma dizini aynı inode kümesiyle ölçülür. Windows yerel testinde `st_size` kullanılır ve logda `apparent_bytes` görünür.
- PostgreSQL fiyat parçaları Zstandard ile yazılır. Bir günün küçük parçaları, aynı şema ve yeterli alan varsa batch sınırı korunarak tek Parquet'e toplanır. Satır sırası ve tekrar eden gözlemler korunur. Geçici birleştirme yalnızca bir günlük parçayı etkiler. Değişmeyen kaynak-ay-bölüm girdileri önceki sürümle sabit bağ paylaşır. Hesap adayı da doğrulanmış çıkarım ve bölüm dosyalarına sabit bağ kullanır.
- SQLite kotası `min(--scratch-mib, kalan yönetilen bütçe, boş dosya sistemi alanı − işletim sistemi payı)` ile belirlenir. Kota ayrılmış disk olarak peşinen yazılmaz. Read-only PostgreSQL meta veri önbelleği ve hesaplama sırayla çalışır. Kontroller çalışma sırasında ve checkpoint öncesinde yapılır. `--min-free-mib` varsayılanı 256 MiB'dir ve yayıncı da aynı tabanı uygular.
- Tepe ihtiyacı **saklanan ve yeni girdilerin benzersiz fiziksel toplamı + tamamlanan çıktı + en büyük eşzamanlı çalışma dosyası** olarak hesaplanır. Örnek tahmin olarak 900 MiB girdi/sürüm + 250 MiB SQLite + 100 MiB çıktı yaklaşık 1.250 MiB yapar. Önceki üretim logu bu bileşenleri ölçmediği için 13 grubun gerçek tepe değeri açık. Yerel çalışma dosyasının görünür ölçümü örneklenir. Dosya sistemi meta verisi ve silinmiş fakat açık SQLite spill dosyaları yalnızca dosya sistemi boş alanındaki azalmaya yansıyabilir. Aynı anda başka işlerin alan tüketmesi de boş alan kontrolüne yansır.
- Akış normal çalışırken etkin motor sürümü korunur. Başarılı atomik geçişten sonra varsayılan iki motor sürümü kalır. Okuyucular motor `run.lock` kilidini kullanmalıdır. Yayıncı bunu zaten kullanır. Yayın çıktılarının kendi sürüm ve okuyucu kilidi vardır. Eski motor sürümlerini doğrudan okuyan harici araçlar, motor kilidi olmadan çalışırsa saklama temizliğine karşı korunmaz.

Yerel birleştirme testinde tekrarlı 25.600 sentetik gözlem içeren 64 Zstandard Parquet parçası tek dosyaya indi. Görünen dosya boyutu 425.216 bayttan 15.381 bayta düşerken mantıksal parmak izi aynı kaldı. Aday sürüm için sabit bağ eklendiğinde toplam görünen dosya boyutu yine 15.381 bayttı. Gerçek veride kazanç günlük parçaların sayısı ve sıkıştırılabilirliğine bağlıdır.

## Checkpoint ve yeniden başlatma

`.pending/plan.json` kaynak sağlayıcısı ve bağlantı kimliği özetini, kaynak kapsamını, baz ve kesim penceresini ve girdi/yöntem kodu özetini saklar. PostgreSQL'de her tamamlanan kaynak ve ay, gözlem sayısı, mantıksal girdi parmak izi ve Parquet SHA-256 özetiyle `captures` altında kalıcı hale gelir.

Tek bir salt okunur REPEATABLE READ işlemi başarıyla sona erdiğinde tüm kaynak-ay parçaları `extract` altında bağlanır ve `extraction.json` yazılır. Sadece bu mühürlü girdi hesaplamaya girer. Tamamlanan her kanonik bölüm, girdi parmak izi ve çıktı SHA-256 bilgisiyle ayrı saklanır.

- Hesaplama çökerse aynı komutu yeniden çalıştırın. Mühürlü çıkarım doğrulanır ve PostgreSQL tekrar okunmaz. Geçerli bölüm çıktıları yeniden hesaplanmaz. Yarım bölüm ve geçici SQLite temizlenir.
- PostgreSQL işlemi tamamlanmadan bağlantı kesilirse önceki işlemin snapshot'ı artık açılamaz. Yeni işlem bütün pencereyi yeniden okur ve önceki parçalara ancak içerik eşitliği doğrulandığında bağlanır. Birden fazla girişimden doğrulanmamış parçalar birleştirilmez. FDW sunucuları arasında ortak bir dağıtık snapshot garantisi doğrulanmamıştır.
- Kesim, kaynak kapsamı veya yöntem değişmişse mevcut checkpoint korunur ve işlem durur. Yeni bir yakalama almak için bilinçli olarak `--restart` kullanın veya var olan checkpoint'i yönetilen kökün dışına arşivleyin. `--restart` etkin motor veya yayın sürümünü değiştirmez. Otomasyon betiği, açık bir kesim verilmediyse önce bekleyen checkpoint'in kesimini tamamlar.
- Disk hatasında etkin motor ve aktif yayın yerinde kalır. JSON hata kaydındaki `condition`, `allocated_bytes`, `budget_bytes`, `filesystem_free_bytes`, `minimum_free_bytes` ve `scratch_reserved_bytes` alanlarıyla bütçe veya dosya sistemi sınırını ayırın. Her kaynak-ay ve bölüm kaydında kalan bölüm sayısı ve tamamlanan checkpoint bilgisi bulunur.

## Artımlı PostgreSQL çıkarımı

Mevcut depo sözleşmesinde PostgreSQL ve FDW kaynaklarının tamamı için doğrulanmış bir değişiklik günlüğü yok. Güvenli yol bütün hesaplama penceresini salt okunur olarak mutabakata sokar. Tarihsel düzeltmeler, geç gelen gözlemler, silmeler ve ürün meta verisi değişiklikleri gözlem tarihine bakılmaksızın yakalanır. Eski sürümlerdeki aynı girdi yeniden depolanmaz. **Yeni mutabakatın PostgreSQL aktarım hacmi azalmaz.** Mühürlü checkpoint'ten devamda bu aktarım sıfırdır.

Geçmiş aktarımını atlayabilmek için her kaynağın, hem fiyatları hem sınıflandırma/ürün meta verisini kapsayan, snapshot veya tekrarlanabilir sıra numarasına bağlı güvenilir kaynak-ay değişiklik bildirimi gerekir. Silinen satırın önceki dönemi ve yeniden sınıflandırılan satırın eski ve yeni bölümü bildirimde bulunmalıdır. Cursor boşluğu, kaynak reset'i, bilinmeyen meta veri etkisi veya eksik silme bildirimi bütün ilgili pencere için mutabakatı tetiklemelidir. Maksimum gözlem tarihi tek başına güvenli bir watermark değildir.

## Linux doğrulaması

Önce yetkili bir test worktree'siyle ayrı durum kökünde çalıştırın. Aşağıdaki komut, üretimde kullanılan 1.536 MiB disk bütçesini, 300 MiB belleği, sıfır swap'ı, %50 CPU kotasını ve 13 kaynağı korur. Önceki çıkarım 107 dakika sürdüğü için bootstrap'a üç saat izin verir. Zaman sınırı gerçek tam akış ölçümüyle yeniden değerlendirilmelidir.

```bash
repo="$HOME/normal-inflation-project"
work="$HOME/inflation-engine-test"
operator_state="$HOME/inflation-runtime/phase41-validation"
mkdir -p "$operator_state"
unit="inflation-phase41-$(date -u +%Y%m%dT%H%M%S)-$$"

systemd-run --user --wait --pipe --unit="$unit" \
  -p WorkingDirectory="$repo/backend" -p MemoryAccounting=yes -p CPUAccounting=yes \
  -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=3h -p Nice=10 \
  --setenv=PYTHONPATH="$work" --setenv=PYTHONUNBUFFERED=1 --setenv=PGCONNECT_TIMEOUT=5 \
  --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 \
  "$repo/venv/bin/python" -u -m backend.app.services.incremental_index \
  --state "$operator_state" --sources 01 02 03 04 05 06 07 08 09 10 11 12 13 \
  --base 2026-11 --until 2026-11-30 --timeout 60 --batch-rows 8192 --partition-rows 16000 \
  --scratch-mib 768 --disk-mib 1536 --min-free-mib 256 --keep-versions 2
```

Pilot doğrulamada `extraction_sealed` sonrasında bir test çalışmasını kesip aynı komutu tekrarlayın. `extraction_resumed`, tamamlanmış bölüm varsa `division_resumed`, `database_rows_extracted=0` ve tam hesapla eşit çıktı beklenir. Bütün kaynak mutabakatı, gerçek disk tepe tüketimi ve Linux cgroup ölçümü yerel sonuçlardan çıkarılamaz.
