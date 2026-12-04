# Kasım 2026 veri kapsamı ve Ekim–Kasım karşılaştırması

Bu çalışma ekip incelemesi için ayrı bir öncü hesap üretir. Ekim 2026 yalnızca bu karşılaştırmanın referansıdır. Site mevcut tam sepet kuralını kullanmaya devam eder.

Yerel demoda öncü kalem bağlantısı için kareli ortalama kullanılıyor. Motorun mevcut filtrelerinden geçen ürün fiyat oranlarının kareleri ortalanır ve karekökü alınır. Ortak kalemler önceki TÜİK ağırlıklarıyla birleştirilir. Ekim–Kasım sonucu **+%0,5705450383**, kapsam **%77,328746545** ve kalem sayısı **369**. `items.csv` içinde `relative` kareli ortalamayı, `jevons_relative` önceki motor oranını gösterir. Aşağıdaki Jevons sonuçları ve katkıları önceki doğrulama çalışmasına aittir.

## Yeniden çalıştırma

Mevcut salt okunur PostgreSQL bağlantısı ve SSH tüneliyle, repo kökünden PowerShell komutları:

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PGCONNECT_TIMEOUT = '5'
$python = "$env:LOCALAPPDATA/Programs/Python/Python313/python.exe"
Set-Location backend
& $python -m backend.app.services.daily_coverage --month 2026-11 --out ../.demo-data/november-2026/coverage
& $python -m backend.app.services.postgres_index --base 2026-10 --until 2026-11-30 --divisions 01 03 04 02 06 07 08 10 11 12 05 09 13 --allow-partial --out ../.demo-data/november-2026/engine
& $python -m backend.app.engine.common_basket --engine ../.demo-data/november-2026/engine --coverage ../.demo-data/november-2026/coverage --out ../.demo-data/november-2026/comparison-demo
```

Yeni çıkarım için boş bir motor çıktı dizini kullanın. Günlük kapsam taraması 1 Kasım dahil ve 1 Aralık hariç pozitif, sonlu fiyatları sayar. Tablodaki sayım ürün kalemi uygunluğunu veya dönem eşleşmesini ifade etmez. Kaynak özeti, kayıtlı kaynakların fiyat bulunmayanlarını `no_prices` olarak gösterir. Başarısız tarih dilimlerinde `query_failed` veya `partial_query` kullanılır ve ayrıntılar `queries.json` dosyasına yazılır. Gözlem aralıkları günlük veya haftalık sıklığa işaret edebilir. Tek ay kullanılarak aylık sıklık kesinleştirilemeyen kaynaklar belirsiz olarak kalır.

## Gerçekleşen kapsam

13 grubun her birinde 30 Kasım 2026 tarihli fiyat bulundu. 13 × 30 grup-gün aralığının tamamı başarılı sorgularla tarandı. Kaynak kimliğine bağlanan **20.809.992 pozitif ve sonlu fiyat** sayıldı. Kaynak özetindeki 521 satırın 417’sinde fiyat var, 104’ünde Kasım fiyatı yok. Günlük sayıların toplamı kaynak özetiyle çapraz doğrulandı.

4 Aralık 2026’da PostgreSQL üzerinde günlük kapsam yeniden sorgulandı. 65 tarih diliminin tamamı başarılı oldu. 10.922 günlük kaynak satırı ve 521 kaynak özeti satırı ilk taramayla birebir eşleşti. Ortak sepet, önceki motor çıkarımı ve bu yeni kapsam denetimiyle yeniden üretildi.

Fiyat bulunan 417 kaynaktan 381’i 30 Kasım’a ulaştı. Günlük gözlem örüntüsü gösteren 20 kaynak son haftadan önce bitti. Bunlar Hepsiemlak’ın on şehir kaynağı, sağlık grubunda tanı ve cerrahi hizmetler ile dokuz banka ücret kaynağı. Sağlık kaynağının son gözlemi 16 Kasım. Hepsiemlak kaynaklarının son gözlemleri 20 veya 23 Kasım, banka ücretlerininki 4 veya 5 Kasım. Bu tarihler gözlemin sonunu gösterir. Kaynak kesintisinin nedeni veya normal tarife sıklığı ayrıca teyit edilmelidir. Kalan 16 kaynak daha erken bir tarihte sona erdi ve erken kesinti açısından belirsiz olarak işaretlendi.

## Karşılaştırma yöntemi

Ekim ve Kasım’ın kendi ay kapsamları, ilgili ayda pozitif ve sonlu endeksi olan kalemlerin ağırlık toplamıdır. Bu hesap, ay içinde yeni bir segmentte başlayan kalemleri de içerir. Ekim referansına bağlı ağırlık ayrıca raporlanır. Kasım için motorun yayın gecikmesi kontrolü sürer. Öncü hesabın amacı eldeki takvim ayı verisini incelemektir. `engine_month_complete` alanı motorun tamamlanma koşulunu, `status` alanı veri penceresi ve sorgu durumunu gösterir.

Ortak küme, her iki ayda geçerli endeksi ve Kasım için geçerli dönem bağlantısı olan 7 haneli COICOP kalemlerinden oluşur. 5 haneli alt sınıf içindeki kalemler sınıf payını eşit paylaşır. Üst seviyede her ağırlık kendi kardeş grubunun toplamına bölünerek aşağı taşınır.

- Ortak TÜİK kapsamı, ortak kalemlerin orijinal toplam sepet ağırlığı paylarının toplamıdır.
- Öncü aylık değişim = `100 × Σ(wᵢ × (Kasım endeksiᵢ / Ekim endeksiᵢ − 1)) / Σ(wᵢ)`. Payda yalnızca iki ayda ortak olan kalemlerin ağırlığıdır. Grup hesabında pay ve payda aynı gruba kısıtlanır.
- `items.csv`, kullanılan ve dışarıda kalan bütün kalemleri gösterir. `excluded.csv` eksikleri ağırlığa göre sıralar. Örneğin `current_no_engine_price_rows` ham kaydın bulunmadığı sonucunu vermez. Kayıt, kod veya çıkarım aşamasında elenmiş olabilir. `link_failed_with_outliers` bağlantı başarısızlığına eşlik eden uç gözlemleri belirtir.
- `summary.json` içinde ortak toplam, bağımsız ağırlıklı hesap ve gerçek bir kalemin aylık ürün fiyat seviyelerinden yeniden hesaplanan Jevons bağlantısı yer alır. `groups.csv` ana grupların kapsamını ve öncü değişimini verir. Yıllık değişim boştur.

## 30 Kasım kesimli çalıştırmanın sonucu

- Ekim’in kendi ay kapsamı **%90,2394**. Kasım’ın kendi ay kapsamı **%97,1904**. Ekim referansına bağlı Kasım ve iki ayın ortak kapsamı **%77,3287**, ortak kalem sayısı **369 / 428**.
- Ortak 369 kalemin ağırlık paydası **77,328746545** yüzde puanı. Öncü aylık değişim **+%0,031332**. Dışarıda kalan ağırlık **22,6713** yüzde puanı. Motorun ay sonundan sonra beklediği yedi gün bu 30 Kasım kesimine dahil olmadığı için sonuç ekip incelemesine ayrıldı.
- Günlük kasa ve kaynak özeti sorgularında hata kaydedilmedi. Motor çıkarımında 13 kaynak grubunun tamamı başarılı oldu, her biri 30 Kasım’a ulaştı.
- Dışarıda kalan 59 kalemin 28’inde dönem ürün eşleşmesi yetersiz (**12,9106** puan). 19’unda Ekim motor fiyat satırı yok (**6,7885** puan). 12’sinde Ekim gözlem eşiğini geçen seri bulunmadı (**2,9721** puan).
- Otel ücreti tek başına **2,5896** puan. Ekim’de 400 geçerli seri arşiv kaynaklarından, Kasım’daki 3.808 geçerli seri Enuygun şehir kaynaklarından geldi. Kaynak kimlikleri kesişmedi ve motor sıfır eşleşme buldu. Motorinde (**1,3919** puan), benzinde (**1,2364** puan) ve şehirlerarası otobüs biletinde (**1,2178** puan) Ekim motor fiyat satırı yok. Ham veri, arşiv ve COICOP incelemesi bu nedenleri daha ayrıntılı açıklayabilir.

Bağımsız dönem bağlantısı kontrolünde fiili konut kirası kalemi `0411001` için Ekim ve Kasım ürün fiyat seviyeleri yeniden eşleştirildi. 226 uç oran çıkarıldı, 30.501 eşleşme kaldı. Bağımsız ve motor bağlantı oranı **0,9961631717**. Yazılan `items.csv` üzerinden 369 kalemin ağırlığı ve ağırlıklı değişimi ondalık aritmetikle yeniden hesaplandı ve `summary.json` ile eşleşti.

## Yerel Genel Bakış kartı

Backend başlatılmadan önce `PRELIMINARY_BASKET_PATH` değerini `comparison-demo` klasörüne ayarlayın. Ayar ayrıca tek bir özet dosyasını veya her karşılaştırma için ayrı bir alt dizinde `summary.json` bulunan bir sonuç klasörünü kabul eder. `GET /api/v1/inflation/preliminary?start=2026-10&end=2026-11` sonuçları seçili dönem aralığı için tam hesaplama hassasiyetiyle döndürür. Ekim ve Kasım’ın ikisi de aralıkta olduğunda Kasım karşılaştırması görünür. Kapsam için ayın tüm günleri kontrol edilir, erken biten kaynakların sayısı ve eksik ağırlıklar da yanıtta yer alır. Sonuçsuz aylarda değişim `null` döner.

Genel Bakış’ın mevcut aylık kartı, önce seçili ayın tam kapsamlı değişimini kullanır. Yerel demo için sonuç dizini yapılandırılmışsa ve tam kapsamlı aylık değer yoksa, geçerli ortak sepet sonucu aynı kartta gösterilir. Ay seçicisi genel tarih filtresindeki aylarla sınırlıdır. Yuvarlama arayüzde yapılır. Kısmi veri penceresi olan dönemlerde kart açıklamalı boş durum gösterir. Endeks ve yıllık değişim kendi seri koşullarına bağlıdır. Seçili dönem kartı genel tarih aralığının başlangıç ve bitiş ayları arasındaki kesintisiz endeks serisini kullanır.

`tracked_product_series`, gözlem eşiğini geçen ve uç değer filtresinden sonra ortak maddelerin Kasım bağlantılarına giren benzersiz motor anahtarlarının sayısıdır. `common_items`, aynı bağlantılardaki yedi haneli COICOP kalem sayısıdır. Kasım’da **524.320 ürün serisi** ve **369 COICOP kalemi** doğrulandı. Kalem başına kullanılan seri satırlarının sayısı motorun `n_matched` alanıyla eşleşti.

## Öncü değişime katkılar

Katkılar `100 × ağırlık × (fiyat oranı − 1) / ortak sepet ağırlığı` ile hesaplandı. Tablodaki kapsam, grubun kendi TÜİK ağırlığının ortak sepete giren yüzdesidir. Yuvarlama öncesi 13 grup katkısının toplamı **+0,0313320757 yüzde puan**. Kalem ve grup düzeyindeki hesaplar `items.csv` ve `groups.csv` dosyalarına yazılır.

| COICOP | Grup içi kapsam (%) | Öncü aylık değişim (%) | Genel katkı (yüzde puan) |
| --- | ---: | ---: | ---: |
| 01 | 100,00 | +1,1583 | +0,366149 |
| 02 | 100,00 | +0,1028 | +0,003661 |
| 03 | 96,62 | −3,0678 | −0,302969 |
| 04 | 93,23 | +0,0657 | +0,009035 |
| 05 | 100,00 | −0,9960 | −0,102013 |
| 06 | 100,00 | +0,1316 | +0,004753 |
| 07 | 66,53 | +0,6273 | +0,089687 |
| 08 | 100,00 | −0,7881 | −0,031631 |
| 09 | 43,37 | +0,4519 | +0,010997 |
| 10 | 61,03 | 0,0000 | 0,000000 |
| 11 | 0,97 | −0,0604 | −0,000084 |
| 12 | 0,00 | — | 0,000000 |
| 13 | 83,87 | −0,3335 | −0,016252 |

En büyük pozitif kalem katkıları LPG (+0,07623), salatalık (+0,05029), kabak (+0,03365), patlıcan (+0,02902) ve bisküvi (+0,02069). En büyük negatif katkılar fiilî kira (−0,03356), çarliston biber (−0,02920), cep telefonu (−0,02808), altın mücevher (−0,02714) ve erkek kabanı (−0,02563). Birim yüzde puandır. Ağırlığı en yüksek eksik kalemler otel (%2,5896), motorin (%1,3919), benzin (%1,2364) ve şehirlerarası otobüs bileti (%1,2178).

Motorun normalleştirilmiş ürün anahtarları kaynak, ürün metni ve fiyat birimine bağlıdır. Paket miktarı birim fiyata çevrilir ve eşzamanlı boyut varyantları ayrılır. Bu çalıştırmada standart aylık gözlem eşiği beş gün, sınıflandırılmış aylık kaynaklarınki bir gün, eşleşme eşiği iki aydaki geçerli seri sayılarının büyüğünün %30’u ve uç oran bandı 1,8 kattır. Bağımsız kira kontrolü aynı anahtar ve bandı yeniden uyguladı. Kalemlere ait hazır motor çıktıları kullanıldı.

TÜİK Kasım 2026 aylık TÜFE artışını **%1,11** açıkladı. Proje öncü hesabı bundan **1,07867 yüzde puan** düşük. Resmî gıda değişimi **+%2,24**, proje gıda değişimi **+%1,1583**. Gıda grubunda ağırlık kapsamı %100 olduğu için bu grup farkı yalnızca eksik kalem ağırlığıyla açıklanamaz. Giyim ve ev eşyası düşüşleri proje sonucunu aşağı çekti. Eksik kalemlerin resmî fark içindeki payı, kurumun ayrıntılı fiyat örneklemiyle eşlenmiş bir karşılaştırma olmadan ayrıştırılamıyor. [TÜİK haber bültenleri](https://www.tuik.gov.tr/Home/HaberBultenleriPartial) · [Strateji ve Bütçe Başkanlığı değerlendirmesi](https://www.sbb.gov.tr/2026-yili-kasim-ayi-tuketici-ve-uretici-fiyat-gelismeleri-aciklandi/)

## Kategori Analizi API’si ve Linux kurulumu

- `GET /api/v1/inflation/categories?start=2026-09&end=2026-12&month=2026-11` tüm 13 grup, seçili ayın ölçümleri ve tarih serisi için tek istektir. `month` belirtilmezse, seçili aralıktaki tam takvim penceresi taranmış en yeni hesap tercih edilir. Eksik aylar takvimde `null` olarak döner.
- `GET /api/v1/inflation/categories/01` aynı dönem parametreleriyle alt grup ve kalem dökümünü, hariç bırakma nedenlerini ve varsa gözlem tarihlerini ekler. Geçersiz grup `404`, geçersiz dönem `422`, okunamayan çıktı `503` döner. Yıllık ve birikimli değişimler ile kategori endeksi kesintisiz Şubat 2026 baz bağlantısına bağlıdır.
- `monthly_inflation`, `annual_inflation`, `cumulative_inflation` ve kapsamlar yüzde cinsindendir. `contribution_pp`, Genel Bakış’taki öncü hesabın **yüzde puan** katkısıdır ve varsa `contribution_method` ile etiketlenir. `price_index` bir endeks seviyesidir. `excluded_weight` kategori ağırlığının dışında kalan yüzdesidir. Kalem ve alt grup ağırlıkları tüm TÜİK sepetindeki paylarıdır.
- Kategori oranı, ürün motorunun uygun aylık oranlarını kalem içinde Jevons yöntemiyle birleştirir ve geçerli kalem ağırlıklarıyla kategori içi ortalama alır. Kategori endeksi, taranmış Şubat 2026 döneminde uygun gözlemler varsa 100’den başlar. Sonraki seviyeler yalnızca tamamlanan aylardaki kesintisiz ortak kategori bağlantılarıyla oluşur. Ürün gözlem sayısı fiyat satırı adedi yerine farklı seri anahtarlarını sayar. Eksik pencere öncü olarak işaretlenir. Kayıtlı gözlem başlangıcı olmayan eski çıkarmalarda başlangıç `null` kalır.

Linux’ta proje kökünden Python ortamı ve mevcut salt okunur PostgreSQL bağlantısıyla önce `backend.app.services.postgres_index` çalıştırılır. Çıktı dizini boş olmalıdır. Ardışık aylık karşılaştırma için her iki ay aynı motor çalıştırmasında yer almalıdır. Gerekirse ayrı çalıştırmalar kronolojik sırayla malzeme komutuna eklenir:

```sh
python -m backend.app.engine.category_index \
  --engine /srv/inflation-data/earlier-engine \
  --engine /srv/inflation-data/latest-engine \
  --out /srv/inflation-data/category-inflation.json
```

Genel Bakış katkılarını eklemek için `--aggregate` ile ilgili doğrulanmış `summary.json` ve `groups.csv` dizini, kaynak tarih denetimi için `--coverage` ile ilgili `sources.csv` ve `queries.json` dizini verilebilir. API sürecinin ortamına `CATEGORY_INDEX_PATH=/srv/inflation-data/category-inflation.json`, frontend ortamına `VITE_USE_MOCK_DATA=false` ve mevcut `VITE_API_BASE_URL` ayarlanır. API çıktı dosyasını değişiklik zamanına göre önbelleğe alır. Sonuç dosyası atomik olarak güncellenir. API istekleri sırasında ham fiyat taraması veya FDW sorgusu yapılmaz.

### Doğrulanan dönemler

Ocak–7 Ekim ve Kasım–4 Aralık pencereleri salt okunur PostgreSQL sorgularıyla yeniden çıkarıldı. Eylül–Kasım motor çıktısı ve günlük Kasım kapsam denetimi de kullanıldı. Şubat–Kasım arasında sırasıyla **1, 6, 10, 8, 7, 8, 5, 11, 8 ve 12** grup için aylık oran oluştu. Şubat baz bağlantısı dokuz grupta, bazdan sonraki en az bir ay için endeks seviyesi altı grupta üretildi. Konut endeksi Ekim’de **113,6898768797**. Yıllık değer için gereken 12 geçerli bağlantı henüz oluşmadı.

Aralık kesiminde bütün gruplarda gözlem vardı. 1–4 Aralık arasındaki fiyatlar hiçbir grupta geçerli aylık bağlantı oluşturmadı. Aralık’ta aylık oran `null`, hesap durumu `insufficient_data` olarak döner. Kasım’da sigorta ve finansal hizmetlerde altı kalemin en az bir ayda gözlemi yoktu, bir kalem gözlem eşiğini karşılamadı. 12 grubun Kasım oranı, önceki Jevons kalem çıktılarından 369 kalemle bağımsız olarak yeniden üretildi. Genel sonuca katkıların toplamı **+0,5705450383 yüzde puan** ve Genel Bakış’taki kareli ortalama sonucuyla eşleşti.
