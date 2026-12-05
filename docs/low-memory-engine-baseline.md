# Düşük bellekli endeks motoru başlangıç denetimi

Dal `feature/low-memory-incremental-engine`, taban commit `eae36a2`. Çalışma ağacı denetim öncesinde temizdi. Sunucu sınırları ve Eğitim/İletişim ölçümleri görev ekinden alınmıştır. Yerel profil sentetik veri kullanır ve veritabanına bağlanmaz.

## Mevcut veri akışı

1. `postgres_index` salt okunur PostgreSQL oturumu açar. Yerel şemadan fiyat ve ürün bilgilerini ay bazında birleştirip bir Pandas çerçevesine alır. FDW şemalarını yedi günlük dilimlerle okur. `pd.read_sql_query` burada parçalı okuma veya akış modu kullanmaz. Yerel bir dilim ayın, FDW dilimi haftanın tüm sonuçlarını belleğe alabilir.
2. FDW yolu benzersiz ürün kimlikleri için 5.000 kimliklik sorgular yapar. `product_cache`, bulunamayan kimlikler dahil tüm kaynak penceresi boyunca büyür. Fiyat çerçevesi, Python kimlik koleksiyonları, ürün çerçevesi ve birleşik çerçeve bir süre aynı belleği paylaşır. Ek sütunlar, sınıflama filtresi ve gün bazında Parquet yazımı da bellek ayırır.
3. Çıkarım önce kaynak ve kanonik COICOP grubu bazında günlük Parquet üretir. Motor öncesinde aynı güne ait dosyalar Pandas ile okunur, birleştirilir ve ikinci bir disk kopyasına yazılır. Bir kaynağın dosyaları farklı COICOP gruplarına düşebilir. Bölüm 08 tek başına işlendiğinde bile bu yönlendirme korunmalıdır.
4. `read_days` günlük dosyaları birer birer okur, fakat her günün sayısal dizilerini dönem sonuna kadar saklar. Sonra dizileri birleştirerek tek çerçeve oluşturur. `build` bu çerçeve yaşarken bölüm kopyası, ürün anahtarları, günlük seri ve aylık özetler oluşturur. Gözlem sayısı arttıkça günlük seri, benzersiz seri sayısı arttıkça anahtarlar ve bağlantılar büyür. Gözlem günleri ve ürün kimliği çakışmaları bu yolu küçük tarih dilimlerine bölüp sonuçları doğrudan ortalamaya elverişli kılmaz.
5. Tam sepet ve ortak sepet hesapları mevcut aylık motor çıktılarını okur. Ortak sepet iki ayı filtreler ama bunların ürün verisini birlikte yükler. Kategori çıktısı ürün Parquet dosyalarını bölüm bazında işler. API, hazır Parquet ve JSON sonuçlarını okur. Kaynak çıkarımı, ürün indeksi ve API’de yayımlanacak çıktıların üretimi ayrı aşamalardır.

## Sentetik bellek profili

`python -m scripts.profile_index_baseline --rows 300000 --products 40000 --chunks 3`

`python -m scripts.profile_index_baseline --rows 900000 --products 120000 --chunks 3`

Her parçada yeni sentetik ürün kimlikleri kullanıldı. Ölçüm, aşama tamamlandığında süreçte o ana kadar ulaşılan en yüksek yerleşik bellek değeridir. Windows’ta PeakWorkingSetSize, Linux’ta ru_maxrss kullanılır. Yerel Python 3.13 ortamında Pandas 3.1.1, NumPy 2.5.1, PyArrow 26.0.1, SQLAlchemy 2.1.9 ve psycopg 3.3.9 yüklüydü.

| Parça başına gözlem | İlk fiyat çerçevesi | İlk ürün bilgisi | İlk birleştirme | İlk Parquet | Koşu tepesi |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 300.000 | 135,91 MiB | 144,94 MiB | 166,54 MiB | 184,44 MiB | 229,32 MiB |
| 900.000 | 163,39 MiB | 188,13 MiB | 250,91 MiB | 276,16 MiB | 376,02 MiB |

900.000 satırlık ikinci parçada önbellek 240.000 girdiye ulaştı. Ürün bilgisi çerçevesiyle 313,10 MiB, birleştirmeyle 345,31 MiB tepe ölçüldü. Büyük profilde toplam örnek Parquet boyutu yaklaşık 19,9 MiB. Bu deney sorgu ağ trafiğini, psycopg tamponlamasını, günlük sınıflandırma kopyalarını veya Linux cgroup belleğini ölçmez. Üretimdeki 08 OOM’unu tek başına belirli bir ayırmaya indirmek için yeterli değildir. Görevdeki 08 üretim benchmark’ı, çıkarım aşaması tamamlanmadan sonlandığını doğrular.

## Doğruluk başlangıcı

Tam backend testi **59 geçti, 15 atlandı**. Mevcut iki ürünlü Jevons fixture’ı ayrıca çalıştırıldı. Şubat endeksi 100, Mart endeksi 115,368973298716654, aylık değişim %15,368973298716648, eşleşme sayısı 2, uç değer sayısı 0 ve aylık ürün satırı sayısı 4. Karşılaştırmalarda ayrıca geçerli sıfır, eksik bağlantı, birim normalleştirme, köprüleme, ortak sepet ve kategori ağırlık testleri korunmalıdır.

## Uygulama sırası

1. Önce her şema için sunucu tarafı akış ve satır sayısı sınırlı parçalar deneyin. Ürün bilgisi sorgusu ve önbelleği sınırlandırın. Art arda gelen parçaların aynı güne yazdığı durumda dosyaları üzerine yazmadan biriktirin. Ürün eşleştirme, pozitif fiyat filtresi, tarih sınırları ve kaynaklar arası COICOP yönlendirmesini fixture ile eşitlik testine bağlayın.
2. Parquet okuma ve yazmayı satır gruplarıyla yaparak gün başına tam Pandas birleştirmesini kaldırın. Geçici dosyaları hesap çıktılarına karıştırmayın. Başarısız kaynaklar için kalan geçici alanı ve tekrar çalıştırma davranışını ölçün.
3. Ürün hesaplamasında tam dönem belleğini sınırlandırmadan önce kalıcı ürün kimliği, aynı gün ve aynı ürün tekilleştirmesi, paket birimi, aylık kaynak sıklığı ve önceki aya bağlı bağlantılar için bir eşdeğerlik testi kurun. Tarih dilimlerinden üretilen aylık ortalamaları doğrudan birleştirmeyin. Önce yeniden kullanılabilir günlük veya aylık ara çıktıları doğrulayın.
4. Aynı Eğitim ve İletişim pencerelerini Linux’ta 300 MiB, sıfır swap, %50 CPU ve 600 saniye sınırlarıyla karşılaştırın. Çıkarım, motor ve yayın adımlarını ayrı ölçün. Zirve RAM yanında disk tepesi, işlem süresi ve sonuç farkını kaydedin. Doğrulanmış çıktı üretiminden sonra tekil çalışma kilidi ve atomik geçişle API’ye giden yolu otomatikleştirin.
5. Dağıtım ortamını ölçümden önce eşleştirin. Mevcut Dockerfile Python 3.12 kullanıyor, görevdeki sunucu 3.13.3. Kilitli `pyarrow==15.0.2` için PyPI dosya listesinde CPython 3.13 wheel bulunmuyor. Mevcut runbook, günlük systemd timer’ı gelecekte kurulacak adım olarak tanımlıyor. [PyArrow 15.0.2 yayın dosyaları](https://pypi.org/project/pyarrow/15.0.2/#files)

