#!/usr/bin/env bash
# Links this folder into Claude Code's global skills, so it works in every project and updates with git pull.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
dest="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/timeline-travel-video"
mkdir -p "$(dirname "$dest")"
if [ -e "$dest" ] && [ ! -L "$dest" ]; then
  echo "$dest already exists and is not a link. Move it away first." >&2; exit 1
fi
ln -sfn "$src" "$dest"
echo "Installed: $dest -> $src"
