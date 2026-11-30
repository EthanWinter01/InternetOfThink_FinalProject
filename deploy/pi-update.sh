#!/usr/bin/env bash
#
# Update the Raspberry Pi to the latest code on GitHub and restart the
# services. Run ON THE PI (after deploy/pi-setup.sh has been run once):
#
#   bash ~/InternetOfThink_FinalProject/deploy/pi-update.sh
#
# Set FORCE=1 to restart the services even when nothing new was pulled.
# Your .env and .venv are gitignored, so a pull never touches them. If the
# pull refuses because you edited a tracked file on the Pi, see
# `git status` — `git stash` sets your edit aside.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="${REPO_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
APP_DIR="$REPO_DIR/code/raspberry"
SERVICES=(book-checkin-gateway book-checkin-ingest)

cd "$REPO_DIR"
before="$(git rev-parse HEAD)"
git pull --ff-only
after="$(git rev-parse HEAD)"

if [ "$before" = "$after" ]; then
  echo "Already up to date at $(git --no-pager log --oneline -1)"
else
  echo "Updated:"
  git --no-pager log --oneline "$before..$after"
  if ! git diff --quiet "$before" "$after" -- code/raspberry/requirements.txt; then
    echo "requirements.txt changed — installing"
    "$APP_DIR/.venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"
  fi
fi

if [ "$before" != "$after" ] || [ "${FORCE:-0}" = "1" ]; then
  sudo systemctl restart "${SERVICES[@]}"
  sleep 5
  for s in "${SERVICES[@]}"; do
    if systemctl is-active --quiet "$s"; then echo "  running   $s"
    else echo "  NOT running: $s — journalctl -u $s -n 50 --no-pager"; fi
  done
fi
