#!/usr/bin/env bash
# Print the fax-dev VM's address on the libvirt NAT network.
set -euo pipefail
virsh -c qemu:///system domifaddr fax-dev --source lease | awk '/ipv4/ {sub(/\/.*/, "", $4); print $4; exit}'
