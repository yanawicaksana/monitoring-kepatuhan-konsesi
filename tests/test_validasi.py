"""Unit test kontrak, gerbang input, validasi output, dan baseline (validasi.py)."""
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Polygon, box

import validasi as v
import workflow as wf
from validasi import GagalSite

PARAM = {"ambang_overlap_pct": 5.0, "ambang_sempadan_pct": 2.0, "luas_blok_minimum_ha": 0.01,
         "jarak_maks_dari_pusat_km": 50, "toleransi_baseline_pct": 1.0}
CFG = {"kolom_id": "id_blok", "parameter": PARAM}
SITE = {"epsg_utm": 32651, "pusat_lonlat": [124.83, 1.27]}


@pytest.fixture
def data_baik():
    """Tiga layer kecil di sekitar Lahendong, EPSG:4326, semuanya lolos kontrak."""
    x, y = 124.83, 1.27
    d = 0.009  # ±1 km
    blok = gpd.GeoDataFrame({"id_blok": ["A", "B"]},
                            geometry=[box(x, y, x + d, y + d), box(x + d, y, x + 2 * d, y + d)], crs=4326)
    lindung = gpd.GeoDataFrame({"nama": ["L"]}, geometry=[box(x + 2 * d, y, x + 3 * d, y + d)], crs=4326)
    sungai = gpd.GeoDataFrame({"nama": ["S"]}, geometry=[LineString([(x, y), (x + 2 * d, y + d)])], crs=4326)
    return {"blok": blok, "lindung": lindung, "sungai": sungai}


def gerbang(data):
    return v.gerbang_input(data, CFG, SITE, "uji")


def test_data_baik_lolos_tanpa_temuan(data_baik):
    assert gerbang(data_baik) == []


def test_kolom_wajib_hilang_ditolak_dengan_nama_layer_dan_aturan(data_baik):
    """Skenario vendor: kolom id_blok diganti nama → ERROR BLK-04 yang menyebut layer."""
    data_baik["blok"] = data_baik["blok"].rename(columns={"id_blok": "kode_blok"})
    with pytest.raises(GagalSite, match=r"layer 'blok' melanggar BLK-04.*id_blok"):
        gerbang(data_baik)


def test_koordinat_tertukar_ditolak(data_baik):
    """Skenario vendor: x dan y tertukar di layer sungai → ERROR SNG-04."""
    data_baik["sungai"]["geometry"] = data_baik["sungai"].geometry.apply(
        lambda g: affine_transform(g, [0, 1, 1, 0, 0, 0]))
    with pytest.raises(GagalSite, match="SNG-04"):
        gerbang(data_baik)


def test_id_duplikat_ditolak(data_baik):
    data_baik["blok"]["id_blok"] = ["A", "A"]
    with pytest.raises(GagalSite, match="BLK-05"):
        gerbang(data_baik)


def test_sungai_berupa_poligon_ditolak(data_baik):
    data_baik["sungai"] = data_baik["lindung"].copy()
    with pytest.raises(GagalSite, match="SNG-03"):
        gerbang(data_baik)


def test_layer_jauh_dari_pusat_site_ditolak(data_baik):
    """Data site lain (geser 5° ≈ 550 km) → ERROR BLK-08."""
    data_baik["blok"]["geometry"] = data_baik["blok"].translate(5, 0)
    with pytest.raises(GagalSite, match="BLK-08"):
        gerbang(data_baik)


def test_sungai_hilang_hanya_warning(data_baik):
    data_baik["sungai"] = None
    temuan = gerbang(data_baik)
    assert [(t["aturan"], t["level"]) for t in temuan] == [("SNG-01", "WARNING")]


def test_geometri_invalid_hanya_warning(data_baik):
    x, y, d = 124.83, 1.27, 0.009
    bowtie = Polygon([(x, y), (x + d, y + d), (x + d, y), (x, y + d)])
    data_baik["blok"].loc[0, "geometry"] = bowtie
    aturan = {t["aturan"] for t in gerbang(data_baik)}
    assert "BLK-10" in aturan and all(t["level"] == "WARNING" for t in gerbang(data_baik))


def test_gerbang_tetap_menyimpan_temuan_saat_menolak(data_baik):
    data_baik["blok"] = data_baik["blok"].set_crs(None, allow_override=True)
    with pytest.raises(GagalSite) as e:
        gerbang(data_baik)
    assert any(t["aturan"] == "BLK-02" for t in e.value.temuan)


def test_setiap_aturan_kontrak_punya_level_alasan_dan_cek():
    for layer, daftar in v.KONTRAK.items():
        for a in daftar:
            assert a["level"] in (v.ERROR, v.WARNING), a["id"]
            assert a["alasan"].strip(), a["id"]
            assert a["cek"] in v.CEK, a["id"]
    ids = [a["id"] for d in v.KONTRAK.values() for a in d]
    assert len(ids) == len(set(ids))


# --------------------------------------------------------------- output
def hasil_baik():
    df = gpd.GeoDataFrame({
        "site": ["s"] * 3, "id_blok": ["A", "B", "C"],
        "luas_ha": [1.0, 1.0, 1.0], "overlap_ha": [0.0, 0.1, 0.0], "overlap_pct": [0.0, 10.0, 0.0],
        "sempadan_ha": [0.0, 0.0, 0.03], "sempadan_pct": [0.0, 0.0, 3.0],
    }, geometry=[box(0, 0, 100, 100)] * 3, crs=32651)
    df["status"] = df.apply(wf.tentukan_status, axis=1, p=PARAM)
    return df


def test_validasi_output_lolos():
    v.validasi_output(hasil_baik(), 3, PARAM)


def test_validasi_output_tangkap_sempadan_lebih_besar_dari_blok():
    h = hasil_baik()
    h.loc[0, ["sempadan_ha", "sempadan_pct"]] = [1.5, 150.0]
    with pytest.raises(GagalSite, match="sempadan_ha > luas_ha"):
        v.validasi_output(h, 3, PARAM)


def test_validasi_output_tangkap_status_tidak_konsisten():
    h = hasil_baik()
    h.loc[2, "status"] = "PATUH"   # sempadan 3 % > 2 % tapi dibilang PATUH
    with pytest.raises(GagalSite, match="ambang sempadan"):
        v.validasi_output(h, 3, PARAM)


def test_validasi_output_tangkap_nan_padahal_sungai_ada():
    h = hasil_baik()
    h.loc[0, ["sempadan_ha", "sempadan_pct"]] = [np.nan, np.nan]
    with pytest.raises(GagalSite, match="NaN padahal"):
        v.validasi_output(h, 3, PARAM, sungai_tersedia=True)


def test_validasi_output_tangkap_jumlah_blok_berubah():
    with pytest.raises(GagalSite, match="jumlah blok"):
        v.validasi_output(hasil_baik(), 4, PARAM)


# ------------------------------------------------------------- baseline
def test_bandingkan_baseline():
    base = pd.DataFrame({"PATUH": [5, 3], "total_overlap_ha": [10.0, 20.0]}, index=["a", "b"])
    kini = pd.DataFrame({"PATUH": [5, 2], "total_overlap_ha": [10.05, 20.0]}, index=["a", "b"])
    b = v.bandingkan_baseline(kini, base, toleransi_pct=1.0).set_index(["site", "kolom"])
    assert b.loc[("a", "total_overlap_ha"), "status_banding"] == "SAMA"     # 0,5 % ≤ 1 %
    assert b.loc[("b", "PATUH"), "status_banding"] == "BERUBAH"
