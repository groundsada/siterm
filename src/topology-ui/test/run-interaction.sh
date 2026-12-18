#!/bin/bash
# Runs the viewer interaction checks in headless Chrome against one or more diagram JSON files.
#
# Usage: test/run-interaction.sh <diagram.json> [more.json ...]
# Needs a Chrome/Chromium binary and python3 for the static file server.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
BROWSER="$HERE/../browser"
UI="$(dirname "$HERE")"
CHROME="${CHROME:-$(command -v google-chrome || command -v chromium || command -v chromium-browser || echo "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")}"
PORT="${PORT:-8791}"

if [[ $# -eq 0 ]]; then
  echo "usage: $0 <diagram.json> [...]" >&2
  exit 2
fi
if [[ ! -x "$CHROME" ]]; then
  echo "chrome not found at $CHROME; set CHROME=/path/to/chrome" >&2
  exit 2
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"; kill "${SERVER_PID:-0}" 2>/dev/null || true' EXIT

cp "$UI/../html/assets/js/topology.bundle.js" "$UI/../html/assets/js/topology.bundle.css" "$WORK/"
mkdir -p "$WORK/assets/fonts"
cp "$UI/../html/assets/fonts/"*.woff2 "$WORK/assets/fonts/" 2>/dev/null || true
cp "$BROWSER/interaction.js" "$WORK/"
cat > "$WORK/page.html" <<'HTML'
<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="topology.bundle.css">
<style>body{padding:2rem;background:#f4f5f7;margin:0}.wrap{max-width:1440px;margin:0 auto}</style>
</head><body><div class="wrap"><div id="topo"></div></div>
<script src="topology.bundle.js"></script>
<script>fetch(new URLSearchParams(location.search).get('f')).then(r=>r.json()).then(d=>SiteRMTopology.render(document.getElementById('topo'),d))</script>
<script src="interaction.js"></script></body></html>
HTML

cd "$WORK"
python3 -m http.server "$PORT" >/dev/null 2>&1 &
SERVER_PID=$!
sleep 1

status=0
for diagram in "$@"; do
  name="$(basename "$diagram" .json)"
  cp "$diagram" "$WORK/$name.json"
  out="$("$CHROME" --headless=new --disable-gpu --no-sandbox --window-size=1600,1400 --virtual-time-budget=25000 \
    --dump-dom "http://127.0.0.1:$PORT/page.html?f=$name.json" 2>/dev/null |
    python3 -c "
import json, re, sys
html = sys.stdin.read()
match = re.search(r'<pre id=\"results\">(.*?)</pre>', html, re.S)
if not match:
    print('no results element')
    raise SystemExit(1)
data = json.loads(match.group(1))
for check in data['results']:
    print(('PASS' if check['ok'] else 'FAIL'), check['name'], check['detail'])
print(f\"{data['total'] - data['failed']}/{data['total']} passed\")
raise SystemExit(1 if data['failed'] else 0)
")" || status=1
  echo "== $name"
  echo "$out"
done
exit "$status"
