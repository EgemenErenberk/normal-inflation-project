# Canlı Dashboard QA ve UX Doğrulama Raporu (v2)

- **Tarih:** 17 Aralık 2026
- **Ortam:** Production (`http://87.248.157.119:8080`)
- **Test Eden:** Serkan Çün
- **Kapsam:** Yeni araştırma endeksi grafiği, dönem filtreleri, tarih ayrımı, API/Network performansı ve genel kullanıcı deneyimi (UX) kontrolü

---

## 1. Veri Tutarlılığı ve Metrik Kontrolleri

| Kontrol Kalemi | Gözlemlenen Değer | Durum |
| :--- | :--- | :--- |
| Son veri alımı | 17 Ara 2026 09:32 | Geçti |
| Son başarılı hesaplama | 13 Ara 2026 05:53 | Geçti |
| Veri kesimi (Aralık 2026) | 11 Ara 2026 | Geçti |
| Öncü aylık değişim (Jevons · birincil) | +%0,61 (Aralık 2026, geçici) | Geçti |
| Alternatif tahmin (RMS) | +%1,08 (Aralık 2026, deneysel) | Geçti |
| Önceki aylık değişim (Jevons) | +%0,04 (Kasım 2026) | Geçti |
| Araştırma endeksi (Jevons, Baz Ekim 2026 = 100) | 100,66 (geçici seviye) | Geçti |
| Ortak TÜİK ağırlık kapsamı | %92,58 | Geçti |
| Takip edilen ürün serisi | 569.246 | Geçti |
| Sepete giren / dışarıda kalan kalem | 411 / 17 | Geçti |

> **Not:** *Son veri alımı* (17 Ara 2026) ile *Son başarılı hesaplama* (13 Ara 2026) ve *Veri kesimi* (11 Ara 2026) tarihlerinin ayrıştırıldığı doğrulandı. Günlük otomatik hesaplama pipeline'ı henüz etkinleştirilmediği için bu fark beklenen durumdur.

---

## 2. Yeni Endeks Grafiği ve UX Kontrolleri

- **Kapanış / Geçici Ayrımı:** Kapanmış dönemler (düz çizgi) ile geçici Aralık 2026 seviyesi (kesikli mavi çizgi) grafikte görsel olarak ayrışıyor.
- **Eksik Dönem Gösterimi:** *3 aylık birikimli değişim* kartı `0` basmak yerine `—` ve açıklayıcı uyarı metni gösteriyor.
- **Tarih Filtreleri ve Yöntem Seçimi:** `3 Ay`, `6 Ay`, `1 Yıl`, `2 Yıl`, `3 Yıl` filtreleri ve `Endeks yöntemi` seçici hatasız çalışıyor.
- **Alt Sayfalar:** Sol menüdeki *Kategori Analizi*, *Fiyat Analizi* ve *Veri Kaynakları* ekranları boş ekran veya tasarım bozukluğu olmadan yükleniyor.

---

## 3. Performans, Network ve Console

- **Toplam İstek:** 15 / 15 istek `200 OK` döndü (4xx/5xx hatası yok).
- **Sayfa Yüklenme Süresi:** `258 ms` (DOMContentLoaded: `95 ms`).
- **API Yanıt Süreleri:** `meta`, `comparisons`, `categories`, `period`, `research-series` endpoint'lerinin tamamı `23–59 ms` aralığında yanıt verdi.
- **Tarayıcı Konsolu (Console):** Kırmızı JS hatası veya runtime uyarısı gözlemlenmedi.

---

## 4. Sonuç

Canlı dashboard ve yeni araştırma endeksi grafiği tarayıcı, API ve kullanıcı deneyimi açısından **yayına uygun** durumdadır. Günlük `systemd` otomasyonu devreye alındığında veri kesim tarihinin güncellenmesi için kısa bir takip kontrolü (v3) yapılacaktır.