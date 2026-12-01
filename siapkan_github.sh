#!/usr/bin/env bash
# Menyiapkan repository git + push ke GitHub dalam urutan yang benar:
#   1) commit kode   2) jalankan test + pipeline (manifest mencatat commit itu)   3) commit hasil   4) push
#
# Pemakaian (dari Git Bash / Terminal, di folder project):
#   bash siapkan_github.sh https://github.com/yanawicaksana/monitoring-kepatuhan-konsesi.git
# Tanpa URL: hanya membuat commit lokal, push bisa dilakukan belakangan.
set -euo pipefail
cd "$(dirname "$0")"

URL="${1:-}"
PY="${PYTHON:-python}"
command -v "$PY" >/dev/null 2>&1 || PY=python3

if ! git config user.name >/dev/null || ! git config user.email >/dev/null; then
  echo "Identitas git belum diatur. Jalankan dulu (pakai email akun GitHub-mu):"
  echo '  git config --global user.name  "Nama Kamu"'
  echo '  git config --global user.email "email@akun-github.com"'
  exit 1
fi

[ -d .git ] || git init -q -b main
git branch -M main

echo "== 1/4 commit kode =="
git add .
git commit -q -m "Mini Project Day 2: validation, documentation & reusability (workflow v2.0.0)" || echo "(tidak ada perubahan kode)"

echo "== 2/4 test + pipeline =="
"$PY" -m pytest -q
"$PY" run_pipeline.py
"$PY" -m pytest -v --color=no -p no:cacheprovider > tests/hasil_pytest.txt 2>&1

echo "== 3/4 commit hasil run =="
git add output logs docs tests/hasil_pytest.txt
git commit -q -m "Hasil run $(date +%Y-%m-%d): output, log, manifest, kamus data" || echo "(tidak ada hasil baru)"
git log --oneline -n 3

if [ -n "$URL" ]; then
  echo "== 4/4 push ke $URL =="
  git remote get-url origin >/dev/null 2>&1 && git remote set-url origin "$URL" || git remote add origin "$URL"
  git push -u origin main
  echo "Selesai. Buka tab Actions di GitHub untuk melihat CI."
else
  echo "== 4/4 dilewati: belum ada URL repo. Nanti jalankan:"
  echo "  git remote add origin https://github.com/yanawicaksana/monitoring-kepatuhan-konsesi.git && git push -u origin main"
fi
