"""CLI pipeline Monitoring Kepatuhan Konsesi.

Contoh:
    python run_pipeline.py                         # semua site
    python run_pipeline.py --site wkp_lahendong    # satu site (boleh diulang)
    python run_pipeline.py --buat-data-demo        # buat ulang data demo dulu
    python run_pipeline.py --perbarui-baseline     # jadikan hasil run ini baseline baru

Exit code:
    0  semua site berhasil
    1  minimal satu site gagal (lihat logs/ dan output/ringkasan_*.csv),
       atau ada kolom output yang belum ada di kamus data
    2  config tidak valid / nama site tidak dikenal / config tidak ditemukan
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
sys.path.insert(0, str(FOLDER))

import workflow as wf  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    """Titik masuk CLI.

    Args:
        argv: Argumen baris perintah (default ``sys.argv[1:]``).

    Returns:
        Exit code (0, 1, atau 2; lihat docstring modul).
    """
    ap = argparse.ArgumentParser(description="Pipeline Monitoring Kepatuhan Konsesi "
                                             f"(workflow v{wf.__version__})")
    ap.add_argument("--config", default=str(FOLDER / "config.json"), help="path config.json")
    ap.add_argument("--site", action="append", help="nama site; ulangi untuk beberapa site")
    ap.add_argument("--buat-data-demo", action="store_true", help="buat ulang data demo sintetis")
    ap.add_argument("--perbarui-baseline", action="store_true", help="timpa docs/baseline_rekap.csv")
    a = ap.parse_args(argv)

    try:
        cfg = wf.muat_config(a.config)
        wf.validasi_config(cfg)
        if a.buat_data_demo:
            for i, (nama, site) in enumerate(cfg["sites"].items()):
                if not a.site or nama in a.site:
                    wf.buat_data_demo(nama, site, wf.path_proyek(cfg, site["path"]), seed=i)
                    print(f"data demo dibuat: {site['path']}")
        hasil = wf.jalankan_semua(cfg, sites=a.site, perbarui_baseline=a.perbarui_baseline)
    except (ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    print("\nRingkasan:")
    print(hasil["ringkasan"].to_string())
    if hasil["gagal"] or hasil["kolom_belum_terdokumentasi"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
