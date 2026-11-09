#!/usr/bin/env bash
# Copy the working tree into the fax-dev VM and run the tests there.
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
  'cd fax-over-meshtastic && ~/.local/bin/uv sync --locked -q && ~/.local/bin/uv run pytest -q "$@"' -- "$@"
