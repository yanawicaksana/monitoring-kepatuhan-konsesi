# Kamus data

Dibuat otomatis oleh `workflow.tulis_kamus_data()` · workflow v2.0.0.
Semua luas dalam **hektar (ha)**, dihitung di **CRS UTM site** (`epsg_utm` di config/manifest).
File output: `output/{site}_kepatuhan_{YYYYMMDD}.gpkg` (layer `kepatuhan_blok`) dan `.csv`.

## Layer `kepatuhan_blok`

| Kolom | Tipe | Satuan | Langkah | Deskripsi |
|---|---|---|---|---|
| `site` | teks | - | orkestrasi | Nama site sesuai kunci di config.json (sites). |
| `id_blok` | teks | - | input | Kode unik blok dari data vendor (kolom_id di config). Kunci penelusuran. |
| `luas_ha` | desimal | ha | 5 overlay_luas | Luas blok setelah make_valid, dihitung di CRS UTM site (m² / 10.000). |
| `overlap_ha` | desimal | ha | 5 overlay_luas | Luas bagian blok yang masuk zona penyangga kawasan lindung (buffer parameter.buffer_lindung_m meter, sudah di-union). |
| `overlap_pct` | desimal | % (0–100) | 5 overlay_luas | 100 × overlap_ha / luas_ha. |
| `sempadan_ha` | desimal | ha | 6 analisis_sempadan_sungai | Luas bagian blok di sempadan sungai (buffer parameter.sempadan_sungai_m meter tiap sisi garis sungai). NaN bila layer sungai tidak tersedia. |
| `sempadan_pct` | desimal | % (0–100) | 6 analisis_sempadan_sungai | 100 × sempadan_ha / luas_ha. NaN bila layer sungai tidak tersedia. |
| `status` | kategori | - | 7 tentukan_status | TIDAK PATUH bila overlap_pct > ambang_overlap_pct atau sempadan_pct > ambang_sempadan_pct; PERLU REVIEW bila ada irisan di bawah ambang atau sempadan NaN; PATUH bila tanpa irisan. |
| `alasan` | teks | - | 7 alasan_status | Penjelasan singkat angka yang menentukan status; '-' bila PATUH. |
| `geometry` | MultiPolygon/Polygon | meter (CRS UTM site) | 3 reproyeksi | Geometri blok dalam EPSG UTM site (lihat epsg_utm di manifest). |

## Layer `ringkasan (CSV)`

| Kolom | Tipe | Satuan | Langkah | Deskripsi |
|---|---|---|---|---|
| `site` | teks | - | 10 | Nama site. |
| `PATUH` | bilangan bulat | blok | 10 | Jumlah blok PATUH. |
| `PERLU REVIEW` | bilangan bulat | blok | 10 | Jumlah blok PERLU REVIEW. |
| `TIDAK PATUH` | bilangan bulat | blok | 10 | Jumlah blok TIDAK PATUH. |
| `total_overlap_ha` | desimal | ha | 10 | Jumlah overlap_ha semua blok di site. |
| `total_sempadan_ha` | desimal | ha | 10 | Jumlah sempadan_ha semua blok di site (NaN diabaikan). |
| `GAGAL` | teks | - | 10 | Alasan site gagal (kosong bila berhasil). |
