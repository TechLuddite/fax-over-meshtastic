#!/usr/bin/env bash
# Prototype step 1 test: Asterisk receives a real T.30 fax into a TIFF.
#
# Runs inside the fax-dev VM after setup/asterisk.sh (vm/test-fax.sh does
# both). It starts a private Asterisk instance as the current user with the
# config from asterisk/ and a spool under a temp directory. A second PJSIP
# endpoint, defined only here, stands in for the fax machine: it calls the
# gateway's ten-digit number over loopback SIP and runs SendFAX with a
# two-page TIFF from faxmesh.render. The fax travels as G.711 audio. The test
# passes when the spool holds one Group 3 or Group 4 TIFF with two pages.
set -euo pipefail

DIAL=2712847316          # node !a1b2c3d4 as ten decimal digits
PAGES=2
TIMEOUT=300              # seconds for the whole fax call
UV=${UV:-$HOME/.local/bin/uv}

repo=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$repo/.pytest_tmp"
work=$(mktemp -d "$repo/.pytest_tmp/fax.XXXXXX")
ast() { /usr/sbin/asterisk -C "$work/etc/asterisk.conf" "$@"; }
cleanup() {
  ast -rx 'core stop now' >/dev/null 2>&1 || true
  [ -n "${KEEP:-}" ] || rm -rf "$work"
}
trap cleanup EXIT

mkdir -p "$work"/{etc,run,log,lib,spool/fax}
cp "$repo"/asterisk/*.conf "$work/etc/"

cat > "$work/etc/asterisk.conf" <<EOF
[directories]
astetcdir => $work/etc
astmoddir => /usr/lib/asterisk/modules
astvarlibdir => $work/lib
astdbdir => $work/lib
astkeydir => $work/lib
astdatadir => /var/lib/asterisk
astspooldir => $work/spool
astrundir => $work/run
astlogdir => $work/log
EOF

cat > "$work/etc/logger.conf" <<EOF
[logfiles]
messages => notice,warning,error,verbose(3)
EOF

# The simulated fax machine. Its contact is the gateway's own SIP port, so a
# call to this endpoint arrives back from 127.0.0.1 and is matched to the
# fax-machine endpoint in asterisk/pjsip.conf.
cat >> "$work/etc/pjsip.conf" <<EOF

[sim-fax-machine]
type = endpoint
aors = sim-fax-machine
disallow = all
allow = ulaw

[sim-fax-machine]
type = aor
contact = sip:127.0.0.1:5060
EOF

cd "$repo"
PYTHONPATH=src "$UV" run --locked python - "$work/send.tif" "$PAGES" <<'EOF'
import sys
from datetime import datetime, timezone
from pathlib import Path
from faxmesh.render import PageHeader, render

header = PageHeader(sender_name="Ridge", sender_id="!a1b2c3d4",
                    received=datetime(2026, 11, 8, 14, 5, tzinfo=timezone.utc),
                    msg_id="abc123")
pages = render("STEP 1 FAX RECEIVE TEST\n" + "line\n" * 60, header, Path(sys.argv[1]))
assert pages == int(sys.argv[2]), pages
EOF

ast >/dev/null
for _ in $(seq 50); do
  ast -rx 'core waitfullybooted' >/dev/null 2>&1 && break
  sleep 0.2
done
for module in chan_pjsip res_pjsip_endpoint_identifier_ip res_fax_spandsp; do
  ast -rx "module show like $module" | grep -q 'Running' \
    || { echo "FAIL: $module is not loaded"; cat "$work/log/messages"; exit 1; }
done

ast -rx "channel originate PJSIP/$DIAL@sim-fax-machine application SendFAX $work/send.tif"

deadline=$((SECONDS + TIMEOUT))
seen_call=
while [ "$SECONDS" -lt "$deadline" ]; do
  calls=$(ast -rx 'core show channels count' | awk '/active channel/ {print $1}')
  [ "${calls:-0}" -gt 0 ] && seen_call=1
  [ -n "$seen_call" ] && [ "${calls:-0}" -eq 0 ] && break
  [ -z "$seen_call" ] && [ "$SECONDS" -gt $((deadline - TIMEOUT + 10)) ] && break
  sleep 1
done

grep -E 'fax receive:' "$work/log/messages" || true
if [ -z "$seen_call" ] || [ "${calls:-0}" -ne 0 ]; then
  echo "FAIL: the fax call did not start or did not end within ${TIMEOUT}s"
  tail -n 40 "$work/log/messages"
  exit 1
fi

PYTHONPATH=src "$UV" run --locked python - "$work/spool/fax" "$DIAL" "$PAGES" <<'EOF' \
  || { tail -n 40 "$work/log/messages"; exit 1; }
import sys
from pathlib import Path
from PIL import Image

spool, dial, pages = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
files = sorted(spool.glob("*.tif"))
assert len(files) == 1, f"FAIL: expected one TIFF in the spool, found {len(files)}"
path = files[0]
assert path.name.startswith(dial + "-"), f"FAIL: unexpected file name {path.name}"
size = path.stat().st_size
assert size > 0, "FAIL: the TIFF is empty"
with Image.open(path) as img:
    compression = img.info.get("compression")
    assert compression in ("group3", "group4"), f"FAIL: compression is {compression}"
    assert img.mode == "1", f"FAIL: mode is {img.mode}"
    assert img.n_frames == pages, f"FAIL: {img.n_frames} pages, expected {pages}"
    print(f"PASS: received {path.name}: {size} bytes, {compression}, "
          f"{img.n_frames} pages, {img.size[0]}x{img.size[1]}")
EOF
