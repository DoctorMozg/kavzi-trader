#!/usr/bin/env bash
# Rebuilds every KavziTrader logo SVG in ../ and copies the web ones into ui/web/public.
# The wordmark is outlined from Archivo in the SGON brand pack (SGON_BRAND, default ../sgon-brand next to the repo).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$here/../../.."
brand="${SGON_BRAND:-$repo/../sgon-brand}"
uv run --no-project -q --with fonttools --with brotli python "$here/build_logo.py" \
  "$here/.." "$brand/assets/fonts/archivo-latin-wdth-normal.woff2"
cp "$here/../kavzitrader-icon.svg" "$repo/ui/web/public/favicon.svg"
cp "$here/../kavzitrader-mark-enamel.svg" "$repo/ui/web/public/mark-enamel.svg"
cp "$here/../kavzitrader-mark-paper.svg" "$repo/assets/hero/src/kit/kavzitrader-mark-paper.svg"
echo "built logos in $here/.."
