"""Validasi data untuk pipeline Monitoring Kepatuhan Konsesi.

Isi modul ini:

* ``KONTRAK``: aturan kualitas data input, ditulis sebagai dict (bukan if-else
  tersebar di kode). Setiap aturan punya ``level`` (ERROR atau WARNING) dan
  ``alasan`` kenapa level itu dipilih.
* ``gerbang_input()``: menjalankan kontrak untuk semua layer satu site,
  mengembalikan daftar temuan, dan melempar ``GagalSite`` bila ada ERROR.
* ``validasi_output()``: invariant yang wajib benar sebelum hasil diekspor.
* ``bandingkan_baseline()``: membandingkan rekap run ini dengan baseline.

Konvensi:
    ERROR   = data tidak bisa dipercaya; site dihentikan, site lain tetap jalan.
    WARNING = data masih bisa dipakai (diperbaiki otomatis atau hanya perlu
              diperhatikan); dicatat di laporan validasi input.
"""
from __future__ import annotations

import math
from typing import Callable

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer

ERROR = "ERROR"
WARNING = "WARNING"
TOLERANSI = 1e-6


class GagalSite(Exception):
    """Dilempar saat satu site harus berhenti. Batch tetap lanjut ke site berikutnya."""


# ---------------------------------------------------------------------------
# 1. KONTRAK DATA INPUT
# ---------------------------------------------------------------------------
# Kolom ``cek`` merujuk ke nama function di ``CEK`` (di bawah).
# Kolom ``argumen`` diteruskan ke function tersebut. Nilai berupa string yang
# diawali "parameter." diambil dari config (mis. "parameter.luas_blok_minimum_ha").
# Aturan bertanda (BARU D2) adalah tambahan Day 2.
KONTRAK: dict[str, list[dict]] = {
    "blok": [
        {"id": "BLK-01", "cek": "layer_ada", "level": ERROR,
         "alasan": "Tanpa layer blok tidak ada yang bisa dinilai."},
        {"id": "BLK-02", "cek": "ada_crs", "level": ERROR,
         "alasan": "Tanpa CRS, reproyeksi ke UTM dan hitungan luas (ha) tidak bisa dipercaya."},
        {"id": "BLK-03", "cek": "tidak_kosong", "level": ERROR,
         "alasan": "Layer kosong berarti kiriman vendor tidak lengkap."},
        {"id": "BLK-04", "cek": "kolom_wajib", "argumen": {"kolom": ["kolom_id"]}, "level": ERROR,
         "alasan": "id_blok adalah kunci laporan; tanpa itu hasil tidak bisa ditelusuri ke blok."},
        {"id": "BLK-05", "cek": "id_unik", "argumen": {"kolom": "kolom_id"}, "level": ERROR,
         "alasan": "id duplikat membuat rekap ganda dan status blok ambigu."},
        {"id": "BLK-06", "cek": "tipe_geometri", "argumen": {"tipe": ["Polygon", "MultiPolygon"]},
         "level": ERROR, "alasan": "(BARU D2) Luas hanya bermakna untuk poligon."},
        {"id": "BLK-07", "cek": "koordinat_wajar", "level": ERROR,
         "alasan": "(BARU D2) Lintang di luar ±90 / bujur di luar ±180 hampir pasti tanda x dan y tertukar."},
        {"id": "BLK-08", "cek": "dekat_pusat_site", "argumen": {"jarak_km": "parameter.jarak_maks_dari_pusat_km"},
         "level": ERROR, "alasan": "(BARU D2) Data yang jauh dari pusat site berarti salah file/salah site/koordinat tertukar."},
        {"id": "BLK-09", "cek": "geometri_tidak_kosong", "level": WARNING,
         "alasan": "Baris tanpa geometri dikarantina; baris lain masih sah."},
        {"id": "BLK-10", "cek": "geometri_valid", "level": WARNING,
         "alasan": "Geometri invalid bisa diperbaiki otomatis dengan make_valid; luas dicek ulang di validasi output."},
        {"id": "BLK-11", "cek": "luas_minimum", "argumen": {"min_ha": "parameter.luas_blok_minimum_ha"},
         "level": WARNING, "alasan": "(BARU D2) Blok sangat kecil (sliver) biasanya sisa digitasi; tetap dihitung tapi perlu dicek."},
    ],
    "lindung": [
        {"id": "LDG-01", "cek": "layer_ada", "level": ERROR,
         "alasan": "Tanpa kawasan lindung, status kepatuhan utama tidak bisa dihitung."},
        {"id": "LDG-02", "cek": "ada_crs", "level": ERROR, "alasan": "Sama seperti BLK-02."},
        {"id": "LDG-03", "cek": "tidak_kosong", "level": ERROR,
         "alasan": "Lindung kosong akan membuat semua blok tampak PATUH (hasil menyesatkan)."},
        {"id": "LDG-04", "cek": "tipe_geometri", "argumen": {"tipe": ["Polygon", "MultiPolygon"]},
         "level": ERROR, "alasan": "(BARU D2) Kawasan lindung harus berupa area."},
        {"id": "LDG-05", "cek": "koordinat_wajar", "level": ERROR, "alasan": "(BARU D2) Sama seperti BLK-07."},
        {"id": "LDG-06", "cek": "geometri_valid", "level": WARNING, "alasan": "Sama seperti BLK-10."},
    ],
    # Layer tambahan dari langkah analisis baru (sempadan sungai) -- seluruhnya BARU D2
    "sungai": [
        {"id": "SNG-01", "cek": "layer_ada", "level": WARNING,
         "alasan": "(BARU D2) Sungai opsional: tanpa layer ini sempadan diisi NaN dan blok jadi PERLU REVIEW, bukan berhenti."},
        {"id": "SNG-02", "cek": "ada_crs", "level": ERROR, "alasan": "(BARU D2) Lebar sempadan dalam meter butuh CRS yang jelas."},
        {"id": "SNG-03", "cek": "tipe_geometri", "argumen": {"tipe": ["LineString", "MultiLineString"]},
         "level": ERROR, "alasan": "(BARU D2) Sempadan dihitung dari garis tengah sungai; poligon/titik akan memberi lebar salah."},
        {"id": "SNG-04", "cek": "koordinat_wajar", "level": ERROR, "alasan": "(BARU D2) Sama seperti BLK-07."},
        {"id": "SNG-05", "cek": "dekat_pusat_site", "argumen": {"jarak_km": "parameter.jarak_maks_dari_pusat_km"},
         "level": ERROR, "alasan": "(BARU D2) Sungai dari site lain akan memberi sempadan nol yang menyesatkan."},
        {"id": "SNG-06", "cek": "kolom_wajib", "argumen": {"kolom": ["nama"]}, "level": WARNING,
         "alasan": "(BARU D2) Nama sungai hanya untuk pelaporan, tidak memengaruhi angka."},
    ],
}


# ---------------------------------------------------------------------------
# 2. FUNCTION CEK
# Setiap cek: (gdf, konteks, **argumen) -> (lolos: bool, pesan: str, n_baris: int)
# ---------------------------------------------------------------------------
def _cek_layer_ada(gdf, konteks):
    """Layer berhasil dibaca dari file."""
    return gdf is not None, "layer tidak ada / tidak terbaca", 0


def _cek_ada_crs(gdf, konteks):
    """Layer punya CRS."""
    return gdf.crs is not None, "CRS tidak ada", len(gdf)


def _cek_tidak_kosong(gdf, konteks):
    """Layer punya minimal satu baris."""
    return not gdf.empty, "layer kosong (0 baris)", 0


def _cek_kolom_wajib(gdf, konteks, kolom: list[str]):
    """Semua kolom wajib ada. Nama 'kolom_id' diganti nilai config['kolom_id']."""
    nama = [konteks["cfg"]["kolom_id"] if k == "kolom_id" else k for k in kolom]
    hilang = [k for k in nama if k not in gdf.columns]
    ada = ", ".join(c for c in gdf.columns if c != "geometry")
    return not hilang, f"kolom wajib hilang: {hilang} (kolom yang ada: {ada})", len(gdf) if hilang else 0


def _cek_id_unik(gdf, konteks, kolom: str):
    """Nilai kolom id tidak duplikat."""
    nama = konteks["cfg"]["kolom_id"] if kolom == "kolom_id" else kolom
    if nama not in gdf.columns:
        return True, "", 0  # sudah ditangkap oleh cek kolom_wajib
    dup = gdf[nama][gdf[nama].duplicated(keep=False)]
    return dup.empty, f"id duplikat: {sorted(dup.astype(str).unique().tolist())}", len(dup)


def _cek_tipe_geometri(gdf, konteks, tipe: list[str]):
    """Semua geometri (yang tidak kosong) bertipe sesuai daftar."""
    g = gdf.geometry[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    salah = g[~g.geom_type.isin(tipe)]
    return salah.empty, f"tipe geometri {sorted(salah.geom_type.unique())} tidak diizinkan (harus {tipe})", len(salah)


def _cek_koordinat_wajar(gdf, konteks):
    """Untuk CRS geografis: bujur di [-180, 180], lintang di [-90, 90]."""
    if gdf.crs is None or not gdf.crs.is_geographic or gdf.empty:
        return True, "", 0
    b = gdf.geometry.bounds
    salah = (b["minx"] < -180) | (b["maxx"] > 180) | (b["miny"] < -90) | (b["maxy"] > 90)
    return (not salah.any(),
            f"koordinat di luar rentang derajat (y maks {b['maxy'].max():.2f}); kemungkinan x dan y tertukar",
            int(salah.sum()))


def _cek_dekat_pusat_site(gdf, konteks, jarak_km: float):
    """Pusat extent layer tidak lebih jauh dari ``jarak_km`` dari ``pusat_lonlat`` site."""
    pusat = konteks["site"].get("pusat_lonlat")
    if pusat is None or gdf.crs is None or gdf.empty:
        return True, "", 0
    minx, miny, maxx, maxy = gdf.total_bounds
    t = Transformer.from_crs(gdf.crs, konteks["site"]["epsg_utm"], always_xy=True)
    cx, cy = t.transform((minx + maxx) / 2, (miny + maxy) / 2)
    px, py = t.transform(pusat[0], pusat[1])
    jarak = math.hypot(cx - px, cy - py) / 1000
    if not np.isfinite(jarak):
        return False, "pusat layer tidak bisa diproyeksikan (koordinat tidak wajar)", len(gdf)
    return jarak <= jarak_km, f"pusat layer {jarak:,.1f} km dari pusat site (maks {jarak_km} km)", len(gdf)


def _cek_geometri_tidak_kosong(gdf, konteks):
    """Tidak ada baris dengan geometri null/kosong."""
    kosong = gdf.geometry.isna() | gdf.geometry.is_empty
    return not kosong.any(), f"{int(kosong.sum())} baris tanpa geometri (dikarantina)", int(kosong.sum())


def _cek_geometri_valid(gdf, konteks):
    """Semua geometri valid menurut GEOS."""
    g = gdf.geometry[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    n = int((~g.is_valid).sum())
    return n == 0, f"{n} geometri invalid (akan diperbaiki dengan make_valid)", n


def _cek_luas_minimum(gdf, konteks, min_ha: float):
    """Tidak ada poligon dengan luas < ``min_ha`` hektar (dihitung di UTM site)."""
    if gdf.crs is None or gdf.empty:
        return True, "", 0
    luas_ha = gdf.to_crs(konteks["site"]["epsg_utm"]).area / 10_000
    kecil = luas_ha < min_ha
    return not kecil.any(), f"{int(kecil.sum())} poligon < {min_ha} ha (kemungkinan sliver)", int(kecil.sum())


CEK: dict[str, Callable] = {
    "layer_ada": _cek_layer_ada,
    "ada_crs": _cek_ada_crs,
    "tidak_kosong": _cek_tidak_kosong,
    "kolom_wajib": _cek_kolom_wajib,
    "id_unik": _cek_id_unik,
    "tipe_geometri": _cek_tipe_geometri,
    "koordinat_wajar": _cek_koordinat_wajar,
    "dekat_pusat_site": _cek_dekat_pusat_site,
    "geometri_tidak_kosong": _cek_geometri_tidak_kosong,
    "geometri_valid": _cek_geometri_valid,
    "luas_minimum": _cek_luas_minimum,
}


def _isi_argumen(argumen: dict, cfg: dict) -> dict:
    """Mengganti string 'parameter.xxx' dengan nilai cfg['parameter']['xxx']."""
    hasil = {}
    for k, v in argumen.items():
        if isinstance(v, str) and v.startswith("parameter."):
            v = cfg["parameter"][v.split(".", 1)[1]]
        hasil[k] = v
    return hasil


def periksa_layer(gdf: gpd.GeoDataFrame | None, nama_layer: str, kontrak: list[dict],
                  konteks: dict) -> list[dict]:
    """Menjalankan semua aturan kontrak untuk satu layer.

    Args:
        gdf: Layer seperti dibaca dari file (CRS asli, biasanya EPSG:4326), atau None
            bila layer tidak ada.
        nama_layer: Kunci layer di config (``blok``, ``lindung``, ``sungai``).
        kontrak: Daftar aturan untuk layer ini (lihat ``KONTRAK``).
        konteks: ``{"cfg": config, "site": dict site, "nama_site": str}``.

    Returns:
        Daftar temuan (dict) untuk aturan yang TIDAK lolos. Kosong berarti lolos semua.
        Bila layer tidak ada, aturan selain ``layer_ada`` dilewati.
    """
    temuan = []
    for aturan in kontrak:
        if gdf is None and aturan["cek"] != "layer_ada":
            continue
        fungsi = CEK[aturan["cek"]]
        try:
            lolos, pesan, n = fungsi(gdf, konteks, **_isi_argumen(aturan.get("argumen", {}), konteks["cfg"]))
        except Exception as e:  # cek yang crash dianggap gagal, bukan diabaikan
            lolos, pesan, n = False, f"cek gagal dijalankan: {e}", 0
        if not lolos:
            temuan.append({"site": konteks["nama_site"], "layer": nama_layer, "aturan": aturan["id"],
                           "level": aturan["level"], "pesan": pesan, "n_baris": n,
                           "alasan_level": aturan["alasan"]})
        # tanpa CRS, cek berikutnya tidak bermakna
        if not lolos and aturan["cek"] in ("ada_crs", "tidak_kosong") and aturan["level"] == ERROR:
            break
    return temuan


def gerbang_input(data: dict, cfg: dict, site: dict, nama_site: str,
                  kontrak: dict | None = None) -> list[dict]:
    """Gerbang kualitas input: menegakkan ``KONTRAK`` untuk semua layer satu site.

    Args:
        data: ``{"blok": gdf, "lindung": gdf, "sungai": gdf | None}`` dalam CRS asli file.
        cfg: Config pipeline (dipakai untuk ``kolom_id`` dan ``parameter``).
        site: Dict site dari config (butuh ``epsg_utm`` dan ``pusat_lonlat``).
        nama_site: Nama site, untuk laporan.
        kontrak: Kontrak alternatif (default ``KONTRAK``), berguna untuk test.

    Returns:
        Daftar semua temuan (ERROR dan WARNING) bila tidak ada ERROR.

    Raises:
        GagalSite: Bila ada minimal satu temuan ERROR. Pesannya menyebut layer,
            id aturan, dan isi temuan. Daftar temuan lengkap disimpan di atribut
            ``temuan`` pada exception supaya tetap masuk laporan.
    """
    kontrak = kontrak or KONTRAK
    konteks = {"cfg": cfg, "site": site, "nama_site": nama_site}
    temuan = []
    for nama_layer, aturan in kontrak.items():
        temuan += periksa_layer(data.get(nama_layer), nama_layer, aturan, konteks)
    error = [t for t in temuan if t["level"] == ERROR]
    if error:
        pesan = "; ".join(f"layer '{t['layer']}' melanggar {t['aturan']}: {t['pesan']}" for t in error)
        exc = GagalSite(f"gerbang input menolak: {pesan}")
        exc.temuan = temuan
        raise exc
    return temuan


# ---------------------------------------------------------------------------
# 3. VALIDASI OUTPUT (invariant)
# ---------------------------------------------------------------------------
def validasi_output(hasil: gpd.GeoDataFrame, n_input: int, parameter: dict,
                    sungai_tersedia: bool = True) -> None:
    """Memeriksa invariant tabel hasil sebelum diekspor.

    Invariant D1:
        1. Jumlah blok output = jumlah blok input.
        2. ``overlap_pct`` dan ``sempadan_pct`` di rentang 0–100 (NaN diabaikan).
        3. ``overlap_ha`` ≤ ``luas_ha``.
        4. Tidak ada ``status`` kosong.
    Invariant BARU D2 (langkah sempadan sungai):
        5. ``sempadan_ha`` ≤ ``luas_ha`` (ha, CRS UTM site).
        6. ``sempadan_pct`` = 100 × ``sempadan_ha`` / ``luas_ha`` (konsistensi rumus).
        7. ``sempadan_pct`` NaN **hanya jika** layer sungai tidak tersedia.
        8. Blok dengan ``sempadan_pct`` > ambang wajib berstatus TIDAK PATUH.
        9. ``luas_ha`` > 0 dan tidak NaN (make_valid tidak boleh menghapus blok).

    Args:
        hasil: Tabel hasil per blok (CRS UTM site, luas dalam hektar).
        n_input: Jumlah blok di layer input.
        parameter: ``cfg["parameter"]`` (butuh ``ambang_sempadan_pct``).
        sungai_tersedia: False bila layer sungai tidak ada/kosong.

    Raises:
        GagalSite: Berisi semua invariant yang dilanggar. Hasil tidak boleh diekspor.
    """
    m = []
    if len(hasil) != n_input:
        m.append(f"jumlah blok {len(hasil)} ≠ input {n_input}")
    for kol in ["overlap_pct", "sempadan_pct"]:
        v = hasil[kol].dropna()
        if ((v < -TOLERANSI) | (v > 100 + TOLERANSI)).any():
            m.append(f"{kol} di luar 0–100")
    if (hasil["overlap_ha"] > hasil["luas_ha"] + TOLERANSI).any():
        m.append("overlap_ha > luas_ha")
    if hasil["status"].isna().any():
        m.append("ada status kosong")
    # --- BARU D2 ---
    if (hasil["sempadan_ha"] > hasil["luas_ha"] + TOLERANSI).any():
        m.append("sempadan_ha > luas_ha")
    hitung_ulang = 100 * hasil["sempadan_ha"] / hasil["luas_ha"]
    beda = (hitung_ulang - hasil["sempadan_pct"]).abs()
    if (beda > 1e-3).any():
        m.append("sempadan_pct tidak konsisten dengan sempadan_ha / luas_ha")
    n_nan = int(hasil["sempadan_pct"].isna().sum())
    if sungai_tersedia and n_nan:
        m.append(f"{n_nan} blok sempadan_pct NaN padahal layer sungai tersedia")
    if not sungai_tersedia and n_nan != len(hasil):
        m.append("layer sungai tidak tersedia tetapi sempadan_pct terisi")
    lewat = hasil["sempadan_pct"] > parameter["ambang_sempadan_pct"]
    if (hasil.loc[lewat, "status"] != "TIDAK PATUH").any():
        m.append("ada blok melewati ambang sempadan tetapi tidak berstatus TIDAK PATUH")
    if (hasil["luas_ha"].isna() | (hasil["luas_ha"] <= 0)).any():
        m.append("ada blok dengan luas_ha ≤ 0 atau NaN")
    if m:
        raise GagalSite("QC output gagal: " + "; ".join(m))


# ---------------------------------------------------------------------------
# 4. PEMBANDING BASELINE
# ---------------------------------------------------------------------------
def bandingkan_baseline(rekap: pd.DataFrame, baseline: pd.DataFrame,
                        toleransi_pct: float) -> pd.DataFrame:
    """Membandingkan rekap run ini dengan rekap baseline per site.

    Yang dibandingkan: jumlah blok per status (harus sama persis) dan total
    ``overlap_ha`` / ``sempadan_ha`` (boleh beda maks ``toleransi_pct`` %).

    Args:
        rekap: Rekap run ini (indeks = site), kolom seperti ``baseline``.
        baseline: Rekap acuan dari ``docs/baseline_rekap.csv``.
        toleransi_pct: Selisih relatif maksimum (%) untuk kolom luas.

    Returns:
        DataFrame selisih (site, kolom, baseline, sekarang, selisih, status_banding).
        ``status_banding`` = SAMA / BERUBAH / SITE BARU / SITE HILANG.
    """
    baris = []
    for site in sorted(set(rekap.index) | set(baseline.index)):
        if site not in baseline.index:
            baris.append({"site": site, "kolom": "-", "status_banding": "SITE BARU"})
            continue
        if site not in rekap.index:
            baris.append({"site": site, "kolom": "-", "status_banding": "SITE HILANG"})
            continue
        for kol in baseline.columns:
            if kol not in rekap.columns:
                continue
            a, b = baseline.loc[site, kol], rekap.loc[site, kol]
            if kol.endswith("_ha"):
                rel = 0.0 if a == b else abs(b - a) / max(abs(a), 1e-9) * 100
                sama = rel <= toleransi_pct
            else:
                sama = a == b
            baris.append({"site": site, "kolom": kol, "baseline": a, "sekarang": b,
                          "selisih": b - a, "status_banding": "SAMA" if sama else "BERUBAH"})
    return pd.DataFrame(baris)
