# TÜİK Ağırlık ve COICOP Referans Verileri (`DB-17` & `DB-18`)

## Kaynak ve Sürüm Bilgileri

- **Ağırlık yılı:** `2026`
- **Baz yılı:** `2025 = 100`
- **Sınıflama standardı:** `COICOP 2018` (`01`–`13` arası 13 ana harcama grubu; `08 = Bilgi ve iletişim`, `12 = Sigorta ve finansal hizmetler`, `13 = Kişisel bakım, sosyal koruma ve çeşitli mal ve hizmetler`)
- **Birincil yerel kaynaklar (çapraz doğrulandı):**
  1. `InflationResearchStudy_database/tuik_2026_coicop.csv` (752 kod, `code`, `level`, `name_en`, `weight_pct`, `parent_code`)
  2. `InflationResearchStudy/Inflations/Codes/product-to-ctagory/tuik_cpi_categories_comma.csv` (752 kod, `code`, `turkish_name`, `english_name`, `weight`)
- **Çapraz kontrol sonucu:** İki kaynak arasında 752 kodun tamamında kod, İngilizce ad ve ağırlık değerleri birebir (`0.0` fark) eşleşmektedir.
- **Not (`tuik_config.py` farkı):** Araştırma reposundaki `Inflations/Codes/tuik_config.py` dosyası bazı 3 ve 4 haneli alt gruplarda `# approx` yaklaşık değerler içermektedir. Bu dizindeki `2026_weights.csv` dosyası ise doğrudan tam 4 ondalıklı TÜİK ağırlıklarını içerir.

## Dosyalar

1. **`data/weights/2026_weights.csv`** (`DB-17`)
   - Kolonlar: `code`, `level`, `name_tr`, `name_en`, `parent_code`, `year`, `weight_pct`, `source`
   - Kapsam: Ağırlığı tanımlı tüm seviyeler (`2`, `3`, `4`, `5`) — toplam **324** satır.
   - Seviye `7` (428 ürün kalemi) TÜİK tarafından ayrıca ağırlıklandırılmadığı için bu tabloda yer almaz; ağırlığını 5 haneli `parent_code` üzerinden alır.

2. **`data/coicop_hierarchy.csv`** (`DB-18`)
   - Kolonlar: `code`, `level`, `name_tr`, `name_en`, `parent_code`, `weight_code`, `coicop_version`
   - Kapsam: Tüm **752** COICOP 2018 kodu (`2`, `3`, `4`, `5`, `7` hane).
   - `weight_code`: Seviye `7` için 5 haneli `parent_code`, seviye `2–5` için kodun kendisidir (`schema.sql` içindeki `v_product_coicop` görünümü ile uyumludur).

## Seviye ve Toplam Doğrulaması

| Seviye | Hane | Adet | `weight_pct` Toplamı | Üst Seviye ile Maks. Fark |
|---|---:|---:|---:|---:|
| `2` | 2 hane (Ana grup) | 13 | `100.0000` | — |
| `3` | 3 hane (Grup) | 43 | `99.9998` | `0.0001` (4 ondalık yuvarlama) |
| `4` | 4 hane (Sınıf) | 94 | `99.9999` | `0.0001` (4 ondalık yuvarlama) |
| `5` | 5 hane (Alt sınıf) | 174 | `100.0002` | `0.0001` (4 ondalık yuvarlama) |
| `7` | 7 hane (Madde) | 428 | `—` (5 hane ağırlığını devralır) | — |

## Hiyerarşik Kullanım Kuralı (Çift Ağırlık Uyarısı)

- Her seviyedeki (`2`, `3`, `4`, `5`) ağırlıklar **toplam TÜFE sepeti (100.00)** içindeki paylardır.
- Üst seviye ve alt seviye ağırlıkları **asla aynı toplamda birlikte kullanılmaz** veya birbirleriyle çarpılmaz; aksi hâlde ağırlık iki kez uygulanmış olur (`ENG-13`).
- `185.254.28.195` canlı veritabanı erişimi açıldığında (`DB-05`, `DB-10`) veritabanındaki gerçek `coicop_code` değerlerinin tamamının `data/coicop_hierarchy.csv` içinde bulunduğu ayrıca doğrulanacaktır.
