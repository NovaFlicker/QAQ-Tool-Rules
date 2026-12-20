#!/usr/bin/env bash
# Regenerate six-client outputs from the seed and commit them to main.
# Run from the generator checkout. Usage:
#   publish_outputs.sh <main-checkout-dir> [seed-path] [--dry-run]
# Idempotent: if generated outputs match main, nothing is committed.
# Validation failure aborts before any commit (old outputs stay).
set -euo pipefail

MAIN_DIR="${1:?main checkout dir required}"
SEED="${2:-data/seed.json}"
DRY_RUN="${3:-}"
BASE_URL="https://raw.githubusercontent.com/NovaFlicker/QAQ-Tool-Rules/main"

rm -rf dist
python3 generator.py --input "$SEED" --out dist --base-url "$BASE_URL"
if [ -f "$MAIN_DIR/manifest.json" ]; then
  python3 validate_dist.py dist --prev "$MAIN_DIR/manifest.json"
else
  python3 validate_dist.py dist
fi

# Replace generated trees only; keep main-only files (.github,
# HOSTING.md, LICENSE, .gitignore) untouched.
for d in Mihomo QuantumultX Surge Loon Shadowrocket SingBox snippets; do
  rm -rf "$MAIN_DIR/$d"
  cp -r "dist/$d" "$MAIN_DIR/$d"
done
cp dist/README.md dist/manifest.json "$MAIN_DIR/"

cd "$MAIN_DIR"
git add -A
if git diff --cached --quiet; then
  echo "outputs unchanged; nothing to commit"
  exit 0
fi
git diff --cached --stat | tail -1
if [ "$DRY_RUN" = "--dry-run" ]; then
  echo "dry-run: outputs not committed"
  git reset -q
  exit 0
fi
git -c user.name="github-actions[bot]" \
    -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
    commit -q -m "Regenerate rule outputs from seed"
git push origin HEAD:main
echo "outputs committed to main"
