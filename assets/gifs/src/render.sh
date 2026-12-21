#!/usr/bin/env bash
# Renders the README GIFs from the pages in this folder into ../<name>.gif (800x450, 12 fps).
# Needs ffkit from the mozg-video ffmpeg-render plugin (FFKIT, default: ffkit on PATH) and ffmpeg.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
ffkit="${FFKIT:-ffkit}"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
pages=("$@"); [ ${#pages[@]} -gt 0 ] || pages=(brain-spine scout-funnel spine-guards paper-quickstart event-stream)
for name in "${pages[@]}"; do
  "$ffkit" graphics render "$here/$name.html" --size 1600x900 --fps 24 --out "$tmp/$name.mov" >/dev/null
  # Flat brand colours need no dithering; a small palette keeps the files light.
  ffmpeg -v error -y -i "$tmp/$name.mov" -filter_complex \
    "fps=12,scale=800:450:flags=lanczos,split[a][b];[a]palettegen=max_colors=48:stats_mode=full[p];[b][p]paletteuse=dither=none" \
    -loop 0 "$here/../$name.gif"
  echo "rendered $name.gif ($(du -k "$here/../$name.gif" | cut -f1) KB)"
done
