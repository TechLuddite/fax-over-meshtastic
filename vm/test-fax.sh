#!/usr/bin/env bash
# Copy the working tree into the fax-dev VM, install Asterisk there with
# setup/asterisk.sh and Tesseract with setup/ocr.sh, and run the fax receive
# test (prototype step 1), the mesh text to fax test (prototype step 2) and
# the fax to mesh packets test (prototype step 3). Then install the packaged
# meshtasticd with setup/meshtasticd.sh and run the mesh link test
# (prototype step 4) across two simulated nodes. Then install the gateway
# daemon and the two service units with setup/gateway.sh and run the gateway
# daemon test (prototype step 5). The first run builds Asterisk from source
# and takes several minutes. Later runs skip the build unless the module
# list in setup/asterisk.sh has grown.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
ip=$("$here/ip.sh")
[ -n "$ip" ] || { echo "fax-dev has no address; is it running?"; exit 1; }
ssh_opts=(-i "$HOME/.ssh/fax-vm_ed25519" -o StrictHostKeyChecking=accept-new
          -o UserKnownHostsFile="$HOME/.ssh/known_hosts.fax-vm")
rsync -a --delete -e "ssh ${ssh_opts[*]}" \
  --exclude .venv --exclude .pytest_tmp --exclude .pytest_cache --exclude __pycache__ \
  "$here/../" "dev@$ip:fax-over-meshtastic/"
ssh "${ssh_opts[@]}" "dev@$ip" \
  'cd fax-over-meshtastic && setup/asterisk.sh && setup/ocr.sh && tests/fax_receive/run.sh && tests/fax_print/run.sh && tests/fax_outbound/run.sh && setup/meshtasticd.sh && tests/mesh_link/run.sh && setup/gateway.sh && tests/gateway_daemon/run.sh'
