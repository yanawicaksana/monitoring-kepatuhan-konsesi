"""Test integrasi: pipeline penuh di folder sementara, termasuk CLI dan dokumentasi otomatis."""
import json
import shutil
from pathlib import Path

import geopandas as gpd
import pytest

import run_pipeline
import workflow as wf

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def proyek(tmp_path):
    """Salinan config + data demo baru di folder sementara (tidak menyentuh output asli)."""
    shutil.copy(ROOT / "config.json", tmp_path / "config.json")
    cfg = wf.muat_config(tmp_path / "config.json")
    for i, (nama, site) in enumerate(cfg["sites"].items()):
        wf.buat_data_demo(nama, site, wf.path_proyek(cfg, site["path"]), seed=i)
    return tmp_path


def test_cli_semua_site_exit_0_dan_angka_sama_dengan_d1(proyek):
    assert run_pipeline.main(["--config", str(proyek / "config.json")]) == 0
    rekap = next((proyek / "output").glob("ringkasan_*.csv")).read_text()
    # angka D1 (notebook Day 1): sawit 5/0/4, nikel 3/1/5, lahendong 4/1/4
    assert "sawit_riau,5,0,4" in rekap and "nikel_sultra,3,1,5" in rekap and "wkp_lahendong,4,1,4" in rekap


def test_cli_satu_site(proyek):
    assert run_pipeline.main(["--config", str(proyek / "config.json"), "--site", "wkp_lahendong"]) == 0
    m = json.loads((proyek / "docs" / "manifest_terakhir.json").read_text())
    assert m["sites_dijalankan"] == ["wkp_lahendong"]


def test_cli_site_tidak_dikenal_exit_2(proyek):
    assert run_pipeline.main(["--config", str(proyek / "config.json"), "--site", "tidak_ada"]) == 2


def test_cli_satu_site_rusak_exit_1_site_lain_tetap_jalan(proyek):
    cfg = json.loads((proyek / "config.json").read_text())
    path = proyek / cfg["sites"]["sawit_riau"]["path"]
    blok = gpd.read_file(path, layer="blok").rename(columns={"id_blok": "kode"})
    blok.to_file(path, layer="blok", driver="GPKG")
    assert run_pipeline.main(["--config", str(proyek / "config.json")]) == 1
    m = json.loads((proyek / "docs" / "manifest_terakhir.json").read_text())
    assert m["sites"]["sawit_riau"]["status"] == "GAGAL" and "BLK-04" in m["sites"]["sawit_riau"]["alasan"]
    assert m["sites"]["wkp_lahendong"]["status"] == "BERHASIL"


def test_manifest_lengkap_dan_semua_kolom_terdokumentasi(proyek):
    run_pipeline.main(["--config", str(proyek / "config.json")])
    m = json.loads((proyek / "docs" / "manifest_terakhir.json").read_text())
    for k in ["waktu_mulai", "versi_workflow", "config", "sites", "lingkungan"]:
        assert k in m
    assert len(m["config"]["sha256"]) == 64
    for s in m["sites"].values():
        assert len(s["input"]["sha256"]) == 64
    assert m["kolom_belum_terdokumentasi"] == []
    for f in (proyek / "output").glob("*.gpkg"):
        for kol in gpd.read_file(f, rows=0).columns:
            assert kol in wf.KAMUS_DATA[wf.LAYER_OUTPUT], f"{kol} belum ada di kamus data"


def test_versi_dinaikkan_dari_d1():
    assert tuple(int(x) for x in wf.__version__.split(".")) > (1, 0, 0)
