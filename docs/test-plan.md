# Test Planı v1 — Enflasyon Araştırma ve Hesaplama Platformu (MVP)

**Sorumlu:** Serkan Çün (QA & DevOps)  
**Hedef Sürüm:** v1.0 MVP (20 Aralık 2026)  
**Kapsam:** 195 PostgreSQL (FDW) → Python Enflasyon Motoru → FastAPI Backend → React/Vite Frontend → Uygulama Sunucusu (Nginx / systemd)

## 1. Amaç ve Kabul Kriterleri
Bu belge, platformun uçtan uca doğrulanması için gereken 11 test kategorisini (toplam 48 test senaryosu) tanımlar.

- **Kural:** Test edilmemiş hiçbir görev `Completed` olarak işaretlenmez.
- **Code Freeze (18 Aralık) Kriteri:** Açık `Critical` hata sayısı = **0**.
- **Mevcut Durum (4 Aralık):** Yerel ortamda 49 backend testi ve 22 hedefli motor testi geçmiş, frontend production build alınmıştır.

## 2. Test Ortamları
1. **Lokal Geliştirme / Staging Provası (OPS-07):** Docker/WSL2 üzerinde Nginx + FastAPI + statik React build (gerçek 195 veya Parquet/CSV fixture ile).
2. **Production (Uygulama Sunucusu):** Ubuntu Linux, systemd (FastAPI + motor timer), Nginx reverse proxy + HTTPS, 195 PostgreSQL'e salt okunur (`inflation_app_ro`, `sslmode=require`) bağlantı.

## 3. Test Kategorileri ve Sorumluluklar (48 Test)

| # | Kategori | Test Adedi | Test ID Aralığı | Ana Sorumlu | Odak Noktası |
| :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | Database Connectivity | 5 | `T-DB-01` – `T-DB-05` | Egemen / Serkan / Alperen | SSH ≠ PG ayrımı, app→195 SSL, read-only rol (`INSERT` reddi), pool recovery |
| 2 | FDW Tests | 4 | `T-FDW-01` – `T-FDW-04` | Egemen | 07/08 ve diğer kategorilerin FDW okuması, `EXPLAIN VERBOSE` pushdown kontrolü |
| 3 | Data Quality | 5 | `T-DQ-01` – `T-DQ-05` | Egemen / Neslihan | Null/0/negatif oranları, duplicate, tarih kapsamı, COICOP geçerliliği, 30 ürün spot-check |
| 4 | Engine Unit Tests | 6 | `T-ENG-01` – `T-ENG-06` | Neslihan | Fiyat oranı, geçersiz/eksik fiyat, duplicate, ağırlık toplamı, yetersiz geçmiş (`yearly=null`) |
| 5 | Mathematical Validation | 4 | `T-MATH-01` – `T-MATH-04` | Serkan / Neslihan | Set A/C el hesabı (fark < `1e-6`), çift ağırlık negatif testi, 1 gerçek kategori bağımsız hesap |
| 6 | API Integration | 6 | `T-API-01` – `T-API-06` | Alperen | `/health`, `/overview` şema, `/inflation` motor tutarlılığı, `/prices` sayfalama, 422/503 hataları |
| 7 | Frontend | 4 | `T-FE-01` – `T-FE-04` | Lucas | Temiz build, mock kalmaması (`VITE_USE_MOCK=false`), loading/error/empty state, tarayıcı uyumu |
| 8 | End-to-End (E2E) | 3 | `T-E2E-01` – `T-E2E-03` | Serkan | Dashboard değerleri = API, kategori detay akışı, dönem değiştirme |
| 9 | Deployment | 4 | `T-DEP-01` – `T-DEP-04` | Serkan | `systemd` restart, sunucu reboot testi, Nginx yönlendirme, prod smoke test |
| 10 | Performance | 3 | `T-PERF-01` – `T-PERF-03` | Alperen / Neslihan | `/overview` p95, `/prices` p95, motor tam koşum süre ve bellek ölçümü |
| 11 | Security | 4 | `T-SEC-01` – `T-SEC-04` | Serkan | Secret scan (repo'da şifre yok), port taraması (8000 dışarı kapalı), 195 port 5432 kısıtı, HTTPS |

## 4. Kritik Hata (Bug) Sınıflandırması
- **Critical (Bloker):** Yanlış enflasyon hesabı, 195 bağlantı kopması, secret sızıntısı, servis çökmesi.
- **High:** Sayfa/grafik açılmaması, API 500 hatası, eksik filtre/sayfalama.
- **Medium / Low:** Görsel hizalama, küçük UX iyileştirmeleri (Code Freeze sonrası ertelenebilir).

## 5. Raporlama
Tüm test sonuçları haftalık gate'lerde (6 Ara, 13 Ara) güncellenir ve final test raporu **18 Aralık** tarihinde `docs/test-report.md` (QA-07) olarak yayınlanır.

---

## Güncel Kapsam ve Yeni Test Senaryoları (v2 — Aralık 2026)

### Otomatik Test Durumu (Referans)
- **Backend:** 183 başarılı test (15 harici kaynak gerektiren test atlandı)
- **Frontend:** 12 başarılı test + production build doğrulandı

### Yeni Manuel / E2E Doğrulama Maddeleri
1. **Araştırma Endeksi (Baz Ekim 2026 = 100):**
   - Birincil yöntem (Jevons) ve alternatif tahmin (RMS) değerlerinin tutarlı gösterilmesi.
   - Kapanmış dönemler (düz çizgi) ile geçici dönemlerin (kesikli çizgi) grafikte ayrışması.
2. **Dönem ve Eksik Veri Kontrolleri:**
   - `3 Ay`, `6 Ay`, `1 Yıl`, `2 Yıl`, `3 Yıl` filtrelerinin hatasız çalışması.
   - Veri olmayan veya tamamlanmamış dönemlerin `0` yerine boş/uyarı (`—`) olarak gösterilmesi.
3. **Tarih Ayrımı:**
   - *Son veri alımı*, *Son başarılı hesaplama* ve *Veri kesimi* tarihlerinin ekranda ayrı ayrı ve doğru gösterilmesi.
4. **Günlük Otomasyon Sonrası Takip (Beklemede):**
   - `systemd` timer devreye alındığında *Son başarılı hesaplama* ve *Veri kesimi* tarihlerinin otomatik ilerlediğinin doğrulanması.