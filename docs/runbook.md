# Deployment Runbook (Taslak v1 — OPS-07)

**Sorumlu:** Serkan Çün (DevOps & QA)  
**Mimari:** Nginx (Reverse Proxy + Statik Frontend) → FastAPI (Uvicorn, `127.0.0.1:8000`) → 195 PostgreSQL (Read-Only, SSL)

## 1. Lokal Staging Provası (Docker)
Uygulamayı lokalde Nginx + FastAPI + statik React build olarak aynı origin üzerinden test etmek için:

~~~bash
docker compose -f deploy/docker-compose.staging.yml up --build
~~~

- **Frontend:** `[http://127.0.0.1:8080](http://127.0.0.1:8080)`
- **Health Check:** `[http://127.0.0.1:8080/health](http://127.0.0.1:8080/health)`
- **Durdurma:** `docker compose -f deploy/docker-compose.staging.yml down`

## 2. Production Kurulum Özeti (Sunucu: `87.248.157.119`)
*(Sunucu SSH erişimi alındığında kesinleştirilecektir — OPS-02..OPS-14)*

1. **Ortam Hazırlığı:** Ubuntu güncelleme, Python 3.12 (`venv`), Node.js 20, Nginx, `systemd` servisleri.
2. **Backend:** `backend/requirements.txt` kurulumu, `.env` (195 `inflation_app_ro` + `sslmode=require`), `uvicorn app.main:app --host 127.0.0.1 --port 8000` (`systemd` servisi).
3. **Frontend:** `npm ci && npm run build` çıktısının `/var/www/inflation` dizinine kopyalanması.
4. **Nginx:** `deploy/nginx.conf` dosyasının `/etc/nginx/sites-available/` altına kopyalanması, `nginx -t` ve `systemctl reload nginx`.
5. **Zamanlanmış Motor (Batch):** Günlük endeks üretimi için `systemd` timer kurulumu (`OPS-12`).

## 3. Doğrulama (Smoke Test)
- `curl -f http://localhost/health` → `200 OK`
- `systemctl status inflation-backend nginx` → `active (running)`

---

## Güncel Production Mimarisi ve İzleme Notları (Aralık 2026)

### 1. Mevcut Çalışma Yapısı
- **Canlı Adres:** `[http://87.248.157.119:8080](http://87.248.157.119:8080)`
- **Hesaplama Mimarisi:** Düşük RAM/disk kısıtları nedeniyle kategori bazlı, incremental veri çekme, Parquet sıkıştırma ve SQLite kalıcı gözlem arşivi kullanılmaktadır.
- **Yayınlama Koruması:** Hatalı veya eksik hesaplama sonuçlarının mevcut canlı sonuçların üzerine yazılması doğrulama katmanı ile engellenir; son başarılı yayın korunur.
- **Kesinti Kurtarma:** Hesaplama yarıda kesildiğinde checkpoint mekanizması ile tamamlanan aşamalardan devam edilir.

### 2. Disk ve Kaynak Kontrolü (Kritik — ~1 GB Boş Alan)
Sunucuda yaklaşık **1 GB** boş disk alanı kaldığı için günlük otomasyon sonrası kaynak kullanımı düzenli kontrol edilmelidir:

~~~bash
# Disk doluluk kontrolü
df -h

# Proje klasörü ve gözlem arşivi boyutu
du -sh /opt/normal-inflation-project/*

# Bellek (RAM) kullanımı
free -h

# Backend ve hesaplama servis durumları
systemctl status inflation-backend.service
systemctl status inflation-engine.timer

# Son çalışma logları
journalctl -u inflation-engine.service -n 100 --no-pager
~~~