"""Pipeline Monitoring Kepatuhan Konsesi (Modul 5 · Spatial Workflow Engineering).

Alur per site:
    0 validasi config → 1 muat data → 2 gerbang input (validasi.KONTRAK)
    → 3 bersihkan + reproyeksi ke UTM → 4 buffer kawasan lindung
    → 5 luas irisan zona penyangga → 6 luas irisan sempadan sungai
    → 7 status → 8 validasi output → 9 ekspor
Lalu untuk batch: 10 rekap + baseline + kamus data + manifest.

Semua luas dalam hektar (1 ha = 10.000 m²) dan semua hitungan geometri
dilakukan di CRS UTM masing-masing site (``epsg_utm`` di config, satuan meter).
Tidak ada variabel global yang berubah; semua masukan lewat argumen/config.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import CRS
from shapely.geometry import LineString, Polygon, box
from shapely.validation import make_valid

import validasi
from validasi import GagalSite

__version__ = "2.0.0"  # D1 = 1.0.0
M2_PER_HA = 10_000
STATUS_URUT = ["PATUH", "PERLU REVIEW", "TIDAK PATUH"]
LAYER_OUTPUT = "kepatuhan_blok"

# ---------------------------------------------------------------------------
# KAMUS DATA (sumber tunggal deskripsi kolom; docs/kamus_data.* dibuat dari sini)
# ---------------------------------------------------------------------------
KAMUS_DATA: dict[str, dict[str, dict]] = {
    LAYER_OUTPUT: {
        "site": {"tipe": "teks", "satuan": "-", "langkah": "orkestrasi",
                 "deskripsi": "Nama site sesuai kunci di config.json (sites)."},
        "id_blok": {"tipe": "teks", "satuan": "-", "langkah": "input",
                    "deskripsi": "Kode unik blok dari data vendor (kolom_id di config). Kunci penelusuran."},
        "luas_ha": {"tipe": "desimal", "satuan": "ha", "langkah": "5 overlay_luas",
                    "deskripsi": "Luas blok setelah make_valid, dihitung di CRS UTM site (m² / 10.000)."},
        "overlap_ha": {"tipe": "desimal", "satuan": "ha", "langkah": "5 overlay_luas",
                       "deskripsi": "Luas bagian blok yang masuk zona penyangga kawasan lindung "
                                    "(buffer parameter.buffer_lindung_m meter, sudah di-union)."},
        "overlap_pct": {"tipe": "desimal", "satuan": "% (0–100)", "langkah": "5 overlay_luas",
                        "deskripsi": "100 × overlap_ha / luas_ha."},
        "sempadan_ha": {"tipe": "desimal", "satuan": "ha", "langkah": "6 analisis_sempadan_sungai",
                        "deskripsi": "Luas bagian blok di sempadan sungai (buffer parameter.sempadan_sungai_m "
                                     "meter tiap sisi garis sungai). NaN bila layer sungai tidak tersedia."},
        "sempadan_pct": {"tipe": "desimal", "satuan": "% (0–100)", "langkah": "6 analisis_sempadan_sungai",
                         "deskripsi": "100 × sempadan_ha / luas_ha. NaN bila layer sungai tidak tersedia."},
        "status": {"tipe": "kategori", "satuan": "-", "langkah": "7 tentukan_status",
                   "deskripsi": "TIDAK PATUH bila overlap_pct > ambang_overlap_pct atau sempadan_pct > "
                                "ambang_sempadan_pct; PERLU REVIEW bila ada irisan di bawah ambang atau "
                                "sempadan NaN; PATUH bila tanpa irisan."},
        "alasan": {"tipe": "teks", "satuan": "-", "langkah": "7 alasan_status",
                   "deskripsi": "Penjelasan singkat angka yang menentukan status; '-' bila PATUH."},
        "geometry": {"tipe": "MultiPolygon/Polygon", "satuan": "meter (CRS UTM site)", "langkah": "3 reproyeksi",
                     "deskripsi": "Geometri blok dalam EPSG UTM site (lihat epsg_utm di manifest)."},
    },
    "ringkasan (CSV)": {
        "site": {"tipe": "teks", "satuan": "-", "langkah": "10", "deskripsi": "Nama site."},
        "PATUH": {"tipe": "bilangan bulat", "satuan": "blok", "langkah": "10", "deskripsi": "Jumlah blok PATUH."},
        "PERLU REVIEW": {"tipe": "bilangan bulat", "satuan": "blok", "langkah": "10",
                         "deskripsi": "Jumlah blok PERLU REVIEW."},
        "TIDAK PATUH": {"tipe": "bilangan bulat", "satuan": "blok", "langkah": "10",
                        "deskripsi": "Jumlah blok TIDAK PATUH."},
        "total_overlap_ha": {"tipe": "desimal", "satuan": "ha", "langkah": "10",
                             "deskripsi": "Jumlah overlap_ha semua blok di site."},
        "total_sempadan_ha": {"tipe": "desimal", "satuan": "ha", "langkah": "10",
                              "deskripsi": "Jumlah sempadan_ha semua blok di site (NaN diabaikan)."},
        "GAGAL": {"tipe": "teks", "satuan": "-", "langkah": "10",
                  "deskripsi": "Alasan site gagal (kosong bila berhasil)."},
    },
}


# ---------------------------------------------------------------------------
# 0. CONFIG, PATH, LOGGING
# ---------------------------------------------------------------------------
def muat_config(path: str | Path) -> dict:
    """Membaca config.json dan mencatat folder project.

    Args:
        path: Path file config JSON.

    Returns:
        Dict config. Key tambahan ``_root`` = folder tempat config berada; semua
        path relatif di config dihitung dari folder ini, sehingga pipeline bisa
        dijalankan dari folder mana pun.
    """
    path = Path(path).resolve()
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["_root"] = str(path.parent)
    cfg["_config_path"] = str(path)
    return cfg


def path_proyek(cfg: dict, relatif: str | Path) -> Path:
    """Mengubah path relatif di config menjadi path absolut terhadap folder project.

    Args:
        cfg: Config (boleh tanpa ``_root``; default folder kerja saat ini).
        relatif: Path dari config.

    Returns:
        Path absolut.
    """
    p = Path(relatif)
    return p if p.is_absolute() else Path(cfg.get("_root", ".")) / p


def validasi_config(cfg: dict) -> None:
    """Langkah 0. Memastikan key wajib config ada.

    Args:
        cfg: Config pipeline.

    Raises:
        ValueError: Bila ada key wajib yang hilang. Seluruh batch berhenti.
    """
    wajib = ["folder_output", "folder_log", "folder_docs", "kolom_id", "parameter", "sites", "layer"]
    hilang = [k for k in wajib if k not in cfg]
    for p in ["buffer_lindung_m", "ambang_overlap_pct", "sempadan_sungai_m", "ambang_sempadan_pct",
              "luas_blok_minimum_ha", "jarak_maks_dari_pusat_km", "toleransi_baseline_pct"]:
        if p not in cfg.get("parameter", {}):
            hilang.append(f"parameter.{p}")
    for nama, s in cfg.get("sites", {}).items():
        for k in ["epsg_utm", "path", "pusat_lonlat"]:
            if k not in s:
                hilang.append(f"sites.{nama}.{k}")
    for k in ["blok", "lindung", "sungai"]:
        if k not in cfg.get("layer", {}):
            hilang.append(f"layer.{k}")
    if hilang:
        raise ValueError(f"Config tidak lengkap: {hilang}")


def siapkan_logger(folder_log: Path, run_id: str) -> logging.Logger:
    """Logger ke layar dan ke ``{folder_log}/run_{run_id}.log``.

    Args:
        folder_log: Folder log (dibuat bila belum ada).
        run_id: Penanda run, format ``YYYYMMDD_HHMMSS``.

    Returns:
        Logger bernama ``kepatuhan``.
    """
    folder_log.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("kepatuhan")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):
        h.close()
        logger.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%H:%M:%S")
    for h in (logging.StreamHandler(sys.stdout),
              logging.FileHandler(folder_log / f"run_{run_id}.log", mode="w", encoding="utf-8")):
        h.setFormatter(fmt)
        logger.addHandler(h)
    return logger


def sidik_jari(path: str | Path) -> str:
    """SHA-256 isi file (hex). Dipakai manifest untuk membuktikan file mana yang dipakai.

    Args:
        path: Path file.

    Returns:
        String heksadesimal 64 karakter.
    """
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blok in iter(lambda: f.read(1 << 20), b""):
            h.update(blok)
    return h.hexdigest()


def sidik_jari_config(cfg: dict) -> str:
    """SHA-256 isi config (tanpa key internal berawalan ``_``), urutan key distandarkan.

    Args:
        cfg: Config pipeline.

    Returns:
        String heksadesimal 64 karakter.
    """
    bersih = {k: v for k, v in cfg.items() if not k.startswith("_")}
    return hashlib.sha256(json.dumps(bersih, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------------------
# DATA DEMO
# ---------------------------------------------------------------------------
def buat_data_demo(nama: str, site: dict, path: Path, seed: int = 0) -> None:
    """Membuat 3 layer demo sintetis (blok, kawasan_lindung, sungai) dalam EPSG:4326.

    Bukan batas konsesi/kawasan resmi. Grid 3×3 blok @ 1 km × 1 km (100 ha) di
    sekitar ``pusat_lonlat``. Site ``nikel_sultra`` diberi satu geometri invalid
    (bowtie) untuk menguji gerbang.

    Args:
        nama: Nama site.
        site: Dict site (butuh ``epsg_utm`` dan ``pusat_lonlat``).
        path: File GeoPackage tujuan (ditimpa).
        seed: Seed acak agar hasil bisa diulang.
    """
    rng = np.random.default_rng(seed)
    crs_utm = CRS.from_epsg(site["epsg_utm"])
    lon, lat = site["pusat_lonlat"]
    pusat = gpd.GeoSeries.from_xy([lon], [lat], crs=4326).to_crs(crs_utm)[0]
    x0, y0 = pusat.x - 1500, pusat.y - 1500

    blok = [{"id_blok": f"{nama[:3].upper()}-{i * 3 + j + 1:02d}",
             "geometry": box(x0 + i * 1000, y0 + j * 1000, x0 + (i + 1) * 1000, y0 + (j + 1) * 1000)}
            for i in range(3) for j in range(3)]
    gdf_blok = gpd.GeoDataFrame(blok, crs=crs_utm)
    if nama == "nikel_sultra":
        a, b = x0 + 2000, y0 + 2000
        gdf_blok.loc[8, "geometry"] = Polygon([(a, b), (a + 1000, b + 1000), (a + 1000, b), (a, b + 1000)])

    off = rng.uniform(-150, 150)
    lindung = Polygon([(x0 + 2600 + off, y0 + 1800), (x0 + 3800, y0 + 1700),
                       (x0 + 3900, y0 + 3600), (x0 + 2500 + off, y0 + 3500)])
    gdf_lindung = gpd.GeoDataFrame({"nama": ["Kawasan lindung (demo)"]}, geometry=[lindung], crs=crs_utm)

    xs = np.linspace(x0 - 300, x0 + 3300, 40)
    ys = y0 + 900 + 500 * np.sin((xs - x0) / 700 + rng.uniform(0, 3)) + (xs - x0) * 0.25
    gdf_sungai = gpd.GeoDataFrame({"nama": ["Sungai (demo)"]}, geometry=[LineString(zip(xs, ys))], crs=crs_utm)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    for layer, gdf in [("blok", gdf_blok), ("kawasan_lindung", gdf_lindung), ("sungai", gdf_sungai)]:
        gdf.to_crs(4326).to_file(path, layer=layer, driver="GPKG")


# ---------------------------------------------------------------------------
# 1–3. MUAT, BERSIHKAN, REPROYEKSI
# ---------------------------------------------------------------------------
def muat_data(path: Path, layer: dict) -> dict:
    """Langkah 1. Membaca semua layer dari satu GeoPackage.

    Layer yang tidak terbaca diisi None; keputusan berhenti/lanjut diserahkan ke
    gerbang input (aturan ``layer_ada`` di ``validasi.KONTRAK``).

    Args:
        path: File GeoPackage site.
        layer: ``{"blok": nama_layer, "lindung": ..., "sungai": ...}``.

    Returns:
        ``{kunci: GeoDataFrame | None}`` dalam CRS asli file.

    Raises:
        GagalSite: Bila file tidak ada.
    """
    if not Path(path).exists():
        raise GagalSite(f"file tidak ditemukan: {path}")
    data = {}
    for kunci, nama_layer in layer.items():
        try:
            data[kunci] = gpd.read_file(path, layer=nama_layer)
        except Exception:
            data[kunci] = None
    return data


def bersihkan(data: dict, folder_karantina: Path, nama_site: str, log: logging.Logger) -> dict:
    """Langkah 3a. Mengarantina baris tanpa geometri dan memperbaiki geometri invalid.

    Baris tanpa geometri ditulis ke ``{folder_karantina}/karantina_{site}_{layer}.csv``,
    bukan dibuang diam-diam. Geometri invalid diperbaiki dengan ``make_valid``.

    Args:
        data: Hasil ``muat_data`` yang sudah lolos gerbang.
        folder_karantina: Folder tujuan file karantina.
        nama_site: Nama site.
        log: Logger.

    Returns:
        Dict layer yang sudah bersih (CRS tidak berubah).
    """
    bersih = {}
    for kunci, gdf in data.items():
        if gdf is None:
            bersih[kunci] = None
            continue
        kosong = gdf.geometry.isna() | gdf.geometry.is_empty
        if kosong.any():
            folder_karantina.mkdir(parents=True, exist_ok=True)
            f = folder_karantina / f"karantina_{nama_site}_{kunci}.csv"
            pd.DataFrame(gdf[kosong].drop(columns="geometry")).to_csv(f, index=False)
            log.warning(f"  {int(kosong.sum())} baris {kunci} tanpa geometri dikarantina → {f.name}")
        gdf = gdf[~kosong].copy()
        n_invalid = int((~gdf.geometry.is_valid).sum())
        if n_invalid:
            gdf["geometry"] = gdf.geometry.apply(make_valid)
            log.warning(f"  {n_invalid} geometri invalid di layer {kunci} diperbaiki (make_valid)")
        bersih[kunci] = gdf
    return bersih


def reproyeksi(data: dict, epsg: int) -> dict:
    """Langkah 3b. Semua layer ke CRS UTM site supaya luas & jarak dalam meter.

    Args:
        data: Dict layer.
        epsg: Kode EPSG tujuan (``epsg_utm`` site).

    Returns:
        Dict layer dalam EPSG tujuan (None tetap None).

    Raises:
        GagalSite: Bila CRS tujuan tidak bersatuan meter.
    """
    crs = CRS.from_epsg(epsg)
    if crs.axis_info[0].unit_name not in ("metre", "meter"):
        raise GagalSite(f"EPSG:{epsg} bukan CRS bersatuan meter")
    return {k: (g.to_crs(crs) if g is not None else None) for k, g in data.items()}


# ---------------------------------------------------------------------------
# 4–6. ANALISIS
# ---------------------------------------------------------------------------
def buffer_zona(gdf: gpd.GeoDataFrame, jarak_m: float, nama_parameter: str):
    """Membuat zona buffer yang sudah di-union menjadi satu geometri.

    Args:
        gdf: Layer sumber dalam CRS bersatuan meter.
        jarak_m: Jarak buffer dalam meter (harus > 0).
        nama_parameter: Nama parameter config, untuk pesan error.

    Returns:
        Satu geometri shapely (CRS sama dengan ``gdf``).

    Raises:
        GagalSite: Bila ``jarak_m`` ≤ 0.
    """
    if jarak_m <= 0:
        raise GagalSite(f"{nama_parameter} harus > 0 (sekarang {jarak_m})")
    return gdf.buffer(jarak_m).union_all()


def buffer_lindung(lindung: gpd.GeoDataFrame, jarak_m: float):
    """Langkah 4. Zona penyangga kawasan lindung.

    Args:
        lindung: Layer kawasan lindung (CRS UTM, meter).
        jarak_m: ``parameter.buffer_lindung_m`` dalam meter.

    Returns:
        Satu geometri zona penyangga (poligon lindung + buffer).
    """
    return buffer_zona(lindung, jarak_m, "buffer_lindung_m")


def luas_irisan_per_blok(blok: gpd.GeoDataFrame, zona, kolom: str) -> gpd.GeoDataFrame:
    """Luas irisan tiap blok dengan sebuah zona, dalam hektar.

    Args:
        blok: Layer blok dalam CRS bersatuan meter.
        zona: GeoDataFrame/GeoSeries/geometri shapely zona, CRS sama dengan ``blok``.
            Zona kosong (None, geometri kosong, atau GeoDataFrame tanpa baris)
            menghasilkan 0 ha.
        kolom: Nama kolom hasil (mis. ``"sempadan_ha"``).

    Returns:
        Salinan ``blok`` dengan kolom ``kolom`` (ha) ditambahkan, indeks direset.

    Raises:
        ValueError: Bila CRS ``blok`` dan ``zona`` berbeda atau bukan meter.
    """
    hasil = blok.copy().reset_index(drop=True)
    if hasil.crs is None or not hasil.crs.is_projected:
        raise ValueError("blok harus dalam CRS terproyeksi (meter)")
    if isinstance(zona, (gpd.GeoDataFrame, gpd.GeoSeries)):
        if zona.crs is not None and zona.crs != hasil.crs:
            raise ValueError(f"CRS zona {zona.crs} ≠ CRS blok {hasil.crs}")
        zona = zona.geometry.union_all() if len(zona) else None
    if zona is None or zona.is_empty:
        hasil[kolom] = 0.0
        return hasil
    hasil[kolom] = hasil.geometry.intersection(zona).area / M2_PER_HA
    return hasil


def overlay_luas(blok: gpd.GeoDataFrame, zona) -> gpd.GeoDataFrame:
    """Langkah 5. Luas blok dan luas yang masuk zona penyangga lindung.

    Args:
        blok: Layer blok (CRS UTM, meter).
        zona: Zona penyangga dari ``buffer_lindung``.

    Returns:
        Blok dengan kolom ``luas_ha``, ``overlap_ha`` (ha) dan ``overlap_pct`` (%).
    """
    hasil = luas_irisan_per_blok(blok, zona, "overlap_ha")
    hasil.insert(len(hasil.columns) - 2, "luas_ha", hasil.area / M2_PER_HA)
    hasil["overlap_pct"] = 100 * hasil["overlap_ha"] / hasil["luas_ha"]
    return hasil


def analisis_sempadan_sungai(hasil: gpd.GeoDataFrame, sungai: gpd.GeoDataFrame | None,
                             lebar_m: float, log: logging.Logger | None = None) -> gpd.GeoDataFrame:
    """Langkah 6. Luas blok di sempadan sungai.

    Sempadan = buffer ``lebar_m`` meter di kiri-kanan garis sungai.

    Args:
        hasil: Tabel blok dari ``overlay_luas`` (CRS UTM, punya ``luas_ha``).
        sungai: Layer garis sungai (CRS sama), atau None bila tidak tersedia.
        lebar_m: ``parameter.sempadan_sungai_m`` (meter, > 0).
        log: Logger opsional.

    Returns:
        Tabel dengan ``sempadan_ha`` (ha) dan ``sempadan_pct`` (%). Bila sungai
        tidak tersedia, keduanya NaN (blok akan jadi PERLU REVIEW).

    Raises:
        GagalSite: Bila ``lebar_m`` ≤ 0.
    """
    if lebar_m <= 0:
        raise GagalSite(f"sempadan_sungai_m harus > 0 (sekarang {lebar_m})")
    if sungai is None or sungai.empty:
        if log:
            log.warning("  layer sungai tidak tersedia → sempadan_ha = NaN")
        hasil = hasil.copy()
        hasil["sempadan_ha"] = np.nan
        hasil["sempadan_pct"] = np.nan
        return hasil
    zona = buffer_zona(sungai, lebar_m, "sempadan_sungai_m")
    hasil = luas_irisan_per_blok(hasil, zona, "sempadan_ha")
    hasil["sempadan_pct"] = 100 * hasil["sempadan_ha"] / hasil["luas_ha"]
    return hasil


# ---------------------------------------------------------------------------
# 7. STATUS
# ---------------------------------------------------------------------------
def tentukan_status(row, p: dict) -> str:
    """Langkah 7. Status kepatuhan satu blok.

    Args:
        row: Baris dengan ``overlap_pct`` dan ``sempadan_pct`` (%, boleh NaN).
        p: ``cfg["parameter"]`` (``ambang_overlap_pct``, ``ambang_sempadan_pct`` dalam %).

    Returns:
        ``"TIDAK PATUH"``, ``"PERLU REVIEW"``, atau ``"PATUH"``.
    """
    ov, sp = row["overlap_pct"], row["sempadan_pct"]
    if ov > p["ambang_overlap_pct"] or (not math.isnan(sp) and sp > p["ambang_sempadan_pct"]):
        return "TIDAK PATUH"
    if math.isnan(sp) or ov > 0 or sp > 0:
        return "PERLU REVIEW"
    return "PATUH"


def alasan_status(row, p: dict) -> str:
    """Penjelasan singkat status supaya bisa ditelusuri.

    Args:
        row: Baris dengan ``overlap_pct`` dan ``sempadan_pct`` (%).
        p: ``cfg["parameter"]``.

    Returns:
        Teks alasan, atau ``"-"`` bila tidak ada irisan.
    """
    alasan = []
    if row["overlap_pct"] > p["ambang_overlap_pct"]:
        alasan.append(f"penyangga lindung {row['overlap_pct']:.1f}% > {p['ambang_overlap_pct']}%")
    elif row["overlap_pct"] > 0:
        alasan.append(f"penyangga lindung {row['overlap_pct']:.1f}%")
    if math.isnan(row["sempadan_pct"]):
        alasan.append("data sungai tidak ada")
    elif row["sempadan_pct"] > p["ambang_sempadan_pct"]:
        alasan.append(f"sempadan sungai {row['sempadan_pct']:.1f}% > {p['ambang_sempadan_pct']}%")
    elif row["sempadan_pct"] > 0:
        alasan.append(f"sempadan sungai {row['sempadan_pct']:.1f}%")
    return "; ".join(alasan) or "-"


# ---------------------------------------------------------------------------
# 9. EKSPOR
# ---------------------------------------------------------------------------
def ekspor(hasil: gpd.GeoDataFrame, nama: str, folder: Path, tanggal: str) -> list[Path]:
    """Langkah 9. Menulis hasil ke GeoPackage + CSV bertanggal.

    Hanya kolom yang ada di ``KAMUS_DATA`` yang diekspor, sehingga setiap kolom
    output pasti terdokumentasi.

    Args:
        hasil: Tabel hasil yang sudah lolos ``validasi.validasi_output``.
        nama: Nama site.
        folder: Folder output.
        tanggal: ``YYYYMMDD``.

    Returns:
        ``[path_gpkg, path_csv]``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    kolom = [k for k in KAMUS_DATA[LAYER_OUTPUT] if k in hasil.columns]
    hasil = hasil[kolom]
    gpkg = folder / f"{nama}_kepatuhan_{tanggal}.gpkg"
    csv = folder / f"{nama}_kepatuhan_{tanggal}.csv"
    gpkg.unlink(missing_ok=True)
    hasil.to_file(gpkg, layer=LAYER_OUTPUT, driver="GPKG")
    hasil.drop(columns="geometry").round(3).to_csv(csv, index=False)
    return [gpkg, csv]


# ---------------------------------------------------------------------------
# DOKUMENTASI OTOMATIS
# ---------------------------------------------------------------------------
def tulis_kamus_data(path_gpkg: list[Path], folder_docs: Path) -> list[str]:
    """Menulis ``kamus_data.md`` dan ``kamus_data.csv`` dari ``KAMUS_DATA``.

    Kolom dibaca langsung dari GeoPackage hasil, jadi kolom baru yang lupa
    dideskripsikan akan muncul dengan status ``BELUM DIDESKRIPSIKAN``.

    Args:
        path_gpkg: Daftar GeoPackage hasil run ini.
        folder_docs: Folder ``docs/``.

    Returns:
        Daftar ``"layer.kolom"`` yang belum dideskripsikan (harus kosong).
    """
    folder_docs.mkdir(parents=True, exist_ok=True)
    kolom_nyata: dict[str, list[str]] = {}
    for p in path_gpkg:
        for layer in gpd.list_layers(p)["name"]:
            cols = list(gpd.read_file(p, layer=layer, rows=0).columns)
            kolom_nyata.setdefault(layer, [])
            kolom_nyata[layer] += [c for c in cols if c not in kolom_nyata[layer]]
    baris, belum = [], []
    for layer, kamus in KAMUS_DATA.items():
        kolom = kolom_nyata.get(layer, list(kamus))
        for k in kolom:
            info = kamus.get(k)
            if info is None:
                belum.append(f"{layer}.{k}")
                info = {"tipe": "?", "satuan": "?", "langkah": "?", "deskripsi": "BELUM DIDESKRIPSIKAN"}
            baris.append({"layer": layer, "kolom": k, **info})
    df = pd.DataFrame(baris)
    df.to_csv(folder_docs / "kamus_data.csv", index=False)
    md = ["# Kamus data", "",
          f"Dibuat otomatis oleh `workflow.tulis_kamus_data()` · workflow v{__version__}.",
          "Semua luas dalam **hektar (ha)**, dihitung di **CRS UTM site** (`epsg_utm` di config/manifest).",
          "File output: `output/{site}_kepatuhan_{YYYYMMDD}.gpkg` (layer `kepatuhan_blok`) dan `.csv`.", ""]
    for layer, sub in df.groupby("layer", sort=False):
        md += [f"## Layer `{layer}`", "", "| Kolom | Tipe | Satuan | Langkah | Deskripsi |", "|---|---|---|---|---|"]
        md += [f"| `{r.kolom}` | {r.tipe} | {r.satuan} | {r.langkah} | {r.deskripsi} |" for r in sub.itertuples()]
        md.append("")
    (folder_docs / "kamus_data.md").write_text("\n".join(md), encoding="utf-8")
    return belum


def versi_lingkungan() -> dict:
    """Versi Python dan library utama, untuk manifest.

    Returns:
        Dict nama → versi.
    """
    import pyogrio
    import pyproj
    import shapely
    return {"python": platform.python_version(), "geopandas": gpd.__version__, "shapely": shapely.__version__,
            "pyproj": pyproj.__version__, "pandas": pd.__version__, "numpy": np.__version__,
            "pyogrio": pyogrio.__version__}


def _git_commit(folder: Path) -> str | None:
    """Commit git saat ini bila folder adalah repository; None bila bukan."""
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=folder, capture_output=True,
                              text=True, timeout=5, check=True).stdout.strip()
    except Exception:
        return None


def _git_kode_bersih(folder: Path) -> bool | None:
    """True bila kode & config sama persis dengan commit (tidak ada perubahan belum di-commit).

    Hanya file kode dan config yang diperiksa; output/log memang berubah setiap run.
    None bila folder bukan repository git.
    """
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", "workflow.py", "validasi.py",
                              "run_pipeline.py", "config.json"], cwd=folder, capture_output=True,
                             text=True, timeout=5, check=True).stdout
        return out.strip() == ""
    except Exception:
        return None


def tulis_manifest(manifest: dict, folder_docs: Path, run_id: str) -> Path:
    """Menyimpan manifest run ke ``docs/manifest_{run_id}.json`` dan ``docs/manifest_terakhir.json``.

    Args:
        manifest: Isi manifest.
        folder_docs: Folder ``docs/``.
        run_id: ``YYYYMMDD_HHMMSS``.

    Returns:
        Path manifest bertanggal.
    """
    folder_docs.mkdir(parents=True, exist_ok=True)
    teks = json.dumps(manifest, indent=2, ensure_ascii=False, default=str)
    p = folder_docs / f"manifest_{run_id}.json"
    p.write_text(teks, encoding="utf-8")
    (folder_docs / "manifest_terakhir.json").write_text(teks, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# ORKESTRASI
# ---------------------------------------------------------------------------
def proses_site(nama: str, site: dict, cfg: dict, log: logging.Logger, tanggal: str,
                catatan: dict) -> gpd.GeoDataFrame:
    """Menjalankan langkah 1–9 untuk satu site.

    Args:
        nama: Nama site.
        site: Dict site dari config.
        cfg: Config.
        log: Logger.
        tanggal: ``YYYYMMDD`` untuk nama file output.
        catatan: Dict yang diisi untuk manifest (input, temuan, output).

    Returns:
        Tabel hasil per blok (CRS UTM site).

    Raises:
        GagalSite: Bila gerbang input atau validasi output menolak.
    """
    p = cfg["parameter"]
    path_input = path_proyek(cfg, site["path"])
    log.info(f"[{nama}] mulai, sektor {site.get('sektor', '-')}, EPSG:{site['epsg_utm']}")
    catatan["input"] = {"path": site["path"]}
    if path_input.exists():
        catatan["input"].update({"sha256": sidik_jari(path_input), "bytes": path_input.stat().st_size,
                                 "diubah": datetime.fromtimestamp(path_input.stat().st_mtime).isoformat()})
    data = muat_data(path_input, cfg["layer"])                                               # 1
    try:
        temuan = validasi.gerbang_input(data, cfg, site, nama)                                # 2
    except GagalSite as e:
        catatan["temuan_input"] = getattr(e, "temuan", [])
        raise
    catatan["temuan_input"] = temuan
    for t in temuan:
        log.warning(f"  [{t['aturan']}] {t['layer']}: {t['pesan']}")
    data = bersihkan(data, path_proyek(cfg, cfg["folder_output"]) / "karantina", nama, log)   # 3a
    data = reproyeksi(data, site["epsg_utm"])                                                 # 3b
    zona = buffer_lindung(data["lindung"], p["buffer_lindung_m"])                             # 4
    hasil = overlay_luas(data["blok"], zona)                                                  # 5
    hasil = analisis_sempadan_sungai(hasil, data["sungai"], p["sempadan_sungai_m"], log)       # 6
    hasil["status"] = hasil.apply(tentukan_status, axis=1, p=p)                               # 7
    hasil["alasan"] = hasil.apply(alasan_status, axis=1, p=p)
    hasil.insert(0, "site", nama)
    sungai_ada = data["sungai"] is not None and not data["sungai"].empty
    validasi.validasi_output(hasil, len(data["blok"]), p, sungai_tersedia=sungai_ada)          # 8
    files = ekspor(hasil, nama, path_proyek(cfg, cfg["folder_output"]), tanggal)               # 9
    catatan["output"] = [{"path": str(f.relative_to(cfg.get("_root", Path.cwd()))) if cfg.get("_root") else str(f),
                          "sha256": sidik_jari(f)} for f in files]
    catatan["jumlah_blok"] = len(hasil)
    log.info(f"[{nama}] selesai → {files[0].name} | " +
             ", ".join(f"{k}: {v}" for k, v in hasil["status"].value_counts().items()))
    return hasil


def buat_rekap(semua: list[gpd.GeoDataFrame]) -> pd.DataFrame:
    """Rekap per site: jumlah blok per status dan total luas irisan (ha).

    Args:
        semua: Daftar tabel hasil per site.

    Returns:
        DataFrame berindeks ``site``.
    """
    if not semua:
        return pd.DataFrame(columns=STATUS_URUT + ["total_overlap_ha", "total_sempadan_ha"])
    g = pd.concat([pd.DataFrame(h.drop(columns="geometry")) for h in semua], ignore_index=True)
    rekap = (g.groupby(["site", "status"]).size().unstack(fill_value=0)
             .reindex(columns=STATUS_URUT, fill_value=0))
    rekap["total_overlap_ha"] = g.groupby("site")["overlap_ha"].sum().round(4)
    rekap["total_sempadan_ha"] = g.groupby("site")["sempadan_ha"].sum(min_count=1).round(4)
    rekap.columns.name = None
    return rekap


def jalankan_semua(cfg: dict, sites: list[str] | None = None, perbarui_baseline: bool = False) -> dict:
    """Menjalankan pipeline untuk semua site (atau sebagian) dalam satu perintah.

    Site yang gagal dicatat lalu batch lanjut. Di akhir: rekap, laporan
    validasi input, perbandingan baseline, kamus data, dan manifest ditulis.

    Args:
        cfg: Config dari ``muat_config``.
        sites: Nama site yang dijalankan; None = semua.
        perbarui_baseline: True untuk menimpa ``docs/baseline_rekap.csv`` dengan rekap run ini.

    Returns:
        Dict ``{"ringkasan", "gagal", "temuan", "banding_baseline", "manifest", "kolom_belum_terdokumentasi"}``.

    Raises:
        ValueError: Config tidak lengkap atau nama site tidak dikenal.
    """
    validasi_config(cfg)                                                                       # 0
    if sites:
        asing = [s for s in sites if s not in cfg["sites"]]
        if asing:
            raise ValueError(f"site tidak dikenal: {asing}; pilihan: {list(cfg['sites'])}")
    mulai = datetime.now()
    run_id, tanggal = mulai.strftime("%Y%m%d_%H%M%S"), mulai.strftime("%Y%m%d")
    folder_log, folder_docs = path_proyek(cfg, cfg["folder_log"]), path_proyek(cfg, cfg["folder_docs"])
    folder_out = path_proyek(cfg, cfg["folder_output"])
    log = siapkan_logger(folder_log, run_id)
    log.info(f"Run {run_id} · workflow v{__version__} · config {sidik_jari_config(cfg)[:12]}")

    dipilih = {k: v for k, v in cfg["sites"].items() if not sites or k in sites}
    semua, gagal, temuan_semua, catatan_site = [], [], [], {}
    for nama, site in dipilih.items():
        catatan = {"epsg_utm": site["epsg_utm"], "sektor": site.get("sektor")}
        try:
            semua.append(proses_site(nama, site, cfg, log, tanggal, catatan))
            catatan["status"] = "BERHASIL"
        except GagalSite as e:
            log.error(f"[{nama}] GAGAL: {e} → lanjut site berikutnya")
            gagal.append({"site": nama, "alasan": str(e)})
            catatan.update(status="GAGAL", alasan=str(e))
        except Exception as e:
            log.exception(f"[{nama}] ERROR tak terduga: {e}")
            gagal.append({"site": nama, "alasan": f"error tak terduga: {e}"})
            catatan.update(status="GAGAL", alasan=f"error tak terduga: {e}")
        temuan_semua += catatan.get("temuan_input", [])
        catatan["n_temuan_input"] = {lv: sum(t["level"] == lv for t in catatan.get("temuan_input", []))
                                     for lv in (validasi.ERROR, validasi.WARNING)}
        catatan.pop("temuan_input", None)
        catatan_site[nama] = catatan

    # 10. rekap + laporan
    rekap = buat_rekap(semua)
    ringkasan = rekap.copy()
    ringkasan["GAGAL"] = ""
    for g in gagal:
        ringkasan.loc[g["site"], "GAGAL"] = g["alasan"]
    ringkasan[STATUS_URUT] = ringkasan[STATUS_URUT].astype("Int64")
    ringkasan.index.name = "site"
    folder_out.mkdir(parents=True, exist_ok=True)
    f_ringkasan = folder_out / f"ringkasan_{tanggal}.csv"
    ringkasan.to_csv(f_ringkasan)

    f_temuan = folder_log / f"validasi_input_{run_id}.csv"
    kol_temuan = ["site", "layer", "aturan", "level", "pesan", "n_baris", "alasan_level"]
    pd.DataFrame(temuan_semua, columns=kol_temuan).to_csv(f_temuan, index=False)
    log.info(f"Laporan validasi input: {f_temuan.name} ({len(temuan_semua)} temuan)")

    f_baseline = folder_docs / "baseline_rekap.csv"
    banding = pd.DataFrame()
    if perbarui_baseline or not f_baseline.exists():
        if not rekap.empty:
            folder_docs.mkdir(parents=True, exist_ok=True)
            rekap.rename_axis("site").to_csv(f_baseline)
            log.info(f"Baseline ditulis: {f_baseline.name}")
    else:
        baseline = pd.read_csv(f_baseline, index_col="site")
        if sites:
            baseline = baseline[baseline.index.isin(sites)]
        banding = validasi.bandingkan_baseline(rekap, baseline, cfg["parameter"]["toleransi_baseline_pct"])
        banding.to_csv(folder_log / f"banding_baseline_{run_id}.csv", index=False)
        berubah = banding[banding["status_banding"] != "SAMA"]
        if berubah.empty:
            log.info("Banding baseline: semua angka sama dengan baseline")
        else:
            for r in berubah.itertuples():
                log.warning(f"  Baseline {r.status_banding}: {r.site} {r.kolom} "
                            f"{getattr(r, 'baseline', '')} → {getattr(r, 'sekarang', '')}")

    gpkg_hasil = [folder_out / f"{n}_kepatuhan_{tanggal}.gpkg" for n in catatan_site
                  if catatan_site[n]["status"] == "BERHASIL"]
    belum = tulis_kamus_data(gpkg_hasil, folder_docs)
    if belum:
        log.error(f"Kolom belum terdokumentasi di kamus data: {belum}")

    root = Path(cfg.get("_root", Path.cwd()))
    selesai = datetime.now()
    manifest = {
        "run_id": run_id,
        "waktu_mulai": mulai.isoformat(timespec="seconds"),
        "waktu_selesai": selesai.isoformat(timespec="seconds"),
        "durasi_detik": round((selesai - mulai).total_seconds(), 2),
        "versi_workflow": __version__,
        "git_commit": _git_commit(root),
        "git_kode_bersih": _git_kode_bersih(root),
        "sidik_jari_kode": {f: sidik_jari(root / f) for f in ("workflow.py", "validasi.py", "run_pipeline.py")
                            if (root / f).exists()},
        "lingkungan": versi_lingkungan(),
        "config": {"path": Path(cfg.get("_config_path", "config.json")).name,
                   "sha256": sidik_jari_config(cfg),
                   "parameter": cfg["parameter"], "layer": cfg["layer"], "kolom_id": cfg["kolom_id"]},
        "satuan": {"luas": "hektar (1 ha = 10.000 m2)", "persen": "0-100",
                   "crs_hitung": "UTM per site (lihat sites.*.epsg_utm)"},
        "sites_dijalankan": list(dipilih),
        "sites": catatan_site,
        "rekap": f_ringkasan.relative_to(root).as_posix() if f_ringkasan.is_relative_to(root) else str(f_ringkasan),
        "laporan_validasi_input": f_temuan.name,
        "log": f"run_{run_id}.log",
        "kamus_data": "docs/kamus_data.md",
        "kolom_belum_terdokumentasi": belum,
    }
    f_manifest = tulis_manifest(manifest, folder_docs, run_id)
    log.info(f"Manifest: {f_manifest.name}")
    log.info(f"Batch selesai: {len(semua)} site berhasil, {len(gagal)} gagal")
    return {"ringkasan": ringkasan, "gagal": gagal, "temuan": pd.DataFrame(temuan_semua, columns=kol_temuan),
            "banding_baseline": banding, "manifest": manifest, "kolom_belum_terdokumentasi": belum}


def peta_status(path_gpkg: str | Path, path_input: str | Path, cfg: dict, ax=None):
    """Peta status kepatuhan satu site (blok berwarna status + lindung + sempadan sungai).

    Args:
        path_gpkg: GeoPackage hasil site.
        path_input: GeoPackage input site.
        cfg: Config (untuk nama layer dan lebar sempadan).
        ax: Axes matplotlib opsional.

    Returns:
        Axes matplotlib.
    """
    import matplotlib.pyplot as plt
    warna = {"PATUH": "#2e7d32", "PERLU REVIEW": "#f9a825", "TIDAK PATUH": "#c62828"}
    hasil = gpd.read_file(path_gpkg)
    data = {k: gpd.read_file(path_input, layer=v).to_crs(hasil.crs) for k, v in cfg["layer"].items()}
    if ax is None:
        _, ax = plt.subplots(figsize=(7, 7))
    hasil.plot(ax=ax, color=hasil["status"].map(warna), edgecolor="white", alpha=0.85)
    data["lindung"].boundary.plot(ax=ax, color="darkgreen", linewidth=2, label="kawasan lindung")
    data["sungai"].buffer(cfg["parameter"]["sempadan_sungai_m"]).plot(ax=ax, color="#4fc3f7", alpha=0.5)
    data["sungai"].plot(ax=ax, color="#0277bd", linewidth=1.5, label="sungai")
    for _, r in hasil.iterrows():
        c = r.geometry.centroid
        ax.annotate(r[cfg["kolom_id"]], (c.x, c.y), ha="center", fontsize=8)
    ax.set_title(f"{hasil['site'].iloc[0]}: status kepatuhan per blok (data demo)")
    ax.legend(loc="lower left")
    ax.set_axis_off()
    return ax
