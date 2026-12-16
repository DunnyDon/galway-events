#!/usr/bin/env bash
# Update the Pi to the latest main: run from cron just before the weekly briefing.
# Fast-forward only, so local edits or a diverged history fail loudly instead of merging.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"  # cron's PATH is minimal and uv installs here
git pull --ff-only
uv sync --frozen
