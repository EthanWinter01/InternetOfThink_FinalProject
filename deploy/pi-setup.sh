#!/usr/bin/env bash
#
# Book Check-In — one-time setup, run ON THE RASPBERRY PI.
#
# What it does
#   * makes the Pi run straight out of a git checkout, so updating later is
#     just:  bash ~/InternetOfThink_FinalProject/deploy/pi-update.sh
#   * creates the Python environment and installs requirements.txt
#   * installs two systemd services — the gateway (camera, sensors, scans,
#     the :8000 stream and scan button) and the ingest worker — that start
#     on boot and restart if they crash
#
# First time, on the Pi (the repo is public, no login needed):
#   git clone https://github.com/EthanWinter01/InternetOfThink_FinalProject.git ~/InternetOfThink_FinalProject
#   bash ~/InternetOfThink_FinalProject/deploy/pi-setup.sh
#
# Safe to re-run. It never deletes anything: the old scp'd copy in
# ~/book-checkin/ is left alone (only its .env is copied, once, if the new
# checkout has none). Needs sudo for the systemd part and will ask for the
# Pi user's password.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="${REPO_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
APP_DIR="$REPO_DIR/code/raspberry"
OLD_APP_DIR="${OLD_APP_DIR:-$HOME/book-checkin/raspberry}"
RUN_USER="${RUN_USER:-$(id -un)}"
SERVICES=(book-checkin-gateway book-checkin-ingest)

say()  { printf '\n==> %s\n' "$*"; }
warn() { printf '!!  %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# A systemd unit. $1 = description, $2 = the script to run.
render_unit() {
  cat <<UNIT
[Unit]
Description=$1
After=network-online.target mosquitto.service
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python $2
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
}

main() {
  [ "$(id -u)" -ne 0 ] || die "run this as your normal user, not root — it calls sudo itself where needed"
  [ -f "$APP_DIR/gateway_app.py" ] || die "can't find $APP_DIR/gateway_app.py — run this from a clone of the repo"
  command -v python3 >/dev/null || die "python3 is missing"

  say "1/6  Git checkout"
  git -C "$REPO_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
    || die "$REPO_DIR is not a git checkout — clone the repo instead of copying files"
  git -C "$REPO_DIR" --no-pager log --oneline -1
  git -C "$REPO_DIR" remote -v | head -1

  say "2/6  Secrets (.env)"
  if [ -f "$APP_DIR/.env" ]; then
    echo "keeping the existing $APP_DIR/.env"
  elif [ -f "$OLD_APP_DIR/.env" ]; then
    cp "$OLD_APP_DIR/.env" "$APP_DIR/.env"
    echo "copied your existing .env from $OLD_APP_DIR"
  else
    cp "$APP_DIR/.env.example" "$APP_DIR/.env"
    warn "created .env from the example — fill in ANTHROPIC_API_KEY, SUPABASE_URL and"
    warn "SUPABASE_SERVICE_KEY (nano $APP_DIR/.env), then: sudo systemctl restart ${SERVICES[*]}"
  fi
  chmod 600 "$APP_DIR/.env"   # holds the Claude key and the Supabase service-role key

  say "3/6  Python environment"
  python3 -c 'import picamera2' 2>/dev/null \
    || die "picamera2 isn't installed system-wide: sudo apt install -y python3-picamera2 python3-libcamera"
  # --system-site-packages is what lets the venv see apt's picamera2.
  [ -d "$APP_DIR/.venv" ] || python3 -m venv --system-site-packages "$APP_DIR/.venv"
  "$APP_DIR/.venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

  say "4/6  Smoke test"
  ( cd "$APP_DIR" && .venv/bin/python -c "
import cv2, picamera2, gateway_app, ingest_worker
print('imports ok · opencv', cv2.__version__, '· ArUco QR retry available:', hasattr(cv2, 'QRCodeDetectorAruco'))
" ) || die "the code doesn't import — see the error above"

  say "5/6  systemd services"
  if ss -ltn 'sport = :8000' 2>/dev/null | grep -q LISTEN && ! systemctl is-active --quiet book-checkin-gateway; then
    warn "something else is already listening on port 8000 (an old gateway_app.py started by hand?):"
    ss -ltnp 'sport = :8000' || true
    die "stop it (Ctrl+C in its terminal, or: pkill -f gateway_app.py) and re-run this script"
  fi
  systemctl is-enabled --quiet mosquitto 2>/dev/null \
    || warn "mosquitto isn't enabled at boot — the broker must run for anything to work (sudo systemctl enable --now mosquitto)"
  render_unit "Book Check-In gateway (camera, sensors, scans)" gateway_app.py \
    | sudo tee /etc/systemd/system/book-checkin-gateway.service >/dev/null
  render_unit "Book Check-In ingest worker (MQTT to InfluxDB)" ingest_worker.py \
    | sudo tee /etc/systemd/system/book-checkin-ingest.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable "${SERVICES[@]}" >/dev/null 2>&1
  sudo systemctl restart "${SERVICES[@]}"

  say "6/6  Waiting for them to come up (the camera takes a few seconds)"
  for _ in $(seq 1 15); do
    curl -fsS --max-time 2 http://127.0.0.1:8000/health >/dev/null 2>&1 && break
    sleep 2
  done
  for s in "${SERVICES[@]}"; do
    if systemctl is-active --quiet "$s"; then
      echo "  running   $s"
    else
      warn "NOT running: $s — last log lines:"
      journalctl -u "$s" -n 25 --no-pager || true
    fi
  done
  if curl -fsS --max-time 3 http://127.0.0.1:8000/health; then
    echo
    echo "  gateway answers on :8000"
  else
    warn "gateway isn't answering on :8000 — journalctl -u book-checkin-gateway -n 50 --no-pager"
  fi

  cat <<DONE

Done. From now on:
  update the Pi      bash $REPO_DIR/deploy/pi-update.sh
  watch the gateway  journalctl -u book-checkin-gateway -f
  restart            sudo systemctl restart ${SERVICES[*]}
DONE
}

# Run only when executed, not when sourced (lets render_unit be tested alone).
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
