#!/usr/bin/env bash
# Create the fax-dev KVM sandbox from a checksum-verified Debian 13 cloud image.
# q35 and UEFI are set explicitly. Without them virt-install falls back
# to i440fx and legacy BIOS (osinfo has no Debian 13 entry), and the guest
# resets in a loop straight after GRUB.
# Usage: vm/create.sh /path/to/debian-13-genericcloud-amd64.qcow2
set -euo pipefail
IMAGE=${1:?path to verified debian-13-genericcloud-amd64.qcow2}
NAME=fax-dev
POOL=vms
UV_VERSION=0.13.7
KEY=$HOME/.ssh/fax-vm_ed25519
export LIBVIRT_DEFAULT_URI=qemu:///system
here=$(cd "$(dirname "$0")" && pwd)

virsh dominfo "$NAME" >/dev/null 2>&1 && { echo "$NAME already exists"; exit 1; }
[ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N '' -C fax-vm -f "$KEY"

# NAT network, not a bridge to the LAN: the sandbox gets no LAN address.
[[ $(virsh net-info default) =~ Active:[[:space:]]+yes ]] || virsh net-start default

work=$(mktemp -d "${XDG_RUNTIME_DIR:-$HOME}/fax-vm.XXXXXX")
trap 'rm -rf "$work"' EXIT
sed -e "s|@SSH_PUBKEY@|$(cat "$KEY.pub")|" -e "s|@UV_VERSION@|$UV_VERSION|" \
    "$here/user-data.yaml.in" > "$work/user-data"

virsh vol-create-as "$POOL" "$NAME.qcow2" "$(stat -c %s "$IMAGE")" --format qcow2
virsh vol-upload --pool "$POOL" "$NAME.qcow2" "$IMAGE"
virsh vol-resize --pool "$POOL" "$NAME.qcow2" 20G
disk=$(virsh vol-path --pool "$POOL" "$NAME.qcow2")

virt-install --name "$NAME" --memory 4096 --vcpus 4 \
  --osinfo detect=on,require=off \
  --machine q35 --boot uefi \
  --disk "path=$disk,format=qcow2,bus=virtio" --import \
  --network network=default,model=virtio \
  --cloud-init "user-data=$work/user-data" \
  --graphics none --noautoconsole
echo "created $NAME; wait for cloud-init, then run vm/test.sh"
