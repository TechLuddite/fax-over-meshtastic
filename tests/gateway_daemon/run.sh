#!/usr/bin/env bash
# Prototype step 5 test in simulation: a fax into gateway A comes out as a
# fax at gateway B, with a gateway daemon and an Asterisk at each end running
# as systemd services under their own users.
#
# Runs inside the fax-dev VM after setup/asterisk.sh, setup/ocr.sh,
# setup/meshtasticd.sh and setup/gateway.sh (vm/test-fax.sh does all of it).
# Never run it on the host. It needs sudo: it starts and stops system
# services, and it deletes the contents of gateway A's spool and state
# directory before and after the run.
#
#   gateway A   faxmesh-asterisk.service and faxmesh-gateway.service as
#               setup/gateway.sh installed them, SIP port 5060, spool
#               /var/spool/asterisk, state /var/lib/faxmesh
#   gateway B   copies of the two units under the names
#               faxmesh-test-b-asterisk and faxmesh-test-b-gateway, with
#               drop-ins that change only paths and ports: SIP port 5070,
#               spool /var/spool/faxmesh-test-b, state /var/lib/faxmesh-test-b
#   node A, node B, relay   as in tests/mesh_link/run.sh, run by the
#               current user
#   machine     one Asterisk on 127.0.0.1:5061, run by the current user. It
#               sends the fax to gateway A as fax machine A and receives the
#               fax from gateway B as fax machine B.
#
# Network isolation: everything runs in the network namespace "faxmesh-test",
# which holds only a loopback interface. The four services join it through a
# NetworkNamespacePath drop-in. See tests/mesh_link/run.sh for the reason.
#
# Steps, each with a PASS line:
#   1. The four services are active, as the users asterisk and faxmesh, with
#      the hardening options of the unit files in effect, and the shared
#      spool directories have no permission bits for other users.
#   2. Machine A faxes two typed pages to gateway A, dialling node B.
#   3. Gateway A's daemon is stopped after its first packet is acknowledged.
#      The fax and its job file are still on disk. Gateway B's daemon is
#      restarted while it holds an unfinished message, and restores it.
#   4. Gateway A's daemon is started again, sends the remaining packets and
#      then deletes the fax.
#   5. Gateway B's daemon queues the message once, gateway B faxes it to the
#      machine, and OCR of that fax holds every typed line and gateway A's
#      reply number. No second fax follows.
#   6. A fax with a failed status in gateway A's spool is moved to the
#      failed folder and nothing is sent for it.
#   7. The relay is ended, which closes each daemon's connection. Both
#      daemons exit and systemd starts them again.
set -euo pipefail

NODE_A=2712847315        # !a1b2c3d3, gateway A
NODE_B=2712847316        # !a1b2c3d4, gateway B, the number machine A dials
PORT_A=4403; PORT_B=4404             # meshtasticd TCP API
RELAY_A=4413; RELAY_B=4414           # what the gateway daemons connect to
PAGES=2
TIMEOUT=300              # seconds for one fax call
NS=faxmesh-test
UV=${UV:-$HOME/.local/bin/uv}

SPOOL_A=/var/spool/asterisk;        STATE_A=/var/lib/faxmesh
SPOOL_B=/var/spool/faxmesh-test-b;  STATE_B=/var/lib/faxmesh-test-b
ETC_B=/etc/faxmesh-test-b
AST_A=faxmesh-asterisk.service;     GW_A=faxmesh-gateway.service
AST_B=faxmesh-test-b-asterisk.service; GW_B=faxmesh-test-b-gateway.service
UNITS=("$GW_A" "$GW_B" "$AST_A" "$AST_B")
UNIT_DIR=/etc/systemd/system

repo=$(cd "$(dirname "$0")/../.." && pwd)
link=$repo/tests/mesh_link

[ "$(id -u)" -ne 0 ] || { echo "FAIL: run as a normal user with sudo rights"; exit 1; }
command -v meshtasticd >/dev/null || { echo "FAIL: meshtasticd is not installed, run setup/meshtasticd.sh"; exit 1; }
[ -f "$UNIT_DIR/$GW_A" ] && [ -f "$UNIT_DIR/$AST_A" ] \
  || { echo "FAIL: the service units are not installed, run setup/gateway.sh"; exit 1; }
# The last step that needs the network: the locked packages for the relay
# and the node settings, the Meshtastic library among them.
(cd "$repo" && "$UV" sync --locked --group mesh -q)

python=$repo/.venv/bin/python
mkdir -p "$repo/.pytest_tmp"
work=$(mktemp -d "$repo/.pytest_tmp/gateway.XXXXXX")
machine=$work/machine
started=$(date +%s)

# Run a command in the namespace as the current user.
inns() { sudo ip netns exec "$NS" sudo -u "$(id -un)" -H env PYTHONPATH="$repo/src" "$@"; }
py() { inns "$python" "$@"; }
ast() { /usr/sbin/asterisk -C "$machine/etc/asterisk.conf" "$@"; }
journal() { sudo journalctl -u "$1" -o cat --no-pager --since "@$started"; }

remove_test_state() {
  sudo systemctl stop "${UNITS[@]}" 2>/dev/null || true
  if sudo ip netns list | grep -qw "$NS"; then
    sudo ip netns pids "$NS" | xargs -r sudo kill 2>/dev/null || true
    sleep 1
    sudo ip netns pids "$NS" | xargs -r sudo kill -9 2>/dev/null || true
    sudo ip netns delete "$NS"
  fi
  sudo rm -rf "$UNIT_DIR/$AST_A.d" "$UNIT_DIR/$GW_A.d" "$UNIT_DIR/$AST_B.d" "$UNIT_DIR/$GW_B.d" \
              "$UNIT_DIR/$AST_B" "$UNIT_DIR/$GW_B" "$ETC_B" "$SPOOL_B" "$STATE_B" \
              /var/lib/faxmesh-test-b-asterisk /var/log/faxmesh-test-b-asterisk
  sudo systemctl daemon-reload
  # Gateway A uses the installed paths. Faxes and state of a test run do
  # not stay there.
  sudo find "$SPOOL_A/fax" "$SPOOL_A/fax-out" "$SPOOL_A/outgoing" "$SPOOL_A/tmp" \
       -mindepth 1 -not -path "$SPOOL_A/fax/failed" -delete 2>/dev/null || true
  sudo find "$STATE_A" -mindepth 1 -delete 2>/dev/null || true
}
cleanup() {
  [ -f "$machine/etc/asterisk.conf" ] && ast -rx 'core stop now' >/dev/null 2>&1 || true
  remove_test_state
  [ -n "${KEEP:-}" ] || rm -rf "$work"
}
show_logs() {
  for unit in "${UNITS[@]}"; do
    echo "--- journal of $unit"; journal "$unit" | tail -n 40 || true
  done
  for log in "$work"/node-*/log "$work"/relay.log "$machine/log/messages"; do
    echo "--- $log"; tail -n 25 "$log" 2>/dev/null || true
  done
}
fail() { echo "FAIL: $*"; show_logs; exit 1; }
wait_port() {  # wait_port PORT SECONDS, in the namespace
  local deadline=$((SECONDS + $2))
  until inns bash -c "(exec 3<>/dev/tcp/127.0.0.1/$1)" 2>/dev/null; do
    [ "$SECONDS" -lt "$deadline" ] || return 1
    sleep 0.3
  done
}
wait_journal() {  # wait_journal UNIT PATTERN SECONDS: wait for a line in the unit's journal
  local deadline=$((SECONDS + $3))
  until journal "$1" | grep -qE "$2"; do
    [ "$SECONDS" -lt "$deadline" ] || return 1
    sleep 0.5
  done
}

remove_test_state          # leftovers of a run that was killed
trap cleanup EXIT

sudo ip netns add "$NS"
sudo ip netns exec "$NS" ip link set lo up
links=$(sudo ip netns exec "$NS" ip -o link | wc -l)
[ "$links" -eq 1 ] || fail "the namespace has $links network interfaces, expected only lo"
echo "PASS: namespace $NS holds only the loopback interface"

# --- the two simulated nodes and the relay, as in tests/mesh_link/run.sh ----
declare -A node_pid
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
  inns meshtasticd --config "$dir/config.yaml" --fsdir "$dir/fs" --hwid "$2" --port "$3" --sim \
    >> "$dir/log" 2>&1 &
  node_pid[$3]=$!
  wait_port "$3" 30 || fail "node $1 did not open port $3"
}
start_node a "$NODE_A" "$PORT_A"
start_node b "$NODE_B" "$PORT_B"
# Writing the settings restarts a node, which ends its process.
for port in "$PORT_A" "$PORT_B"; do
  py "$link/node_config.py" set "$port" >/dev/null 2>&1 || fail "could not write the settings of the node on port $port"
done
for port in "$PORT_A" "$PORT_B"; do
  for _ in $(seq 60); do [ -d "/proc/${node_pid[$port]}" ] || break; sleep 0.5; done
  [ ! -d "/proc/${node_pid[$port]}" ] || fail "the node on port $port did not restart after the settings were written"
done
start_node a "$NODE_A" "$PORT_A"
start_node b "$NODE_B" "$PORT_B"
for port in "$PORT_A" "$PORT_B"; do
  py "$link/node_config.py" check "$port" 2>/dev/null || fail "the node on port $port does not hold the test settings"
done
inns "$python" "$link/relay.py" "$RELAY_A:$PORT_A" "$RELAY_B:$PORT_B" > "$work/relay.log" 2>&1 &
wait_port "$RELAY_A" 15 && wait_port "$RELAY_B" 15 || fail "the relay did not start"
echo "PASS: two nodes with simulated radios and the relay run in the namespace"

# --- the machine: fax machine A (sends) and fax machine B (receives) ---------
mkdir -p "$machine"/{etc,run,log,lib,spool/fax,spool/tmp}
cat > "$machine/etc/asterisk.conf" <<CONF
[directories]
astetcdir => $machine/etc
astmoddir => /usr/lib/asterisk/modules
astvarlibdir => $machine/lib
astdbdir => $machine/lib
astkeydir => $machine/lib
astdatadir => /var/lib/asterisk
astspooldir => $machine/spool
astrundir => $machine/run
astlogdir => $machine/log
CONF
cat > "$machine/etc/logger.conf" <<CONF
[logfiles]
messages => notice,warning,error,verbose(3)
CONF
cp "$repo/asterisk/modules.conf" "$machine/etc/"
cat > "$machine/etc/pjsip.conf" <<CONF
[transport-udp]
type = transport
protocol = udp
bind = 127.0.0.1:5061

; Calls from either gateway arrive here.
[gateway]
type = endpoint
context = machine
disallow = all
allow = ulaw

[gateway-identify]
type = identify
endpoint = gateway
match = 127.0.0.1

; Where machine A sends its fax: gateway A.
[gateway-a]
type = endpoint
aors = gateway-a
disallow = all
allow = ulaw

[gateway-a]
type = aor
contact = sip:127.0.0.1:5060
CONF
cat > "$machine/etc/extensions.conf" <<'CONF'
[general]
static = yes
writeprotect = yes

[machine]
exten => fax,1,Answer()
 same => n,Set(FAXFILE=${ASTSPOOLDIR}/fax/received-${UNIQUEID}.tif)
 same => n,ReceiveFAX(${FAXFILE})
 same => n,Hangup()

exten => h,1,Verbose(0,machine receive: status=${FAXOPT(status)} pages=${FAXOPT(pages)} file=${FAXFILE} error=${FAXOPT(error)})
CONF
printf '[general]\nrtpstart = 32000\nrtpend = 32100\n' > "$machine/etc/rtp.conf"
inns /usr/sbin/asterisk -C "$machine/etc/asterisk.conf" >/dev/null
for _ in $(seq 50); do
  ast -rx 'core waitfullybooted' >/dev/null 2>&1 && break
  sleep 0.2
done

# --- gateway B: copies of the installed units, other paths and ports ---------
sudo install -d -m 0755 "$ETC_B"
sudo install -m 0644 "$repo"/asterisk/*.conf /etc/asterisk/logger.conf "$ETC_B/"
sudo sed -i 's/^bind = 0\.0\.0\.0:5060$/bind = 127.0.0.1:5070/' "$ETC_B/pjsip.conf"
grep -q '^bind = 127.0.0.1:5070$' "$ETC_B/pjsip.conf" || fail "could not move gateway B to port 5070"
printf '[general]\nrtpstart = 30000\nrtpend = 30100\n' | sudo tee "$ETC_B/rtp.conf" >/dev/null
sudo tee "$ETC_B/asterisk.conf" >/dev/null <<CONF
[directories]
astetcdir => $ETC_B
astmoddir => /usr/lib/asterisk/modules
astvarlibdir => /var/lib/faxmesh-test-b-asterisk
astdbdir => /var/lib/faxmesh-test-b-asterisk
astkeydir => /var/lib/faxmesh-test-b-asterisk
astdatadir => /var/lib/asterisk
astspooldir => $SPOOL_B
astrundir => /run/faxmesh-test-b-asterisk
astlogdir => /var/log/faxmesh-test-b-asterisk
CONF
sudo install -d -m 0755 "$SPOOL_B"
for dir in fax fax/failed fax-out outgoing tmp; do   # as setup/gateway.sh does
  sudo install -d -o asterisk -g faxspool -m 2770 "$SPOOL_B/$dir"
done
sudo cp "$UNIT_DIR/$AST_A" "$UNIT_DIR/$AST_B"
sudo cp "$UNIT_DIR/$GW_A" "$UNIT_DIR/$GW_B"
dropin() {  # dropin UNIT: write standard input as the unit's test drop-in
  sudo install -d -m 0755 "$UNIT_DIR/$1.d"
  sudo tee "$UNIT_DIR/$1.d/test.conf" >/dev/null
}
# Short retry delays, so a failed send in the test is retried within seconds.
gateway_args="--retry-base 5 --retry-cap 20"
dropin "$AST_A" <<CONF
[Service]
NetworkNamespacePath=/run/netns/$NS
CONF
dropin "$GW_A" <<CONF
[Service]
NetworkNamespacePath=/run/netns/$NS
EnvironmentFile=
Environment="FAXMESH_GATEWAY_ARGS=--node 127.0.0.1:$RELAY_A $gateway_args"
CONF
dropin "$AST_B" <<CONF
[Service]
NetworkNamespacePath=/run/netns/$NS
ExecStart=
ExecStart=/usr/sbin/asterisk -f -n -C $ETC_B/asterisk.conf
RuntimeDirectory=
RuntimeDirectory=faxmesh-test-b-asterisk
StateDirectory=
StateDirectory=faxmesh-test-b-asterisk
LogsDirectory=
LogsDirectory=faxmesh-test-b-asterisk
ReadWritePaths=
ReadWritePaths=$SPOOL_B
CONF
dropin "$GW_B" <<CONF
[Service]
NetworkNamespacePath=/run/netns/$NS
EnvironmentFile=
Environment="FAXMESH_GATEWAY_ARGS=--node 127.0.0.1:$RELAY_B --spool $SPOOL_B --state $STATE_B $gateway_args"
StateDirectory=
StateDirectory=faxmesh-test-b
ReadWritePaths=
ReadWritePaths=$SPOOL_B
CONF
sudo systemctl daemon-reload

# --- step 1: the four services ------------------------------------------------
sudo systemctl start "$AST_A" "$AST_B" "$GW_A" "$GW_B"
wait_journal "$GW_A" "^gateway running as node $NODE_A " 90 || fail "gateway A's daemon did not connect to node A"
wait_journal "$GW_B" "^gateway running as node $NODE_B " 90 || fail "gateway B's daemon did not connect to node B"
wait_journal "$AST_A" 'Asterisk Ready' 30 && wait_journal "$AST_B" 'Asterisk Ready' 30 \
  || fail "an Asterisk service did not finish starting"
check_unit() {  # check_unit UNIT USER
  local unit=$1 user=$2 pid owner groups setting
  [ "$(systemctl is-active "$unit")" = active ] || fail "$unit is not active"
  pid=$(systemctl show -p MainPID --value "$unit")
  owner=$(ps -o user= -p "$pid" | tr -d ' ')
  [ "$owner" = "$user" ] || fail "$unit runs as $owner, expected $user"
  groups=$(sudo grep '^Groups:' "/proc/$pid/status")
  grep -qw "$(getent group faxspool | cut -d: -f3)" <<<"$groups" || fail "$unit is not in the group faxspool"
  for setting in NoNewPrivileges=yes ProtectSystem=strict PrivateTmp=yes ProtectHome=yes \
                 "NetworkNamespacePath=/run/netns/$NS"; do
    [ "$(systemctl show -p "${setting%%=*}" "$unit")" = "$setting" ] || fail "$unit does not have $setting"
  done
  sudo grep -q '^NoNewPrivs:[[:space:]]*1$' "/proc/$pid/status" || fail "$unit runs without the no-new-privileges flag"
  # The unit's root is read-only outside its own directories.
  sudo nsenter -t "$pid" -m -- findmnt -no OPTIONS -T /usr | grep -qw ro || fail "$unit can write to /usr"
}
check_unit "$AST_A" asterisk; check_unit "$AST_B" asterisk
check_unit "$GW_A" faxmesh;   check_unit "$GW_B" faxmesh
for spool in "$SPOOL_A" "$SPOOL_B"; do
  for dir in fax fax/failed fax-out outgoing tmp; do
    [ "$(sudo stat -c '%U:%G %a' "$spool/$dir")" = "asterisk:faxspool 2770" ] \
      || fail "$spool/$dir is $(sudo stat -c '%U:%G %a' "$spool/$dir"), expected asterisk:faxspool 2770"
  done
done
[ "$(sudo stat -c '%U %a' "$STATE_A")" = "faxmesh 750" ] || fail "$STATE_A is $(sudo stat -c '%U %a' "$STATE_A")"
echo "PASS: four services are active as the users asterisk and faxmesh, hardened, with the spool shared through the group faxspool"

# --- step 2: fax machine A faxes two typed pages to gateway A -----------------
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
ast -rx "channel originate PJSIP/$NODE_B@gateway-a application SendFAX $work/send.tif" >/dev/null
wait_journal "$AST_A" "fax receive: status=SUCCESS pages=$PAGES " "$TIMEOUT" \
  || fail "gateway A did not report a received fax of $PAGES pages"
journal "$AST_A" | grep 'fax receive:'
echo "PASS: gateway A's Asterisk service received the fax from machine A"

# --- step 3: stop gateway A's daemon mid-send, restart gateway B's ------------
wait_journal "$GW_A" ': sent part 1 of [0-9]+ to ' 120 || fail "gateway A's daemon did not send the first packet"
sudo systemctl stop "$GW_A"
parts=$(journal "$GW_A" | sed -n 's/.*: \([0-9]*\) packets for .*/\1/p' | head -n 1)
[ -n "$parts" ] && [ "$parts" -ge 3 ] || fail "expected the fax text to need at least 3 packets, got '$parts'"
sent_before=$(journal "$GW_A" | grep -c ': sent part ' || true)
[ "$sent_before" -lt "$parts" ] || fail "gateway A's daemon sent every packet before it was stopped"
[ "$(sudo find "$SPOOL_A/fax" -maxdepth 1 -name "$NODE_B-*.tif" | wc -l)" -eq 1 ] \
  && [ "$(sudo find "$SPOOL_A/fax" -maxdepth 1 -name "$NODE_B-*.done" | wc -l)" -eq 1 ] \
  && [ "$(sudo find "$STATE_A/outbound" -name "$NODE_B-*.json" | wc -l)" -eq 1 ] \
  || fail "the fax, its marker and its job file are not all on disk while the daemon is stopped"
echo "PASS: gateway A's daemon stopped after $sent_before of $parts packets, with the fax and its job file on disk"

sleep 3                    # the last packet from node A has reached gateway B
[ "$(sudo find "$STATE_B/pending" -name "$NODE_A-*.json" | wc -l)" -eq 1 ] \
  || fail "gateway B's daemon holds no stored parts of the unfinished message"
sudo systemctl restart "$GW_B"
wait_journal "$GW_B" '^restored the stored parts of 1 unfinished messages' 90 \
  || fail "gateway B's daemon did not restore the unfinished message after its restart"
[ "$(journal "$GW_B" | grep -c "^gateway running as node $NODE_B ")" -eq 2 ] \
  || { sleep 10; [ "$(journal "$GW_B" | grep -c "^gateway running as node $NODE_B ")" -eq 2 ]; } \
  || fail "gateway B's daemon did not connect again after its restart"
echo "PASS: gateway B's daemon restarted and restored the parts it had received"

# --- step 4: gateway A's daemon continues from its job file -------------------
sudo systemctl start "$GW_A"
wait_journal "$GW_A" ": all $parts packets acknowledged, files deleted" 300 \
  || fail "gateway A's daemon did not finish the fax after its restart"
journal "$GW_A" | grep -E ': (sent part|all) ' || true
[ "$(journal "$GW_A" | grep -c ' packets for ')" -eq 1 ] || fail "gateway A's daemon prepared the fax twice"
[ "$(journal "$GW_A" | sed -n 's/.*, msg \([0-9a-f]\{6\}\)$/\1/p' | sort -u | wc -l)" -eq 1 ] \
  || fail "gateway A's daemon used more than one message ID"
for part in $(seq "$parts"); do
  journal "$GW_A" | grep -q ": sent part $part of $parts " || fail "part $part was never sent"
done
[ -z "$(sudo find "$SPOOL_A/fax" -maxdepth 1 -type f)" ] || fail "gateway A's fax spool still holds files"
[ -z "$(sudo find "$STATE_A/outbound" -type f)" ] || fail "gateway A's daemon left a job file"
echo "PASS: gateway A's daemon sent the remaining packets with the same message ID and deleted the fax"

# --- step 5: gateway B prints it once -----------------------------------------
wait_journal "$GW_B" "^queued .* from $NODE_A \(!a1b2c3d3\), msg [0-9a-f]{6}, [0-9]+ characters\$" 60 \
  || fail "gateway B's daemon did not queue a whole message from node A"
wait_journal "$AST_B" 'fax send: status=SUCCESS' "$TIMEOUT" || fail "gateway B did not report a successful send"
for _ in $(seq 20); do grep -q 'machine receive: status=SUCCESS' "$machine/log/messages" && break; sleep 1; done
grep -E 'machine receive:' "$machine/log/messages" || fail "the machine did not report a received fax"
received=("$machine"/spool/fax/received-*.tif)
py - "${received[0]}" "$work/pages" "$PAGES" "$NODE_A" <<'PY' || fail "the fax at machine B does not hold the typed text"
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
assert "missing]" not in got, "the fax reports a missing part"
assert f"REPLY {reply}" in got, f"the page header does not carry REPLY {reply}"
PY
sleep 20                   # time for a second, unwanted fax to start
[ "$(journal "$GW_B" | grep -c '^queued ')" -eq 1 ] || fail "gateway B's daemon queued more than one fax"
[ "$(sudo find "$SPOOL_B/fax-out" -name '*.tif' | wc -l)" -eq 1 ] || fail "gateway B's fax-out does not hold exactly one TIFF"
[ -z "$(sudo find "$SPOOL_B/outgoing" -type f)" ] || fail "a call file is still queued at gateway B"
received=("$machine"/spool/fax/received-*.tif)
[ "${#received[@]}" -eq 1 ] && [ "$(grep -c 'app_verbose.c: machine receive:' "$machine/log/messages")" -eq 1 ] \
  || fail "the machine received more than one fax"
! journal "$AST_B" | grep -q 'Unable to set utime' || fail "gateway B's Asterisk could not set the time of the call file"
[ -z "$(sudo find "$STATE_B/inbox" "$STATE_B/pending" -type f)" ] || fail "gateway B's daemon left an inbox or pending file"
echo "PASS: the fax at machine B holds every typed line and REPLY $NODE_A, and it arrived exactly once"

# --- step 6: a fax that cannot be sent goes to the failed folder ---------------
name=$NODE_B-1764243000.99
sudo -u asterisk -g faxspool sh -c "umask 027; cd '$SPOOL_A/fax' && printf 'not a fax' > $name.tif \\
  && printf 'FXM1 dial=$NODE_B status=FAILED pages=0 tiff=$name.tif end' > $name.done"
wait_journal "$GW_A" "^fax $name: moved to $SPOOL_A/fax/failed" 30 || fail "gateway A's daemon did not move the failed fax"
for suffix in tif done reason; do
  sudo test -f "$SPOOL_A/fax/failed/$name.$suffix" || fail "$name.$suffix is not in the failed folder"
done
sudo cat "$SPOOL_A/fax/failed/$name.reason"
[ -z "$(sudo find "$SPOOL_A/fax" -maxdepth 1 -type f)" ] || fail "the failed fax is still in the spool"
! journal "$GW_A" | grep -qE "^fax $name: (sent part|[0-9]+ packets for)" || fail "a packet was sent for the failed fax"
sudo rm -f "$SPOOL_A/fax/failed/$name".*
echo "PASS: a fax with status FAILED was moved to the failed folder with its marker and a reason, and nothing was sent"

for unit in "${UNITS[@]}"; do
  [ "$(systemctl show -p NRestarts --value "$unit")" -eq 0 ] || fail "$unit was restarted by systemd during the test"
done

# --- step 7: the connection to the node ends -----------------------------------
sudo pkill -f "$link/relay.py" || fail "the relay is not running"
for unit in "$GW_A" "$GW_B"; do
  wait_journal "$unit" '^the connection to the node ended' 60 || fail "$unit did not notice the lost connection"
  for _ in $(seq 60); do
    [ "$(systemctl show -p NRestarts --value "$unit")" -ge 1 ] && break
    sleep 0.5
  done
  [ "$(systemctl show -p NRestarts --value "$unit")" -ge 1 ] || fail "systemd did not start $unit again"
done
echo "PASS: both daemons exited when the connection to their node ended, and systemd started them again"
echo "PASS: fax into gateway A came out as a fax at gateway B, with both gateways running as systemd services"
