# Canlı Dashboard QA Doğrulama Raporu (v1)

**Tarih:** 11.12.2026  
**Test Eden:** Serkan Çün (DevOps & QA)  
**Test Ortamı:** `http://87.248.157.119:8080`

## 1. Sağlık ve Altyapı Kontrolleri
- **`GET /health`:** `200 OK` — `{"status":"ok","message":"Enflasyon API çalışıyor"}` (PASS)
- **`HEAD /`:** `405 Method Not Allowed` (`allow: GET`), `server: uvicorn` yanıtı alındı. (Uygulama şu an önünde Nginx olmadan doğrudan Uvicorn üzerinden `8080` portunda yayın yapıyor.)
- **Tarayıcı Konsolu (F12):** Tüm sekmelerde `0` hata, kırık istek yok. (PASS)

## 2. Veri Tutarlılığı (Ekim–Kasım 2026)
| Gösterge | Raporlanan | Canlı Dashboard | Durum |
|---|---:|---:|---|
| Öncü aylık değişim | +%0,58 | +%0,58 | PASS |
| Ortak TÜİK kapsamı | %77,33 (369 kalem) | %77,33 (369 kalem) | PASS |
| Takip edilen ürün serisi | 510.678 | 510.678 | PASS |
| API / Veri durumu | Aktif | Veri erişilebilir (`11 Ara 2026 09:32`) | PASS |
