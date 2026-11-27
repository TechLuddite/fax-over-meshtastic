#!/usr/bin/env bash
# Prototype step 4 test in simulation: a fax into gateway A comes out as a
# fax at gateway B, across two simulated Meshtastic nodes.
#
# Runs inside the fax-dev VM after setup/asterisk.sh, setup/ocr.sh and
# setup/meshtasticd.sh (vm/test-fax.sh does all of it). Never run it on the
# host. Everything is started as the current user:
#
#   node A, node B   meshtasticd with a simulated radio, own config and data
#                    directory each, TCP API ports 4403 and 4404
#   relay            tests/mesh_link/relay.py, the only TCP client of both
#                    nodes. It carries their radio packets across and serves
#                    the gateways on 127.0.0.1:4413 and 127.0.0.1:4414.
#   gateway A        Asterisk with the config from asterisk/, SIP port 5060.
#                    A second endpoint defined here stands in for fax
#                    machine A and sends the fax, as in tests/fax_outbound.
#   gateway B        Asterisk with the config from asterisk/, SIP port 5070
#   machine B        Asterisk on 127.0.0.1:5061, answers and runs ReceiveFAX,
#                    as in tests/fax_print
#
# Network isolation: the script re-runs itself in a new network namespace
# that holds only a loopback interface. meshtasticd listens on every address
# and has no option to bind one, so the namespace is what keeps its API port
# off the VM's network. It also leaves the nodes no route to any MQTT server.
# The simulated radio drives no hardware.
#
# Steps, each with a PASS line:
#   1. Both nodes are configured with MQTT off (tests/mesh_link/node_config.py).
#   2. Size probe: a 200 byte direct message from A arrives at B and is
#      acknowledged. 228 and 233 bytes are tried and printed.
#   3. Fax machine A faxes two typed pages to gateway A, dialling node B.
#   4. `python -m faxmesh.outbound --node` sends the OCR text through node A,
#      and every packet is acknowledged by node B.
#   5. `python -m faxmesh.mesh` on node B reassembles the message and queues
#      it with faxmesh.print_fax.
#   6. Gateway B faxes it to machine B, and OCR of that fax holds every typed
#      line and the reply number of gateway A.
set -euo pipefail

NODE_A=2712847315        # !a1b2c3d3, gateway A
NODE_B=2712847316        # !a1b2c3d4, gateway B, the number machine A dials
PORT_A=4403; PORT_B=4404             # meshtasticd TCP API
RELAY_A=4413; RELAY_B=4414           # what the gateways connect to
PAGES=2
TIMEOUT=300              # seconds for one fax call
UV=${UV:-$HOME/.local/bin/uv}

repo=$(cd "$(dirname "$0")/../.." && pwd)
here=$repo/tests/mesh_link

if [ -z "${FAXMESH_IN_NETNS:-}" ]; then
  command -v meshtasticd >/dev/null || { echo "FAIL: meshtasticd is not installed, run setup/meshtasticd.sh"; exit 1; }
  # The last step that needs the network: install the locked packages,
  # the Meshtastic library among them.
  (cd "$repo" && "$UV" sync --locked --group mesh -q)
  exec env FAXMESH_IN_NETNS=1 unshare --user --map-root-user --net "$0" "$@"
fi

ip link set lo up
links=$(ip -o link | wc -l)
[ "$links" -eq 1 ] || { echo "FAIL: the namespace has $links network interfaces, expected only lo"; exit 1; }
echo "PASS: running in a network namespace with only the loopback interface"

py() { PYTHONPATH="$repo/src" "$repo/.venv/bin/python" "$@"; }
mkdir -p "$repo/.pytest_tmp"
work=$(mktemp -d "$repo/.pytest_tmp/meshlink.XXXXXX")
gwa=$work/gateway-a; gwb=$work/gateway-b; machine=$work/machine-b
ast() { local dir=$1; shift; /usr/sbin/asterisk -C "$dir/etc/asterisk.conf" "$@"; }
pids=()
cleanup() {
  for dir in "$gwa" "$gwb" "$machine"; do
    [ -f "$dir/etc/asterisk.conf" ] && ast "$dir" -rx 'core stop now' >/dev/null 2>&1 || true
  done
  [ "${#pids[@]}" -eq 0 ] || kill "${pids[@]}" 2>/dev/null || true
  [ -n "${KEEP:-}" ] || rm -rf "$work"
}
trap cleanup EXIT
show_logs() {
  for log in "$work"/node-*/log "$work"/relay.log "$work"/receiver.log; do
    echo "--- $log"; tail -n 25 "$log" 2>/dev/null || true
  done
  for dir in "$gwa" "$gwb" "$machine"; do
    echo "--- $dir/log/messages"; tail -n 25 "$dir/log/messages" 2>/dev/null || true
  done
}
fail() { echo "FAIL: $*"; show_logs; exit 1; }
wait_port() {  # wait_port PORT SECONDS
  local deadline=$((SECONDS + $2))
  until (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; do
    [ "$SECONDS" -lt "$deadline" ] || return 1
    sleep 0.3
  done
}

# --- the two simulated nodes -------------------------------------------------
node_pid=()
start_node() {  # start_node NAME NUMBER PORT
  local dir=$work/node-$1
  mkdir -p "$dir/fs" "$dir/config.d"
  cat > "$dir/config.yaml" <<CONF
Lora:
  Module: sim
Logging:
  LogLevel: debug
General:
  MaxNodes: 200
  MaxMessageQueue: 100
  ConfigDirectory: $dir/config.d/
CONF
  # No Webserver section, so the node opens no web port.
  meshtasticd --config "$dir/config.yaml" --fsdir "$dir/fs" --hwid "$2" --port "$3" --sim \
    >> "$dir/log" 2>&1 &
  node_pid[$3]=$!
  pids+=("$!")
  wait_port "$3" 30 || fail "node $1 did not open port $3"
}

start_node a "$NODE_A" "$PORT_A"
start_node b "$NODE_B" "$PORT_B"
# Writing the settings restarts a node, which ends its process. Wait for
# that, then start it again on the same data directory.
for port in "$PORT_A" "$PORT_B"; do
  py "$here/node_config.py" set "$port" >/dev/null 2>&1 || fail "could not write the settings of the node on port $port"
done
for port in "$PORT_A" "$PORT_B"; do
  for _ in $(seq 60); do kill -0 "${node_pid[$port]}" 2>/dev/null || break; sleep 0.5; done
  ! kill -0 "${node_pid[$port]}" 2>/dev/null || fail "the node on port $port did not restart after the settings were written"
done
start_node a "$NODE_A" "$PORT_A"
start_node b "$NODE_B" "$PORT_B"
for port in "$PORT_A" "$PORT_B"; do
  py "$here/node_config.py" check "$port" 2>/dev/null || fail "the node on port $port does not hold the test settings"
done
echo "PASS: both nodes run a simulated radio with MQTT, network transport and Bluetooth off"

listeners=$(ss -Hltnu | awk '{print $1, $5}' | sort | tr '\n' ';')
echo "listening sockets in the namespace: $listeners"

# Background programs are started directly, not through py(), so that $! is
# the program and cleanup can stop it.
python=$repo/.venv/bin/python
export PYTHONPATH=$repo/src
"$python" "$here/relay.py" "$RELAY_A:$PORT_A" "$RELAY_B:$PORT_B" > "$work/relay.log" 2>&1 &
pids+=("$!")
wait_port "$RELAY_A" 15 && wait_port "$RELAY_B" 15 || fail "the relay did not start"

# --- step 2: payload size probe ---------------------------------------------
py "$here/size_probe.py" "$RELAY_A" "$RELAY_B" "$NODE_B" 2>"$work/probe.err" \
  || { cat "$work/probe.err"; fail "the size probe failed"; }

# --- the three Asterisk instances -------------------------------------------
for dir in "$gwa" "$gwb" "$machine"; do
  mkdir -p "$dir"/{etc,run,log,lib,spool/fax,spool/fax-out,spool/outgoing,spool/tmp}
  cat > "$dir/etc/asterisk.conf" <<CONF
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
CONF
  cat > "$dir/etc/logger.conf" <<CONF
[logfiles]
messages => notice,warning,error,verbose(3)
CONF
done

cp "$repo"/asterisk/*.conf "$gwa/etc/"
# Fax machine A, as in tests/fax_outbound/run.sh.
cat >> "$gwa/etc/pjsip.conf" <<CONF

[sim-fax-machine]
type = endpoint
aors = sim-fax-machine
disallow = all
allow = ulaw
CONF
cat >> "$gwa/etc/pjsip.conf" <<CONF

[sim-fax-machine]
type = aor
contact = sip:127.0.0.1:5060
CONF

# Gateway B is the same config on another SIP port and RTP range.
cp "$repo"/asterisk/*.conf "$gwb/etc/"
sed -i 's/^bind = 0\.0\.0\.0:5060$/bind = 127.0.0.1:5070/' "$gwb/etc/pjsip.conf"
grep -q '^bind = 127.0.0.1:5070$' "$gwb/etc/pjsip.conf" || fail "could not move gateway B to port 5070"
printf '[general]\nrtpstart = 30000\nrtpend = 30100\n' > "$gwb/etc/rtp.conf"

# Fax machine B, as in tests/fax_print/run.sh.
cp "$repo/asterisk/modules.conf" "$machine/etc/"
cat > "$machine/etc/pjsip.conf" <<CONF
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
CONF
cat > "$machine/etc/extensions.conf" <<'CONF'
[general]
static = yes
writeprotect = yes

[machine]
exten => fax,1,Answer()
 same => n,Set(FAXFILE=${ASTSPOOLDIR}/fax/received.tif)
 same => n,ReceiveFAX(${FAXFILE})
 same => n,Hangup()

exten => h,1,Verbose(0,machine receive: status=${FAXOPT(status)} pages=${FAXOPT(pages)} file=${FAXFILE} error=${FAXOPT(error)})
CONF
printf '[general]\nrtpstart = 32000\nrtpend = 32100\n' > "$machine/etc/rtp.conf"

for dir in "$machine" "$gwb" "$gwa"; do
  ast "$dir" >/dev/null
  for _ in $(seq 50); do
    ast "$dir" -rx 'core waitfullybooted' >/dev/null 2>&1 && break
    sleep 0.2
  done
done

channels() { ast "$1" -rx 'core show channels count' | awk '/active channel/ {print $1}'; }
wait_call() {  # wait_call DIR...: wait for a call to start and end on the instances
  local deadline=$((SECONDS + TIMEOUT)) seen= calls=0 dir
  while [ "$SECONDS" -lt "$deadline" ]; do
    calls=0
    for dir in "$@"; do calls=$((calls + $(channels "$dir"))); done
    [ "$calls" -gt 0 ] && seen=1
    [ -n "$seen" ] && [ "$calls" -eq 0 ] && return 0
    [ -z "$seen" ] && [ "$SECONDS" -gt $((deadline - TIMEOUT + 20)) ] && return 1
    sleep 1
  done
  return 1
}

# --- step 3: fax machine A faxes two typed pages to gateway A -----------------
mkdir -p "$work/pages"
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

Reply by fax to 2712847315 or call the station.
End of message.
PAGE
py - "$work/pages" "$work/send.tif" "$PAGES" <<'PY'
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

ast "$gwa" -rx "channel originate PJSIP/$NODE_B@sim-fax-machine application SendFAX $work/send.tif" >/dev/null
wait_call "$gwa" || fail "the fax call to gateway A did not start or did not end within ${TIMEOUT}s"
markers=("$gwa"/spool/fax/*.done)
[ "${#markers[@]}" -eq 1 ] && [ -f "${markers[0]}" ] || fail "expected one marker in gateway A's spool"
marker=${markers[0]}
grep -q "^FXM1 dial=$NODE_B status=SUCCESS pages=$PAGES " "$marker" || fail "marker holds: $(cat "$marker")"
echo "PASS: gateway A received the fax: $(cat "$marker")"

# --- steps 4 and 5: across the mesh ------------------------------------------
"$python" -m faxmesh.mesh --node "127.0.0.1:$RELAY_B" --spool "$gwb/spool" --count 1 --timeout 240 \
  > "$work/receiver.log" 2>&1 &
receiver=$!
pids+=("$receiver")
for _ in $(seq 100); do grep -q '^listening as node' "$work/receiver.log" && break; sleep 0.3; done
grep '^listening as node' "$work/receiver.log" || fail "the receiver on node B did not start"

before=$(grep -c 'radio packet' "$work/relay.log" || true)
sent=$(py -m faxmesh.outbound --node "127.0.0.1:$RELAY_A" "$marker" 2>"$work/sender.err") \
  || { cat "$work/sender.err"; fail "faxmesh.outbound could not send through node A"; }
echo "$sent"
parts=$(sed -n 's/^sent \([0-9]*\) packets .*/\1/p' <<<"$sent")
[ -n "$parts" ] && [ "$parts" -ge 2 ] || fail "expected the fax text to need at least 2 packets"
grep -q " $parts acknowledged by the destination, 0 by another node" <<<"$sent" \
  || fail "not every packet was acknowledged by node B"
echo "PASS: node A sent $parts packets to node $NODE_B and node B acknowledged each one"

wait "$receiver" || fail "the receiver on node B did not get a whole message"
cat "$work/receiver.log"
grep -q "^queued .* from $NODE_A (!a1b2c3d3), msg [0-9a-f]\{6\}, " "$work/receiver.log" \
  || fail "the receiver did not queue a message from node A"
after=$(grep -c 'radio packet' "$work/relay.log" || true)
[ "$after" -gt "$before" ] || fail "the relay carried no radio packet during the send"
echo "PASS: node B reassembled the message and queued it as a fax ($((after - before)) radio packets crossed the relay)"

# --- step 6: gateway B faxes it to machine B --------------------------------
wait_call "$gwb" "$machine" || fail "the fax call from gateway B did not start or did not end within ${TIMEOUT}s"
grep -E 'fax send:' "$gwb/log/messages" || true
grep -E 'machine receive:' "$machine/log/messages" || true
grep -q 'fax send: status=SUCCESS' "$gwb/log/messages" || fail "gateway B did not report a successful send"
grep -q 'machine receive: status=SUCCESS' "$machine/log/messages" || fail "machine B did not report a successful receive"

py - "$machine/spool/fax/received.tif" "$work/pages" "$PAGES" "$NODE_A" <<'PY' || fail "the fax at machine B does not hold the typed text"
import sys
from pathlib import Path
from faxmesh.ocr import ocr_tiff
from faxmesh.text import clean

tiff, folder, pages, reply = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
got = clean("\n".join(ocr_tiff(tiff)))
typed = [line for n in range(1, pages + 1)
         for line in clean((folder / f"{n}.txt").read_text()).split("\n") if line]
missing = [line for line in typed if line not in got]
print(f"machine B received {tiff.name}: {tiff.stat().st_size} bytes, "
      f"{len(typed) - len(missing)} of {len(typed)} typed lines found by OCR")
for line in missing:
    print(f"  missing: {line}")
assert not missing, "typed lines are missing from the fax at machine B"
assert f"REPLY {reply}" in got, f"the page header does not carry REPLY {reply}"
print(f"PASS: the fax at machine B holds every typed line and REPLY {reply}")
PY
echo "PASS: fax into gateway A came out as a fax at gateway B across two simulated nodes"
