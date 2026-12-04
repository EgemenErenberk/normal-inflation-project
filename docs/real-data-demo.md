# Gerçek veri demosu

Demo mevcut PostgreSQL erişimini ve SSH tünelini kullanır. Backend komutlarını `backend` klasöründen çalıştırın. Böylece yerel `.env` okunur. Aşağıdaki PowerShell komutları repo kökünden başlar. Başka bir ortamda `$python` değerini bağımlılıkların kurulu olduğu Python ile değiştirin.

```powershell
$env:PYTHONPATH = (Get-Location).Path
$python = "$env:LOCALAPPDATA/Programs/Python/Python313/python.exe"
Set-Location backend
& $python -m backend.app.services.coverage --start 2026-02 --end 2026-11 --out ../docs/coverage-2026.csv
& $python -m backend.app.services.postgres_index --base 2026-02 --until 2026-04-08 --divisions 01 02 03 04 05 06 07 08 09 10 11 12 13 --allow-partial --out ../.demo-data/new-run
& $python -m backend.app.engine.basket_index --base 2026-02 --items ../.demo-data/new-run/item_index_month --out ../.demo-data/basket.parquet
$env:BASKET_INDEX_PATH = (Resolve-Path ../.demo-data/basket.parquet).Path
& $python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

İkinci terminalde `frontend` klasöründen `$env:VITE_USE_MOCK_DATA = 'false'` ve `npm.cmd run dev` komutlarını çalıştırın. Panel `http://localhost:3000` adresinde açılır. Göreli API adresi Vite üzerinden yerel FastAPI’ye yönlendirilir.

## Kapsam ve baz

Kapsam CSV’si veri toplama grubu başına pozitif ve sonlu günlük fiyat satırlarını, ürün ve kaynak çiftlerini, kaynakları ve 7 haneli kodları sayar. Bir veri toplama grubu başka ana gruplara ait COICOP kodları da içerebilir. Önceki aya eşleşme oranının paydası önceki ayda geçerli fiyatı olan ürün ve kaynak çiftleridir. Bu ilk tarama ürün motorunun günlük gözlem ve uç değer kurallarını uygulamaz. `no_prices` sorgunun tamamlandığını ve veri bulunmadığını, `57014` PostgreSQL sorgusunun zaman aşımına uğradığını gösterir. Ağırlık hiyerarşisine bağlanamayan ürünler ayrı sütundadır.

Şubat–Kasım 2026 taraması 130 grup-ay hücresini kapsadı. 79 hücrede fiyat bulundu, 51 sorgu boş döndü. İlk turdaki zaman aşımları sorguyu yeniden düzenleyerek ve Ekim–Kasım aylarının ağır sorgularını yedi günlük bloklara bölerek çözüldü. Şubat ayındaki 11 boş hücre tamamlanmış sorgulardan geldi. Ekim ve Kasım’da 13 veri toplama grubunun tamamında fiyat bulundu. Ekim, ölçülen aralıkta bu koşulu sağlayan ilk ay ve baz adayıdır. Ekim’den Kasım’a lokanta ve konaklama kaynak grubunda önceki ay ürünlerinin yalnızca yaklaşık %4’ü eşleşti. Bu oran günlük motorun kalem bazındaki zincir şartından ayrıdır.

Ekim adayı ayrıca 7 Kasım 2026 kesimiyle 13 kaynak üzerinden çalıştırıldı. Ekim’de 397 ürün kalemi geçerli sonuç üretti. Ağırlıklı kapsam %90,24. Gıda, alkollü içecek ve tütün, mobilya, sağlık ve bilgi-iletişim grupları tam kapsamlı baz değeri üretti. Ulaştırmada kapsam %66,53, eğlence ve kültürde %63,33, sigorta ve finansal hizmetlerde %0. Tam sepet koşulu sağlanmadığı için genel endeks boş. Aday çıktı `.demo-data/october-basket.parquet` dosyasında ve yeniden çalıştırmak için yukarıdaki iki endeks komutunda `--base 2026-10`, çıkarım komutunda `--until 2026-11-07` ve yeni bir çıktı klasörü kullanılabilir.

Şubat 2026 pilotun geçici bazı olarak korundu. Bu ayda 13 gruptan yalnızca gıda ve konut için günlük fiyat bulundu. Bölüm kapsamı ve art arda ayların bağlantısı doğrulanmadan genel endeks için yeni baz seçilmedi. Üretim hesabında `--allow-partial` seçeneğini kaldırın. Her yeniden çalıştırma için boş bir çıktı dizini kullanın. Varsa mevcut Task 3.4 Parquet çıktısı doğrudan ağırlıklı motora verilebilir.

Varsayılan komşu dizinlerde `InflationResearchStudy` veya `pipeline_output` bulunmadı. Demo Parquet dosyaları salt okunur PostgreSQL sorgularından yeniden üretildi. Uzak ayları küçük parçalarda denemek için kapsam komutuna `--divisions` ile grup kodunu ve `--chunk-days 7` seçeneğini ekleyin.

13 veri toplama grubu tarandı. `01`, `03`, `04` ve `05` kaynakları seçili pilot penceresinde sınıflandırılmış gözlem verdi. Diğer kaynak gruplarında bu pencerede sınıflandırılmış gözlem bulunmadı. Ürünler kaynak klasörüne göre elenmeden, referans verisindeki 7 haneli COICOP kodlarının ana grubuna taşındı. Böylece on ana grup için en az bir kalem sonucu hesaplandı. Genel endeks iki tamamlanmış ayda da boş döndü. Hesaplanan sepet payı Şubat için %37,11 ve Mart için %20,51. Bu oranlar toplam TÜİK sepetindeki hesaplanabilir bölümü gösterir.

PostgreSQL pilotunda seri anahtarı kaynak ve Task 3.4’ün normalleştirdiği ürün adıdır. Motor fiziksel miktarı ürün adından çıkarabildiği serilerde birim fiyatı, diğerlerinde raf fiyatını kullanır. Fiyat türü seri anahtarının parçasıdır. PostgreSQL çıkarımı pozitif fiyatları deneme hesabına alır. Araştırma hattındaki kaynak uygunluk işaretlerinin canlı şemadaki karşılığı ayrıca doğrulanmalıdır.

Uzak tablolarda günlük fiyatlar tarih dilimlerine göre okunur. Ürün bilgisi, yalnızca o dilimlerde gözlemi olan kimlikler için ayrı sorgulanır. Ardından gözlemler 7 haneli ürün kalemine göre birleştirilir. Bu yol, iki büyük uzak tabloyu tek sorguda birleştiren çıkarımın zaman aşımı riskini azaltır.

## Konut pilotu

Şubat ve Mart 2026 tamamlanmış aylar olarak işlendi. Bağımsız kontrol, su tedariki kaleminde (`0441101`) aynı kaynak ve ürün adı için günlük fiyatları geometrik ortalamayla birleştirdi. Aylık fiyat da günlük fiyatların geometrik ortalamasıdır. İki ayda en az beş gözlem olan seriler eşleştirildi ve oranı `[1/1,8; 1,8]` dışında kalanlar çıkarıldı.

- ASKİ’nin 0–15 m³ tarifesi Şubat ayında 28 günlük gözlemle 46,53 TL, Mart ayında 31 günlük gözlemle 50,00 TL verdi.
- 13 eşleşmenin Mart Jevons endeksi bağımsız hesapta 104,02670882878293, motorda 104,02670882878289. Mutlak fark yaklaşık 4,3 × 10⁻¹⁴.
- Gaz alt sınıfının Mart endeksi 100,765847. Doğalgaz için 100,611497 ve tüpgaz için 101,283281 seviyelerine sırasıyla 1,0818 ve 0,3227 TÜİK ağırlıkları uygulandı.
- Konut grubunun hesaplanabilen payı Şubat ve Mart için %37,6246. Pilot çıktısının toplam sepet payı %4,289956. Konut ana grubu ve genel endeks bu dönemlerde boş döner.
- Son toplu çalıştırmada konut kapsamı Şubat’ta %40,0680, Mart’ta %37,6246. Beş haneli alt sınıf ağırlıkları üzerinden yapılan bağımsız kapsam kontrolü iki ayda da 0,0004 yüzde puanı içinde eşleşti. Küçük fark üst ve alt seviyedeki TÜİK ağırlık yuvarlamasından kaynaklanır.
- Gıda grubundaki `0113191` kaleminden gerçek bir 500 g ürünün 310 TL raf fiyatı 620 TL/kg olarak hesaplandı. Yedi gözlemle hesaplanan aylık birim fiyat bağımsız kontrolle eşleşti. Gıda çıktısında aynı kalem ve seri anahtarı altında raf ve birim fiyatı birlikte görülmedi.
- `0111121` kaleminde aynı kaynak ve ürün adına ait 2 kg ve 1 kg paketler aynı gün sırasıyla 150 TL ve 84,50 TL idi. Bunlar 75 TL/kg ve 84,50 TL/kg değerlerine karşılık gelir. Motor aynı gün satışta olan iki miktarı ayrı serilerde tuttu.

Hesap, ayrı ağırlığı bulunmayan 7 haneli kalemlere kendi 5 haneli ebeveyni içinde eşit pay verir. Tamamlanmış ve aynı bazla karşılaştırılabilir kalemler kullanılır. Eksik dallar endeks üretmez, kapsam hesaplanır. Alt seviyede ağırlıklar ebeveynin tam çocuk kümesinin toplamına bölünür. Yıllık değişim tam 12 ay önce aynı serinin endeksi varsa hesaplanır. Demo sonuçları geçicidir.

## Ulaştırma veri kontrolü

Ekim 2026’da `0722101` ve `0722201` kodlarına bağlanan 20 fiyat satırı, Arabam kaynağındaki 13 otomobil ilanına aitti. Motor bu kaynaktan gelen ilanları motorin ve benzin hesabından çıkarıyor. Hangi otomobil kalemine taşınacakları doğrulanıncaya kadar ilanları mevcut kodlarıyla yeniden sınıflandırmıyoruz.

Opet ve Petrol Ofisi kaynakları Ekim sorgusunda bu iki kod için fiyat döndürmedi. Kasım’da 20–30 Kasım arasında 10 gözlem gününde litre cinsinden 4.100 fiyat kaydı bulundu. Bu kayıtlar Ekim ile Kasım arasında yakıt endeksi bağlantısı kurmak için Ekim’e ait gözlem sağlamıyor.

Şirketlerin fiyat arşivleri Ekim boşluğunu tamamlamak için incelendi. Petrol Ofisi arşivi Adana için 31 Ekim günü fiyat verdi. Opet arşivi Adana Merkez için 12 Ekim tarihi gösterdi. İki arşivde de 1 Ekim için KDV dahil benzin ve motorin gözlemi var. Opet’te 20 Kasım için görülen 73,08 TL/L benzin ve 90,67 TL/L Ultra Force motorin fiyatları veritabanındaki Adana Merkez kayıtlarıyla eşleşti. Opet arşiv tablosunda motorinin Ultra Force adıyla yer aldığı görülüyor. EcoForce serisi için ayrı ürün doğrulaması gerekiyor. İl/ilçe düzeyi, ürün, vergi ve birim doğrulanmadan arşiv fiyatları mevcut serilere eklenmemeli. Arşivdeki seyrek tarihlerin fiyatın yürürlük başlangıcı mı yoksa yalnızca gözlem tarihi mi olduğu ayrıca doğrulanmalı.

- [Opet fiyat arşivi](https://www.opet.com.tr/fiyat-arsivi)
- [Petrol Ofisi fiyat arşivi](https://www.petrolofisi.com.tr/arsiv-fiyatlari)

## Doğrulama ve yayın

`python -m pytest backend/tests` çalıştırıldı. 49 test geçti. Ayrı araştırma reposu bu makinede olmadığı için 12 veri yükleme testi atlandı. Paket normalizasyonu dosyasını kullanan testler için `INFLATION_UNIT_SCRIPT` yerel betiğe ayarlandı. Frontend’in ayrı test komutu yok. Gerçek veri bayrağıyla `npm.cmd run build` başarılı oldu ve Vite büyük JavaScript paketi uyarısı verdi.

Canlı fiyat API’sinde art arda iki sayfanın kayıtları tek dört kayıtlık istekle karşılaştırıldı. Ürün geçmişi, kategori filtresi, arama, tarih filtresi ve endeks grafiği masaüstü ve mobil tarayıcıda denendi. Konut pilotundaki 104,03 panel değeri, API ve Parquet sonucuyla eşleşti. Kontrollü 503 yanıtı uygulamada hata ekranını açtı ve “Tekrar dene” düğmesiyle panel gerçek API yanıtına döndü.

Yayın için kalan işler, zaman aşımına uğrayan grupları doğrudan erişim veya doğrulanmış Task 3.4 Parquet çıktısıyla tamamlamak, baz ve kapsam politikasını onaylamak, düzenli veri ve endeks üretimi kurmak ve dağıtılan ortamdan salt-okunur veritabanı erişimini sağlamaktır.

Bağımsız pilot sorgusu doğrudan PostgreSQL üzerinde çalışır. Sonuç, Task 3.4 çıktısındaki `period=2026-03` ve `sub_category_number=0441101` satırının `index` alanıyla karşılaştırılır.

```sql
BEGIN READ ONLY;
WITH daily AS (
    SELECT p.source_id, p.product_name, r.price_date, avg(ln(r.price)) AS log_price
    FROM public.raw_prices r
    JOIN public.raw_products p
      ON p.id = r.raw_product_id AND p.category = r.category
    WHERE r.category = '04' AND p.coicop_code = '0441101' AND r.price > 0
      AND r.price_date >= '2026-02-01' AND r.price_date < '2026-04-01'
    GROUP BY p.source_id, p.product_name, r.price_date
), monthly AS (
    SELECT source_id, product_name, date_trunc('month', price_date) AS month,
           count(*) AS days, avg(log_price) AS log_price
    FROM daily
    GROUP BY source_id, product_name, date_trunc('month', price_date)
)
SELECT count(*) AS matched, 100 * exp(avg(b.log_price - a.log_price)) AS jevons
FROM monthly a
JOIN monthly b USING (source_id, product_name)
WHERE a.month = '2026-02-01' AND b.month = '2026-03-01'
  AND a.days >= 5 AND b.days >= 5 AND abs(b.log_price - a.log_price) <= ln(1.8);
ROLLBACK;
```
