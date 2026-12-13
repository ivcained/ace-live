#!/bin/sh
# ACE Live: start the music engine, wait for the models, then serve the app.
set -eu
cd "$(dirname "$0")"

ACE=http://127.0.0.1:23765

if ! curl -sf --max-time 2 "$ACE/api/info" >/dev/null 2>&1; then
  echo "starting acemusic service..."
  # AUTO_CONFIG=0 keeps the engine unstaged. The auto choice assumes the full
  # diffusion recipe; at the step count this app uses, the stages fit together
  # and streaming overlap halves the wait for first audio.
  ACEMUSIC_AUTO_CONFIG=0 "$HOME/.local/bin/acemusic" service start >/tmp/acemusic-service.log 2>&1 &
fi

printf 'loading models'
until curl -sf --max-time 2 "$ACE/api/info" 2>/dev/null | grep -q '"readiness" *: *"ready"'; do
  printf '.'
  sleep 2
done
echo " ready"

echo "app on http://127.0.0.1:7777"
exec ./.venv/bin/python server/main.py
