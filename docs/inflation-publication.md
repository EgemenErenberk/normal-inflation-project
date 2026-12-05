# Faz 4 otomatik enflasyon yayını

## Yayın sözleşmesi

`backend.app.services.publish_inflation`, Faz 3'ün `production-state/current.json` işaretçisini bir kez okur ve hesap sürümünü çalışma boyunca kilit altında tutar. Eski `groups.json` ve `index_run_info.json` girişleri `--legacy` ile desteklenir. Faz 3 sürümündeki kaynak kapsamı, sorgu penceresi ve yöntem ayarları manifestten okunur. Kaynak ve kanonik bölümün sınıflandırılmış son gözlem günleri, arşivlenmiş günlük Parquet bölümlerinden türetilir. Kayıt günü yoksa tarih boş kalır. Çıkarım kesimi gözlem tarihi olarak kullanılmaz.

Tam yayın kapsamı 13 kaynak grubunun başarılı mutabakatını gerektirir. `--allow-partial` ayrı bir önizleme dizininde eksik kaynak kapsamına izin verir, öncü sonuç kısmi pencere olarak işaretlenir ve tam sepet düzeyleri boş kalır. Başarılı mutabakat, ayın tamamlandığı ya da sepet kapsamının tam olduğu anlamına gelmez. Kaynaklar salt okunur tünelden okunur. Faz 3'ün geçmiş pencereyi yeniden okuma davranışı ve çapraz COICOP kayıtları korunur.

Her doğrulanmış sürüm `category-inflation.json`, `preliminary/YYYY-MM/{summary.json,groups.csv,items.csv,excluded.csv}`, `basket.parquet` ve `publication.json` içerir. Aynı yayın kökü bir baz dönemini ve kaynak kapsamını temsil eder. Baz veya kapsam değişecekse ayrı kök kullanılır. Birden çok aylık karşılaştırma birlikte saklanır. Daha zayıf yeni bir öncü çıktı, önceki geçerli karşılaştırmanın üzerine yazılmaz. Kategori geçmişi aynı bazda birleştirilir. On iki ay önce geçerli karşılaştırma yoksa yıllık değer boş kalır.

## Yöntem ve bellek

- **Kategori** aynı COICOP kaleminde tutulan ürün oranlarının Jevons geometrik ortalamasını ve mevcut ağırlıklı kategori birleştirmesini kullanır.
- **Öncü manşet** her uygun kalemdeki ürün oranlarının kareli ortalamasını, ardından ortak TÜİK ağırlıklarına göre ağırlıklı ortalamayı kullanır. Ekim–Kasım, Kasım bazlı sürümde doğrudan iki ayın ürün fiyatlarından doğrulanır. Ürün eşleşmeleri, fiyat oranları, uç değer bayrakları ve kalem eşiklerinin denetimi tamamlanmadan sonuç kullanılmaz. Kasım'dan sonraki karşılaştırmalarda aynı baz zincirinin iki komşu ayı ve doğrulanmış doğrudan kalem bağlantısı gerekir. Atlanmış ayları bağlayan köprüler aylık öncü hesaba girmez.
- **Tam sepet** mevcut hiyerarşik formülü, tam ağırlık kapsamı kuralını ve motorun baz dönemini korur. Kasım bazlı bir seviye Kasım bazlı yayımlanır.
- Ürün düzeyinde yalnızca gereken sütunlar ve aylar okunur. Bileşik anahtar `period, sub_category_number, key` ile disk tabanlı SQLite kullanılır. Aylık dosyalar sırayla ve varsayılan 8.192 satırlık gruplarla işlenir. Kategoriler belleğe yalnızca kalem-ay özetlerini alır. Manşette benzersiz ürünler küresel olarak sayılır. Aynı ürün iki COICOP kalemine girerse her kalemin hesabında korunur, küresel benzersiz ürün sayısında bir kez sayılır.
- SQLite için varsayılan 384 MiB, yayın kökü için 768 MiB ayrılır. Kalıcı boyut sabit bağları bir kez sayar. Geçici disk ölçümü örneklenir. SQLite sıralama dosyaları ve işletim sistemi önbelleği bu ölçümün dışında kalabilir. Tam sepetin kalem-ay tablosu ve son kategori JSON içeriği bellekte tutulur.

## API, saklama ve geri alma

FastAPI hizmetine `PUBLICATION_ROOT=$HOME/inflation-runtime/publication` verildiğinde `CATEGORY_INDEX_PATH`, `PRELIMINARY_BASKET_PATH` ve `BASKET_INDEX_PATH` karşılıkları tek bir nesilden okunur. `PUBLICATION_ROOT` ayarlanmazsa mevcut üç dosya yolu geçerlidir. API hesap motorunu çalıştırmaz. Sürüm dizini kategori önbelleğinin anahtarına dahil olduğundan yayın değiştiğinde süreç yeniden başlatılmadan yeni içerik okunur.

Her istek `X-Inflation-Generation` yanıt başlığını alır. Birden çok isteğin aynı sürümden gelmesi gerekiyorsa istemci bu başlığı sonraki isteklerinde geri gönderir. Saklama sınırı nedeniyle sürüm kalktıysa API HTTP 409 döndürür. Mevcut React istemcisi ayrı istekleri sürüm başlığıyla bağlamaz. Yayın anına denk gelen bağımsız istekler farklı sürümleri görebilir.

Yayıncı aday dosyaları doğruladıktan ve diske yazdıktan sonra `current.json` dosyasını tek işlemle değiştirir. Hesap veya doğrulama hatası eski işaretçiyi korur. Saklama temizliği API okuyucularının ortak kilidini bekler. Varsayılan üç yayın sürümü saklanır ve etkin sürüm her zaman korunur. Dışarıdan bir sürüm dosyasını okuyan araçlar aynı `readers.lock` üzerinde ortak kilit tutmalıdır. Motor sürümleri otomatik silinmez. Disk kısıtında yayın durur. Motor arşivlerini silmeden önce tüketicileri ve etkin motor işaretçisini operatör kontrol eder.

Geri almak için önce saklanan sürümleri ve `publication.json` dosyalarını inceleyin. Ardından ilgili test veya üretim kökü için aynı işletim kullanıcısıyla bu komutu çalıştırın.

```bash
"$HOME/normal-inflation-project/venv/bin/python" -m backend.app.services.publish_inflation \
  --out "$HOME/inflation-runtime/publication" --rollback RETAINED_GENERATION_ID
```

Tarayıcı veya HTTP istemcisinde kategori, öncü ve sepet yollarının sürüm başlığını kontrol edin. Sorunlu bir aday kesintiyle kaldıysa yeniden çalıştırmak güvenlidir. Yayıncı kendi yarım kalan staging dizinlerini sonraki çalışmada temizler.

## Linux doğrulaması

Bu komutlar var olan motor durumunu salt okunur olarak tüketir, test yayınını ayrı bir köke yazar. Kaynak 08 veya kaynak 10 alt kümesi için ayrı bir çıktı kökü ve `--allow-partial` kullanın. Gerçek tam kapsam doğrulamasında bu bayrağı çıkartın.

```bash
work="$HOME/inflation-engine-test"
runtime="$HOME/inflation-runtime"
py="$HOME/normal-inflation-project/venv/bin/python"
run="inflation-publication-check-$(date -u +%Y%m%dT%H%M%S)-$$"
test_out="$runtime/benchmarks/$run"
mkdir -p "$runtime/benchmarks"

systemd-run --user --wait --pipe --unit="$run" \
  -p WorkingDirectory="$work" -p MemoryAccounting=yes -p CPUAccounting=yes \
  -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% \
  -p Nice=10 -p RuntimeMaxSec=600 --setenv=PYTHONUNBUFFERED=1 \
  --setenv=PYTHONPATH="$work" --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 \
  "$py" -u -m backend.app.services.publish_inflation \
  --state "$runtime/production-state" --out "$test_out" --allow-partial 2>&1 | tee "$test_out.log"
status=${PIPESTATUS[0]}
printf 'systemd-run exit=%s\n' "$status"
if [ "$status" -eq 0 ]; then du -sh "$test_out"; fi
```

Yayın JSON raporunda tepe süreç belleğini, CPU/duvar süresini ve disk kullanımını kontrol edin. `systemd-run --wait` ayrıca cgroup kullanımını gösterir. Faz 4 için gerçek kaynak ve 300 MiB cgroup kabulü ayrıca ölçülmelidir. Tam uçtan uca ölçümde çıkarım ile yayın aynı kullanıcı hizmeti sınırları altında çalışır. Faz 3 çıkarım süresi veri büyüdükçe 600 saniyeyi aşabilir ve önceki yayın korunur.

## Kullanıcı hizmeti şablonları

Yetkili kurulumda `deploy/systemd` altındaki birim dosyalarını `~/.config/systemd/user/` altına kopyalayın. Gerekirse kod ve venv yollarını hizmetin `ExecStart` satırında değiştirin. `~/inflation-runtime/pipeline.env` dosyası için örnek değerler aşağıdadır.

```ini
INFLATION_BASE=2026-11
INFLATION_STATEMENT_TIMEOUT=30
INFLATION_ENGINE_DISK_MIB=1280
INFLATION_ENGINE_SCRATCH_MIB=768
INFLATION_PUBLICATION_DISK_MIB=768
INFLATION_PUBLICATION_SCRATCH_MIB=384
INFLATION_PUBLICATION_KEEP=3
```

`INFLATION_SOURCES` boş olduğunda 13 kaynak çalışır. Kısmi test için boşlukla ayrılmış kaynak kodları ve ayrı `INFLATION_RUNTIME` kullanılır. `INFLATION_CUTOFF` eksikse hizmet İstanbul saatine göre günün tarihini alır. Salt okunur SSH tüneli önceden açık olmalıdır. Birim zamanlamasını açmadan önce test kökünde sonuçları inceleyin. Bu değişiklik kapsamında kurulum, zamanlama aktivasyonu veya üretim yayını yapılmadı.

## Yerel benchmark

Windows'ta 13 sentetik bölüm, 520.000 aylık ürün satırı ve 3.720.165 bayt Parquet girişi. Eski yol bellekte ürün çerçeveleriyle materyalizasyonu, yeni yol doğrulama ve atomik yayın dahil güncel CLI işini ölçer.

| Ölçüm | Eski yol | Sınırlı bellekli yayın |
| --- | ---: | ---: |
| Tepe süreç belleği | 305,25 MiB | 148,39 MiB |
| Duvar süresi | 2,41 sn | 6,50 sn |
| CPU süresi | 2,45 sn | 6,39 sn |
| Geçici disk tepesi | 0 bayt | 51.922.971 bayt |
| Kalıcı çıktı | 213.959 bayt | 277.292 bayt |
| Öncü aylık sonuç | +%12 | +%12 |
| Benzersiz ürün | 20.000 | 20.000 |

Yerelde tekrar etmek için `python -m scripts.profile_inflation_publication --products 20000` komutunu kullanın. Sonuçlar Linux cgroup ölçümü yerine geçmez.

Yerel Ekim bazlı gerçek veri arşiviyle yayın 32,21 saniyede tamamlandı. CPU süresi 31,94 saniye, tepe süreç belleği 165,74 MiB, geçici disk tepesi 227.001.221 bayt ve kalıcı çıktı 531.299 bayttı. Ekim–Kasım karşılaştırması **+%0,5705450383**, **%77,328746545 ortak ağırlık**, **369 kalem** ve **524.320 benzersiz seri** verdi. Bu değerler mevcut arşiv raporuyla ve yerelde aynı sürüme sabitlenen üç FastAPI yolunun okuduğu yayınla eşleşti. Kasım bazlı ilk karşılaştırma kontrollü testle doğrulandı. Canlı Kasım bazlı sürüm ve Linux cgroup ölçümü açık.
