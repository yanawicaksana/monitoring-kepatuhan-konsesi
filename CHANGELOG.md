# CHANGELOG

## 2.0.0 — Day 2: Validation, Documentation & Reusability

### Ditambahkan
- `validasi.py`: kontrak data sebagai dict (`KONTRAK`, 23 aturan untuk `blok`, `lindung`, `sungai`) dengan level
  ERROR/WARNING beserta alasannya; `gerbang_input()` yang menyebut layer + id aturan saat menolak.
- Aturan kontrak baru: tipe geometri per layer, koordinat wajar (deteksi x/y tertukar), jarak dari pusat site,
  luas minimum (sliver), seluruh kontrak layer `sungai`.
- Invariant output baru untuk langkah sempadan sungai: `sempadan_ha ≤ luas_ha`, konsistensi rumus `sempadan_pct`,
  NaN hanya bila sungai tidak ada, status wajib TIDAK PATUH bila sempadan lewat ambang, `luas_ha > 0`.
- `luas_irisan_per_blok()` sebagai function umum; `overlay_luas` dan `analisis_sempadan_sungai` memakainya.
- Pembanding baseline (`docs/baseline_rekap.csv`, `logs/banding_baseline_*.csv`).
- Dokumentasi otomatis: `docs/kamus_data.md/.csv` dan `docs/manifest_*.json` di setiap run.
- Karantina baris tanpa geometri (`output/karantina/`).
- CLI `run_pipeline.py` (`--site`, `--buat-data-demo`, `--perbarui-baseline`, exit code 0/1/2).
- `config.json` (sebelumnya dict di notebook), path relatif terhadap folder config.
- 41 test pytest, `bukti.ipynb`, README.
- Siap GitHub: `.gitignore`, `.gitattributes`, CI GitHub Actions (Python 3.10 & 3.12, hasil run sebagai artifact),
  `siapkan_github.sh`; manifest mencatat `git_commit` dan `git_kode_bersih`.

### Diubah
- Semua logika dipindah dari notebook ke `workflow.py`/`validasi.py`; notebook hanya memanggil.
- `quality_gate_input` (D1, if-else di kode) diganti gerbang berbasis kontrak; `quality_gate_output` → `validasi.validasi_output`.
- Log dipindah ke `logs/`; nama log memakai `run_id` (tanggal + jam) sehingga run di hari yang sama tidak saling menimpa.
- Tidak ada lagi variabel global `TANGGAL`; tanggal dihitung per run dan diteruskan lewat argumen.
- Hanya kolom yang ada di kamus data yang diekspor.

### Tidak berubah
- Angka hasil: rekap tiga site identik dengan Day 1 (sawit 5/0/4, nikel 3/1/5, lahendong 4/1/4) dan diuji di
  `tests/test_pipeline.py`.

## 1.0.0 — Day 1
- Pipeline notebook: 3 site (termasuk `wkp_lahendong` baru), langkah sempadan sungai, `tentukan_status()` dua kriteria.
