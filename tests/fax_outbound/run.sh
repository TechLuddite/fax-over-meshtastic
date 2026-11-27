#!/usr/bin/env bash
# Prototype step 3 test: a received fax becomes mesh packets in an outbox.
#
# Runs inside the fax-dev VM after setup/asterisk.sh and setup/ocr.sh
# (vm/test-fax.sh does all of it). It starts a private Asterisk instance as
# the current user with the config from asterisk/, as tests/fax_receive/run.sh
# does. A second PJSIP endpoint, defined only here, stands in for the fax
# machine: it calls the gateway's ten-digit number over loopback SIP and sends
# a two-page TIFF of known text with SendFAX as G.711 audio.
#
# The test passes when:
#   1. the dial plan writes the marker file beside the received TIFF,
#   2. `python -m faxmesh.outbound <marker>` writes packet files to the outbox,
#   3. every packet is addressed to the dialled node and is at most 200 bytes,
#   4. the packets reassemble with faxmesh.framing to the text that was
#      drawn on the pages, after faxmesh.text.clean on both sides.
set -euo pipefail

DIAL=2712847316          # node !a1b2c3d4 as ten decimal digits
PAGES=2
TIMEOUT=300              # seconds for the whole fax call
UV=${UV:-$HOME/.local/bin/uv}

repo=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$repo/.pytest_tmp"
work=$(mktemp -d "$repo/.pytest_tmp/faxout.XXXXXX")
ast() { /usr/sbin/asterisk -C "$work/etc/asterisk.conf" "$@"; }
cleanup() {
  ast -rx 'core stop now' >/dev/null 2>&1 || true
  [ -n "${KEEP:-}" ] || rm -rf "$work"
}
trap cleanup EXIT

mkdir -p "$work"/{etc,run,log,lib,spool/fax,outbox,pages}
cp "$repo"/asterisk/*.conf "$work/etc/"

cat > "$work/etc/asterisk.conf" <<CONF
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
CONF

cat > "$work/etc/logger.conf" <<CONF
[logfiles]
messages => notice,warning,error,verbose(3)
CONF

# The simulated fax machine, as in tests/fax_receive/run.sh.
cat >> "$work/etc/pjsip.conf" <<CONF

[sim-fax-machine]
type = endpoint
aors = sim-fax-machine
disallow = all
allow = ulaw
CONF
cat >> "$work/etc/pjsip.conf" <<CONF

[sim-fax-machine]
type = aor
contact = sip:127.0.0.1:5060
CONF

# The text a sender typed, one file per page.
cat > "$work/pages/1.txt" <<'PAGE'
To: Harbour office
From: North Ridge station
Date: 27 November 2026

The supply boat leaves the east pier at 06:30 on Tuesday.
Please have 14 crates of water and 3 fuel drums ready by 06:00.

Radio check is on channel 7 at 18:45 each evening.
PAGE
cat > "$work/pages/2.txt" <<'PAGE'
Items still missing from the last delivery:

2 boxes of bandages (size 10 x 10 cm)
1 hand pump, model HP-250
40 metres of 12 mm rope

Reply by fax to 2712847316 or call the station.
End of message.
PAGE

# Draw the pages as a fine mode fax TIFF: the page format of faxmesh.render
# without its header, because a fax from a real machine has none.
cd "$repo"
PYTHONPATH=src "$UV" run --locked python - "$work/pages" "$work/send.tif" "$PAGES" <<'PY'
import sys
from pathlib import Path
from PIL import Image, ImageDraw
from faxmesh.render import DPI, FAX_WIDTH, PAGE_HEIGHTS, load_font

folder, out, pages = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
font = load_font(32)
images = []
for number in range(1, pages + 1):
    img = Image.new("1", (FAX_WIDTH, PAGE_HEIGHTS["letter"]), 1)
    draw = ImageDraw.Draw(img)
    for row, line in enumerate((folder / f"{number}.txt").read_text().split("\n")):
        draw.text((80, 80 + row * 40), line, font=font, fill=0)
    images.append(img)
images[0].save(out, format="TIFF", compression="group4", dpi=DPI,
               save_all=True, append_images=images[1:])
PY

ast >/dev/null
for _ in $(seq 50); do
  ast -rx 'core waitfullybooted' >/dev/null 2>&1 && break
  sleep 0.2
done
loaded=$(ast -rx 'module show')
for module in chan_pjsip res_fax_spandsp func_env; do
  grep -Eq "^$module\.so .*Running" <<<"$loaded" \
    || { echo "FAIL: $module is not loaded"; cat "$work/log/messages"; exit 1; }
done
# The marker must not depend on an application that runs a program.
for module in app_system res_agi; do
  ! grep -Eq "^$module\.so" <<<"$loaded" \
    || { echo "FAIL: $module is loaded"; exit 1; }
done
echo "PASS: func_env is loaded, app_system and res_agi are not"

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

markers=("$work"/spool/fax/*.done)
[ "${#markers[@]}" -eq 1 ] && [ -f "${markers[0]}" ] \
  || { echo "FAIL: expected one marker in $work/spool/fax"; ls -la "$work/spool/fax";
       tail -n 40 "$work/log/messages"; exit 1; }
marker=${markers[0]}
name=$(basename "$marker" .done)
expected="FXM1 dial=$DIAL status=SUCCESS pages=$PAGES tiff=$name.tif end"
[ "$(cat "$marker")" = "$expected" ] \
  || { echo "FAIL: marker holds: $(cat "$marker")"; echo "expected:     $expected"; exit 1; }
[ -s "$work/spool/fax/$name.tif" ] || { echo "FAIL: no TIFF beside the marker"; exit 1; }
echo "PASS: marker $(basename "$marker"): $(cat "$marker")"

PYTHONPATH=src "$UV" run --locked python -m faxmesh.outbound --outbox "$work/outbox" "$marker"

PYTHONPATH=src "$UV" run --locked python - "$work/outbox" "$work/pages" "$DIAL" "$PAGES" <<'PY'
import difflib
import sys
from pathlib import Path
from faxmesh.addressing import dial_to_node_num
from faxmesh.framing import Reassembler
from faxmesh.text import clean

outbox, folder, dial, pages = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
left = [p.name for p in outbox.iterdir() if p.suffix != ".pkt"]
assert not left, f"FAIL: unfinished files in the outbox: {left}"
packets = sorted(outbox.glob("*.pkt"))
assert packets, "FAIL: the outbox is empty"
reassembler = Reassembler()
message = None
for packet in packets:
    assert packet.name.startswith(dial + "-"), f"FAIL: {packet.name} is not for {dial}"
    data = packet.read_bytes()
    assert len(data) <= 200, f"FAIL: {packet.name} is {len(data)} bytes"
    assert message is None, "FAIL: packets left over after the message completed"
    message = reassembler.add(dial_to_node_num(dial), data.decode("ascii"), now=0.0)
assert message is not None and message.complete, "FAIL: the packets do not form a whole message"
assert message.msg_id, "FAIL: the packets carry no FX1 header"
print(f"PASS: {len(packets)} packets for {dial}, largest "
      f"{max(p.stat().st_size for p in packets)} bytes, reassembled to "
      f"{len(message.text)} characters, msg {message.msg_id}")

want = clean("\n\n".join((folder / f"{n}.txt").read_text() for n in range(1, pages + 1)))
got = message.text
ratio = difflib.SequenceMatcher(None, want, got, autojunk=False).ratio()
print(f"OCR accuracy: similarity {ratio:.4f} over {len(want)} expected characters, "
      f"{'exact match' if got == want else 'not an exact match'}")
if got != want:
    for line in difflib.unified_diff(want.split("\n"), got.split("\n"),
                                     "typed", "from the packets", lineterm="", n=0):
        print("  " + line)
assert got == want, "FAIL: the reassembled text differs from the typed text"
print("PASS: the reassembled text equals the typed text after cleaning")
PY
