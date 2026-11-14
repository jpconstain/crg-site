#!/bin/bash
# Push the public site to the mini and restart it. Its data and photos stay there.
set -e
cd "$(dirname "$0")"
rsync -az --delete \
  --exclude 'venv/' --exclude '__pycache__/' --exclude '*.pyc' \
  --exclude '/data/' --exclude 'site.db*' --exclude '/photos/' --exclude '.git/' \
  ./ mini:~/apps/crg-site/
ssh mini 'launchctl kickstart -k gui/$(id -u)/com.constain.crgsite 2>/dev/null || true
          sleep 3
          curl -s -o /dev/null -w "el sitio responde: %{http_code}\n" http://127.0.0.1:8031/healthz'
