#!/usr/bin/env bash
# Prototype step 2 test: message text is rendered, queued as a call file,
# and faxed by Asterisk to a simulated fax machine.
#
# Runs inside the fax-dev VM after setup/asterisk.sh (vm/test-fax.sh does
# both). It starts two private Asterisk instances as the current user:
#
#   gateway  the config from asterisk/, SIP on port 5060, own spool
#   machine  a config written here, SIP on 127.0.0.1:5061. It stands in for
#            the fax machine and its ATA: it answers and runs ReceiveFAX.
#
# faxmesh.print_fax then queues a two-page message in the gateway's spool.
# The gateway's pbx_spool module reads the call file, calls the machine at
# the contact in asterisk/pjsip.conf and sends the TIFF with SendFAX as
# G.711 audio. The test passes when the gateway reports SUCCESS, the machine
# holds a two-page TIFF and the call file is gone from the gateway's spool.
set -euo pipefail

SENDER=2712847316        # node !a1b2c3d4 in decimal
PAGES=2
TIMEOUT=300              # seconds for the whole fax call
UV=${UV:-$HOME/.local/bin/uv}

repo=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$repo/.pytest_tmp"
work=$(mktemp -d "$repo/.pytest_tmp/faxprint.XXXXXX")
gw=$work/gateway
machine=$work/machine
ast() { local dir=$1; shift; /usr/sbin/asterisk -C "$dir/etc/asterisk.conf" "$@"; }
cleanup() {
  ast "$gw" -rx 'core stop now' >/dev/null 2>&1 || true
  ast "$machine" -rx 'core stop now' >/dev/null 2>&1 || true
  [ -n "${KEEP:-}" ] || rm -rf "$work"
}
trap cleanup EXIT
show_logs() {
  echo "--- gateway log"; tail -n 40 "$gw/log/messages" || true
  echo "--- machine log"; tail -n 40 "$machine/log/messages" || true
}

for dir in "$gw" "$machine"; do
  mkdir -p "$dir"/{etc,run,log,lib,spool/fax,spool/fax-out,spool/outgoing,spool/tmp}
  cat > "$dir/etc/asterisk.conf" <<EOF
[directories]
astetcdir => $dir/etc
astmoddir => /usr/lib/asterisk/modules
astvarlibdir => $dir/lib
astdbdir => $dir/lib
astkeydir => $dir/lib
astdatadir => /var/lib/asterisk
astspooldir => $dir/spool
astrundir => $dir/run
astlogdir => $dir/log
EOF
  cat > "$dir/etc/logger.conf" <<EOF
[logfiles]
messages => notice,warning,error,verbose(3)
EOF
done

cp "$repo"/asterisk/*.conf "$gw/etc/"

# The simulated fax machine. The gateway's call arrives from 127.0.0.1 and
# is matched to the [gateway] endpoint by source address.
cp "$repo/asterisk/modules.conf" "$machine/etc/"
cat > "$machine/etc/pjsip.conf" <<EOF
[transport-udp]
type = transport
protocol = udp
bind = 127.0.0.1:5061

[gateway]
type = endpoint
context = machine
disallow = all
allow = ulaw

[gateway-identify]
type = identify
endpoint = gateway
match = 127.0.0.1
EOF
cat > "$machine/etc/extensions.conf" <<'EOF'
[general]
static = yes
writeprotect = yes

[machine]
exten => fax,1,Answer()
 same => n,Set(FAXFILE=${ASTSPOOLDIR}/fax/received.tif)
 same => n,ReceiveFAX(${FAXFILE})
 same => n,Hangup()

exten => h,1,Verbose(0,machine receive: status=${FAXOPT(status)} pages=${FAXOPT(pages)} file=${FAXFILE} error=${FAXOPT(error)})
EOF
# Keep the two instances' RTP ports apart.
cat > "$machine/etc/rtp.conf" <<EOF
[general]
rtpstart = 32000
rtpend = 32100
EOF

for dir in "$machine" "$gw"; do
  ast "$dir" >/dev/null
  for _ in $(seq 50); do
    ast "$dir" -rx 'core waitfullybooted' >/dev/null 2>&1 && break
    sleep 0.2
  done
done
# Read the whole reply before matching. With pipefail, "grep -q" on a pipe
# can close it early and fail the pipeline.
loaded=$(ast "$gw" -rx 'module show')
for module in chan_pjsip res_fax_spandsp pbx_spool; do
  grep -Eq "^$module\.so .*Running" <<<"$loaded" \
    || { echo "FAIL: $module is not loaded in the gateway"; echo "$loaded"; show_logs; exit 1; }
done

cd "$repo"
queued=$({ echo "STEP 2 MESH TEXT TO FAX TEST"; for _ in $(seq 60); do echo line; done; } \
  | PYTHONPATH=src "$UV" run --locked python -m faxmesh.print_fax \
      --sender "$SENDER" --sender-name Ridge --spool "$gw/spool")
echo "$queued"
case $queued in
  *", $PAGES pages") ;;
  *) echo "FAIL: expected $PAGES rendered pages"; exit 1 ;;
esac

channels() { ast "$1" -rx 'core show channels count' | awk '/active channel/ {print $1}'; }
deadline=$((SECONDS + TIMEOUT))
seen_call=
while [ "$SECONDS" -lt "$deadline" ]; do
  calls=$(( $(channels "$gw") + $(channels "$machine") ))
  [ "$calls" -gt 0 ] && seen_call=1
  [ -n "$seen_call" ] && [ "$calls" -eq 0 ] && break
  [ -z "$seen_call" ] && [ "$SECONDS" -gt $((deadline - TIMEOUT + 15)) ] && break
  sleep 1
done

grep -E 'fax send:' "$gw/log/messages" || true
grep -E 'machine receive:' "$machine/log/messages" || true
if [ -z "$seen_call" ] || [ "$calls" -ne 0 ]; then
  echo "FAIL: the fax call did not start or did not end within ${TIMEOUT}s"
  show_logs
  exit 1
fi
grep -q 'fax send: status=SUCCESS' "$gw/log/messages" \
  || { echo "FAIL: the gateway did not report a successful send"; show_logs; exit 1; }

left=$(find "$gw/spool/outgoing" "$gw/spool/tmp" -type f | wc -l)
[ "$left" -eq 0 ] \
  || { echo "FAIL: $left file(s) left in the gateway's outgoing or tmp spool"; show_logs; exit 1; }
echo "PASS: the call file left $gw/spool/outgoing"

PYTHONPATH=src "$UV" run --locked python - "$machine/spool/fax/received.tif" "$PAGES" <<'EOF' \
  || { show_logs; exit 1; }
import sys
from pathlib import Path
from PIL import Image

path, pages = Path(sys.argv[1]), int(sys.argv[2])
assert path.exists(), f"FAIL: the machine received no TIFF at {path}"
size = path.stat().st_size
assert size > 0, "FAIL: the TIFF is empty"
with Image.open(path) as img:
    compression = img.info.get("compression")
    assert compression in ("group3", "group4"), f"FAIL: compression is {compression}"
    assert img.mode == "1", f"FAIL: mode is {img.mode}"
    assert img.n_frames == pages, f"FAIL: {img.n_frames} pages, expected {pages}"
    print(f"PASS: machine received {path.name}: {size} bytes, {compression}, "
          f"{img.n_frames} pages, {img.size[0]}x{img.size[1]}")
EOF
