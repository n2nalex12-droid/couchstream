#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "=== Push CouchStream to GitHub ==="
if ! command -v git >/dev/null 2>&1; then
  echo "[ERROR] git is not installed."
  exit 1
fi

if [ ! -d ".git" ]; then
  git init
fi
# Ensure the default branch is always 'main' (fresh repos and legacy 'master' repos alike)
git branch -M main

git add .
git commit -m "Initial commit: CouchStream self-hosted 2-player cloud gaming" || true

if command -v gh >/dev/null 2>&1; then
  read -rp "Repo visibility (public/private) [private]: " VIS
  VIS="${VIS:-private}"
  gh repo create couchstream --"$VIS" --source=. --remote=origin --push
else
  read -rp "Paste your empty GitHub repo URL (e.g. https://github.com/user/couchstream.git): " REPO_URL
  git remote remove origin 2>/dev/null || true
  git remote add origin "$REPO_URL"
  git push -u origin main
fi
echo "[DONE] Pushed to GitHub!"
