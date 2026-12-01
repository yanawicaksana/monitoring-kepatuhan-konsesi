"""Unit test langkah analisis (workflow.py). Semua jawaban bisa dihitung di kepala.

Pola: 1) siapkan data kecil, 2) jalankan function, 3) bandingkan dengan jawaban pasti.
CRS uji EPSG:32651 (UTM 51N, meter), sama dengan WKP Lahendong.
"""
import math

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, box

import workflow as wf
from validasi import GagalSite

CRS = "EPSG:32651"
P = {"ambang_overlap_pct": 5.0, "ambang_sempadan_pct": 2.0}


def blok_gdf(*kotak, ids=None):
    """Blok uji dari daftar (minx, miny, maxx, maxy) dalam meter."""
    ids = ids or [chr(65 + i) for i in range(len(kotak))]
    return gpd.GeoDataFrame({"id_blok": ids}, geometry=[box(*k) for k in kotak], crs=CRS)


def sungai_gdf(*garis):
    return gpd.GeoDataFrame({"nama": ["s"] * len(garis)}, geometry=[LineString(g) for g in garis], crs=CRS)


# ---------------------------------------------------------------- konversi ha
def test_blok_100x100_m_adalah_1_ha():
    """100 m × 100 m = 10.000 m² = 1 ha. Test ini gagal bila pembagi hektar diubah."""
    hasil = wf.overlay_luas(blok_gdf((0, 0, 100, 100)), box(1000, 1000, 1001, 1001))
    assert hasil.loc[0, "luas_ha"] == pytest.approx(1.0)
    assert hasil.loc[0, "overlap_ha"] == pytest.approx(0.0)


# ---------------------------------------------------- luas_irisan_per_blok
def test_blok_masuk_zona_sungai_menempel():
    """Sungai lurus 1 km, buffer 30 m; blok 100×100 menempel → 100 × 30 = 3.000 m² = 0,3 ha."""
    zona = gpd.GeoDataFrame(geometry=sungai_gdf([(0, 0), (1000, 0)]).buffer(30), crs=CRS)
    hasil = wf.luas_irisan_per_blok(blok_gdf((400, 0, 500, 100)), zona, "luas_zona_ha")
    assert hasil.loc[0, "luas_zona_ha"] == pytest.approx(0.3)


def test_luas_irisan_zona_kosong_hasilnya_nol():
    """Kasus tepi: zona kosong (GeoDataFrame 0 baris) → 0 ha, bukan error / NaN."""
    zona = gpd.GeoDataFrame(geometry=[], crs=CRS)
    hasil = wf.luas_irisan_per_blok(blok_gdf((0, 0, 100, 100)), zona, "x_ha")
    assert hasil.loc[0, "x_ha"] == 0.0


def test_luas_irisan_menolak_crs_berbeda():
    zona = gpd.GeoDataFrame(geometry=[box(0, 0, 1, 1)], crs="EPSG:4326")
    with pytest.raises(ValueError, match="CRS"):
        wf.luas_irisan_per_blok(blok_gdf((0, 0, 100, 100)), zona, "x_ha")


# --------------------------------------------- analisis_sempadan_sungai (BARU)
def test_sempadan_sungai_membelah_blok_di_tengah():
    """Blok 100×100 (1 ha), sungai vertikal di x=50, lebar sempadan 10 m tiap sisi
    → jalur 20 m × 100 m = 2.000 m² = 0,2 ha = 20 %. Sungai dibuat jauh lebih panjang
    dari blok supaya ujung buffer yang membulat tidak ikut terhitung."""
    hasil = wf.overlay_luas(blok_gdf((0, 0, 100, 100)), box(5000, 5000, 5001, 5001))
    hasil = wf.analisis_sempadan_sungai(hasil, sungai_gdf([(50, -500), (50, 600)]), 10)
    assert hasil.loc[0, "sempadan_ha"] == pytest.approx(0.2)
    assert hasil.loc[0, "sempadan_pct"] == pytest.approx(20.0)


def test_sempadan_dua_sungai_berpotongan_tidak_dihitung_ganda():
    """Kasus tepi: dua sungai bersilang di tengah blok, lebar 10 m.
    Jalur vertikal 20×100 + jalur horizontal 20×100 − silang 20×20 = 3.600 m² = 0,36 ha."""
    hasil = wf.overlay_luas(blok_gdf((0, 0, 100, 100)), box(5000, 5000, 5001, 5001))
    sungai = sungai_gdf([(50, -500), (50, 600)], [(-500, 50), (600, 50)])
    hasil = wf.analisis_sempadan_sungai(hasil, sungai, 10)
    assert hasil.loc[0, "sempadan_ha"] == pytest.approx(0.36)


def test_sempadan_tanpa_layer_sungai_diisi_nan():
    hasil = wf.overlay_luas(blok_gdf((0, 0, 100, 100)), box(5000, 5000, 5001, 5001))
    hasil = wf.analisis_sempadan_sungai(hasil, None, 50)
    assert math.isnan(hasil.loc[0, "sempadan_ha"]) and math.isnan(hasil.loc[0, "sempadan_pct"])
    assert wf.tentukan_status(hasil.iloc[0], P) == "PERLU REVIEW"


@pytest.mark.parametrize("lebar", [0, -10])
def test_sempadan_lebar_tidak_positif_ditolak(lebar):
    """Penolakan: lebar sempadan ≤ 0 harus menghentikan site, bukan menghasilkan 0 ha diam-diam."""
    hasil = wf.overlay_luas(blok_gdf((0, 0, 100, 100)), box(5000, 5000, 5001, 5001))
    with pytest.raises(GagalSite, match="sempadan_sungai_m"):
        wf.analisis_sempadan_sungai(hasil, sungai_gdf([(50, 0), (50, 100)]), lebar)


def test_buffer_lindung_jarak_nol_ditolak():
    lindung = gpd.GeoDataFrame(geometry=[box(0, 0, 10, 10)], crs=CRS)
    with pytest.raises(GagalSite, match="buffer_lindung_m"):
        wf.buffer_lindung(lindung, 0)


def test_blok_sliver_tidak_menghasilkan_persen_aneh():
    """Kasus tepi: blok sangat tipis (100 m × 0,01 m = 1 m²) seluruhnya dalam sempadan → 100 %, tidak > 100."""
    hasil = wf.overlay_luas(blok_gdf((0, 0, 100, 0.01)), box(5000, 5000, 5001, 5001))
    hasil = wf.analisis_sempadan_sungai(hasil, sungai_gdf([(-500, 0), (600, 0)]), 10)
    assert hasil.loc[0, "luas_ha"] == pytest.approx(0.0001)
    assert hasil.loc[0, "sempadan_pct"] == pytest.approx(100.0)


# ----------------------------------------------------------------- status
@pytest.mark.parametrize("ov, sp, harap", [
    (0.0, 0.0, "PATUH"),
    (3.0, 0.0, "PERLU REVIEW"),          # ada irisan lindung di bawah ambang 5 %
    (0.0, 1.5, "PERLU REVIEW"),          # ada irisan sempadan di bawah ambang 2 %
    (5.0, 2.0, "PERLU REVIEW"),          # tepat di ambang: belum melewati
    (5.1, 0.0, "TIDAK PATUH"),
    (0.0, 2.1, "TIDAK PATUH"),
    (0.0, np.nan, "PERLU REVIEW"),
    (10.0, np.nan, "TIDAK PATUH"),
])
def test_tentukan_status(ov, sp, harap):
    assert wf.tentukan_status({"overlap_pct": ov, "sempadan_pct": sp}, P) == harap
