# Monitoring Kepatuhan Konsesi

Pipeline yang menilai setiap **blok konsesi** terhadap dua aturan ruang:

1. **Zona penyangga kawasan lindung**: berapa persen luas blok yang masuk buffer kawasan lindung.
2. **Sempadan sungai**: berapa persen luas blok yang masuk jalur kiri-kanan sungai.

Hasilnya status per blok **PATUH / PERLU REVIEW / TIDAK PATUH** untuk semua site dalam satu perintah,
lengkap dengan laporan validasi, kamus data, dan manifest untuk audit.

> Proyek Mini Project Day 1–2, Modul 5 Spatial Workflow Engineering, MAPID Academy · Yana Wicaksana.
> **Data di `data/` sintetis (demo)**, bukan batas WKP/konsesi/kawasan hutan resmi.

---

## 1. Kebutuhan

* Python **3.10 atau lebih baru** (diuji di 3.13; Google Colab juga bisa).
* Library di `requirements.txt` (geopandas, shapely, pyproj, pandas, numpy, pyogrio, matplotlib, pytest).

## 2. Cara menjalankan

### Di komputer sendiri

```bash
cd monitoring_kepatuhan             # masuk ke folder project (folder yang berisi README ini)
python -m venv .venv                # opsional, tapi disarankan
source .venv/bin/activate           # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python -m pytest -q                 # 1) pastikan semua test lolos (41 test)
python run_pipeline.py              # 2) jalankan semua site
```

### Di Google Colab

```python
# upload zip project ke /content lalu:
!unzip -q monitoring_kepatuhan.zip -d /content
%cd /content/monitoring_kepatuhan
!pip install -q -r requirements.txt
!python -m pytest -q
!python run_pipeline.py
```

### Pilihan perintah

| Perintah | Fungsi |
|---|---|
| `python run_pipeline.py` | semua site di `config.json` |
| `python run_pipeline.py --site wkp_lahendong` | satu site (ulangi `--site` untuk beberapa) |
| `python run_pipeline.py --buat-data-demo` | buat ulang data demo di `data/` lalu jalankan |
| `python run_pipeline.py --perbarui-baseline` | jadikan hasil run ini baseline baru |
| `python run_pipeline.py --config lain.json` | pakai config lain |

`run_pipeline.py` boleh dipanggil dari folder mana pun: semua path di config dihitung dari folder tempat `config.json` berada.

**Exit code** (berguna untuk penjadwal/cron):

| Kode | Arti | Yang perlu dilakukan |
|---|---|---|
| `0` | semua site berhasil | — |
| `1` | minimal satu site gagal, atau ada kolom output tanpa kamus data | buka `output/ringkasan_*.csv` kolom `GAGAL`, lalu `logs/validasi_input_*.csv` |
| `2` | config tidak valid / nama site tidak dikenal | baca pesan `ERROR:` di layar |

Notebook `monitoring_kepatuhan.ipynb` menjalankan hal yang sama dari Jupyter/Colab (hanya memanggil modul).

## 3. Menambah site baru

1. Siapkan satu GeoPackage berisi layer `blok` (poligon, kolom `id_blok` unik), `kawasan_lindung` (poligon),
   dan opsional `sungai` (garis). CRS apa saja asalkan terdefinisi (umumnya EPSG:4326).
2. Tambahkan entri di `config.json` → `sites`:
   ```json
   "nama_site": {"sektor": "…", "epsg_utm": 32650, "pusat_lonlat": [lon, lat], "path": "data/nama_site.gpkg"}
   ```
   `epsg_utm` = zona UTM site (satuan meter; dipakai untuk semua hitungan luas/jarak).
   `pusat_lonlat` = titik tengah kira-kira; dipakai gerbang untuk menolak data salah lokasi.
3. Jalankan `python run_pipeline.py --site nama_site`.

## 4. Struktur folder

```
monitoring_kepatuhan/
├── README.md                  ← dokumen ini
├── CHANGELOG.md               ← perubahan Day 1 → Day 2
├── config.json                ← site, path, EPSG, parameter & ambang (satu-satunya tempat angka)
├── requirements.txt
├── workflow.py                ← logika pipeline (langkah 0–10), kamus data, manifest   [v2.0.0]
├── validasi.py                ← KONTRAK data, gerbang input, invariant output, banding baseline
├── run_pipeline.py            ← CLI
├── monitoring_kepatuhan.ipynb ← notebook utama (hanya memanggil modul)
├── bukti.ipynb                ← bukti 3 skenario (data rusak, kode salah, pertanyaan auditor)
├── data/                      ← input per site (*.gpkg, demo)
├── tests/                     ← unit & integration test (pytest) + hasil_pytest.txt
├── docs/
│   ├── kamus_data.md / .csv   ← arti setiap kolom output (dibuat otomatis)
│   ├── manifest_terakhir.json ← jejak run terakhir (dibuat otomatis); manifest_<run_id>.json per run
│   ├── baseline_rekap.csv     ← rekap acuan untuk dibandingkan tiap run
│   ├── diagram_alur.png
│   └── catatan_serah_terima.md
├── output/                    ← hasil per site + ringkasan
└── logs/                      ← log run, laporan validasi input, banding baseline
```

## 5. Arti output

| File | Isi |
|---|---|
| `output/{site}_kepatuhan_{YYYYMMDD}.gpkg` | layer `kepatuhan_blok`: geometri blok (CRS UTM site) + hasil per blok |
| `output/{site}_kepatuhan_{YYYYMMDD}.csv` | tabel yang sama tanpa geometri (dibulatkan 3 desimal) |
| `output/ringkasan_{YYYYMMDD}.csv` | jumlah blok per status dan total ha per site; kolom `GAGAL` berisi alasan site gagal |
| `output/karantina/` | baris input tanpa geometri (hanya muncul bila ada) |
| `logs/run_{run_id}.log` | log lengkap run |
| `logs/validasi_input_{run_id}.csv` | semua temuan gerbang input (ERROR dan WARNING) per site/layer/aturan |
| `logs/banding_baseline_{run_id}.csv` | selisih rekap terhadap `docs/baseline_rekap.csv` |
| `docs/manifest_terakhir.json` | waktu run, versi workflow, sidik jari (SHA-256) config, kode, setiap input dan output |
| `docs/kamus_data.md` | definisi, satuan, dan langkah asal setiap kolom |

Kolom utama (detail di `docs/kamus_data.md`): `luas_ha`, `overlap_ha`, `overlap_pct`, `sempadan_ha`,
`sempadan_pct` (luas dalam **hektar**, persen 0–100, dihitung di **CRS UTM site**), `status`, `alasan`.

**Aturan status** (ambang di `config.json`):

| Kondisi | Status |
|---|---|
| `overlap_pct` > `ambang_overlap_pct` (5 %) **atau** `sempadan_pct` > `ambang_sempadan_pct` (2 %) | TIDAK PATUH |
| ada irisan di bawah ambang, atau data sungai tidak ada | PERLU REVIEW |
| tidak ada irisan sama sekali | PATUH |

## 6. Kualitas data: kontrak, gerbang, dan validasi output

* **Kontrak** (`validasi.KONTRAK`) berisi 23 aturan untuk layer `blok`, `lindung`, dan `sungai`. Tiap aturan punya
  `level` dan `alasan`:
  * **ERROR** → site dihentikan sebelum dihitung, site lain tetap jalan. Contoh: kolom `id_blok` hilang, id duplikat,
    tipe geometri salah, koordinat x/y tertukar, data jauh dari pusat site.
  * **WARNING** → dicatat, data tetap diproses. Contoh: geometri invalid (diperbaiki `make_valid`), blok sliver,
    layer sungai tidak ada.
* **Validasi output** (`validasi.validasi_output`) memeriksa 9 invariant sebelum ekspor (persen 0–100, irisan ≤ luas
  blok, status konsisten dengan ambang, dll.). Bila gagal, hasil site **tidak diekspor**.
* **Baseline**: setiap run dibandingkan dengan `docs/baseline_rekap.csv`. Jumlah blok per status harus sama,
  total ha boleh beda maks `toleransi_baseline_pct` (1 %).
  **Tindak lanjut bila ada BERUBAH:** (1) cek `logs/validasi_input_*` dan sidik jari input di manifest: apakah data
  vendor berubah? (2) cek `config.sha256` dan `versi_workflow`: apakah parameter/kode berubah? (3) bila perubahan
  memang disengaja dan sudah diperiksa, jalankan `--perbarui-baseline`; bila tidak, perlakukan sebagai bug.

## 7. Menjawab pertanyaan auditor ("angka ini dari mana?")

Tanpa membuka kode analisis:

1. Cari baris angka di `output/{site}_kepatuhan_{tanggal}.csv`.
2. Buka `docs/manifest_terakhir.json` (atau `manifest_<run_id>.json` sesuai tanggal):
   `sites.{site}.input` (path + SHA-256 file input), `config.parameter`, `versi_workflow`,
   `sidik_jari_kode`, `lingkungan`, `waktu_mulai`.
3. Buka `docs/kamus_data.md` untuk rumus, satuan, dan langkah asal kolom tersebut.
4. Untuk membuktikan file belum berubah, bandingkan SHA-256 file sekarang dengan yang di manifest.

Contoh lengkapnya ada di `bukti.ipynb` skenario 3.

## 8. Test

```bash
python -m pytest -q
```

* `tests/test_workflow.py`: langkah analisis dengan jawaban yang bisa dihitung di kepala (100×100 m = 1 ha, sempadan
  20 m × 100 m = 0,2 ha, dua sungai bersilang tanpa hitung ganda, sliver, zona kosong), penolakan lebar ≤ 0, aturan status.
* `tests/test_validasi.py`: kontrak (kolom hilang, x/y tertukar, id duplikat, tipe geometri, lokasi salah),
  invariant output, baseline.
* `tests/test_pipeline.py`: CLI semua site/satu site/exit code, manifest lengkap, semua kolom terdokumentasi.

## 9. Masalah umum

| Gejala | Penyebab & solusi |
|---|---|
| `ModuleNotFoundError: geopandas` | jalankan `pip install -r requirements.txt` |
| Site gagal `BLK-04 kolom wajib hilang` | vendor mengganti nama kolom; ganti kembali ke `id_blok` atau ubah `kolom_id` di config |
| Site gagal `BLK-07/SNG-04 koordinat di luar rentang` | x dan y tertukar di file vendor; minta kirim ulang |
| Site gagal `BLK-08 … km dari pusat site` | file milik site lain atau `pusat_lonlat` di config salah |
| `file tidak ditemukan` | cek `path` site di config (relatif terhadap folder config) atau jalankan `--buat-data-demo` |
