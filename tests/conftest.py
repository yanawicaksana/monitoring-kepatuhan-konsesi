"""Membuat modul di folder project bisa di-import dari tests/."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
