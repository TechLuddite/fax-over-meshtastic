#!/usr/bin/env bash
# Install the packaged meshtasticd binary for the simulated mesh tests.
#
# For the fax-dev VM only. Do not run it on the host. Input: the
# network:Meshtastic:beta repository for Debian 13 on download.opensuse.org.
# Output: /usr/bin/meshtasticd at the version pinned below, with its system
# service stopped, disabled and masked. The tests start their own instances
# with a simulated radio (tests/mesh_link/run.sh). Nothing is built and no
# source tree is downloaded.
#
# What is checked before anything from that repository is installed:
#   1. The repository's Release.key is downloaded over HTTPS and must hold
#      exactly one primary key whose fingerprint equals KEY_FINGERPRINT.
#      Otherwise the script stops and adds no apt source.
#   2. The apt source names that one key file with Signed-By, so apt accepts
#      the repository's index only when that key signed it. The key is not
#      added to apt's shared keyring and signs for no other source.
#   3. An apt preference refuses every package from that host except
#      meshtasticd at MESHTASTICD_VERSION.
#
# The key is the OBS key of the whole "network" project, user ID
# "network OBS Project". It is not specific to Meshtastic. The fingerprint was
# read on 2026-11-27 in fax-dev from two places that served the same key:
#   https://download.opensuse.org/repositories/network:/Meshtastic:/beta/Debian_13/Release.key
#   https://build.opensuse.org/projects/network:Meshtastic:beta/signing_keys/download?kind=gpg
# openSUSE runs both hosts, so this is a pin on first use. No source outside
# openSUSE was found to confirm the fingerprint.
#
# Run as a normal user with sudo rights. Safe to run again.
set -euo pipefail

KEY_FINGERPRINT=426AA6B0285C2096B70D9FC2528423A469A77D9A
# The version Debian 13.8 on amd64 resolved on 2026-11-27. The repository
# keeps only its newest build, so this pin fails once a newer one is
# published. Set the variable to the new version then, and record it.
MESHTASTICD_VERSION=${FAXMESH_MESHTASTICD_VERSION:-2.7.26.61~obs54e0d8d~beta}

REPO_HOST=download.opensuse.org
REPO_URL=https://$REPO_HOST/repositories/network:/Meshtastic:/beta/Debian_13/
KEYRING=/etc/apt/keyrings/meshtastic-obs.gpg
SOURCE=/etc/apt/sources.list.d/meshtastic-obs.sources
PREFERENCE=/etc/apt/preferences.d/meshtastic-obs
POLICY=/usr/sbin/policy-rc.d

[ "$(id -u)" -ne 0 ] || { echo "run as a normal user with sudo rights, not as root" >&2; exit 1; }

apt_install() {
  # Wait up to five minutes for another apt or dpkg run to release its lock.
  sudo DEBIAN_FRONTEND=noninteractive apt-get install --quiet --yes --no-install-recommends \
    -o DPkg::Lock::Timeout=300 "$@"
}

sudo apt-get update --quiet
apt_install ca-certificates curl gpg

work=$(mktemp -d)
made_policy=
cleanup() {
  rm -rf "$work"
  [ -z "$made_policy" ] || sudo rm -f "$POLICY"
}
trap cleanup EXIT

curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$work/Release.key" "${REPO_URL}Release.key"
# --show-keys reads the file and imports nothing. In the colon format a "pub"
# record is a primary key and the "fpr" record after it is its fingerprint.
listing=$(gpg --homedir "$work" --batch --show-keys --with-colons "$work/Release.key")
primaries=$(grep -c '^pub:' <<<"$listing" || true)
found=$(awk -F: '$1 == "pub" {want = 1; next} want && $1 == "fpr" {print $10; want = 0}' <<<"$listing")
if [ "$primaries" != 1 ] || [ "$found" != "$KEY_FINGERPRINT" ]; then
  echo "repository key does not match the pin: $primaries primary key(s), fingerprint(s):" >&2
  echo "${found:-none}" >&2
  echo "expected $KEY_FINGERPRINT. Nothing was installed." >&2
  exit 1
fi
echo "repository key fingerprint matches the pin: $found"

gpg --homedir "$work" --batch --dearmor --output "$work/keyring.gpg" "$work/Release.key"
sudo install -d -m 0755 /etc/apt/keyrings
sudo install -m 0644 "$work/keyring.gpg" "$KEYRING"

sudo tee "$SOURCE" >/dev/null <<EOF
Types: deb
URIs: $REPO_URL
Suites: /
Signed-By: $KEYRING
EOF

# The repository also holds other packages, and the key signs every
# repository of the OBS "network" project. Refuse all of them but one.
sudo tee "$PREFERENCE" >/dev/null <<EOF
Package: *
Pin: origin $REPO_HOST
Pin-Priority: -1

Package: meshtasticd
Pin: version $MESHTASTICD_VERSION
Pin-Priority: 990
EOF

sudo apt-get update --quiet

# The package's postinst enables and starts meshtasticd.service with the
# default config. Forbid service starts for the length of the install, then
# disable and mask the unit.
if [ ! -e "$POLICY" ]; then
  printf '#!/bin/sh\nexit 101\n' | sudo tee "$POLICY" >/dev/null
  sudo chmod 0755 "$POLICY"
  made_policy=1
fi
apt_install "meshtasticd=$MESHTASTICD_VERSION"
sudo systemctl disable --now meshtasticd.service >/dev/null 2>&1 || true
sudo systemctl mask meshtasticd.service >/dev/null 2>&1

state=$(systemctl is-active meshtasticd.service || true)
[ "$state" = inactive ] || [ "$state" = failed ] \
  || { echo "meshtasticd.service is $state, expected inactive" >&2; exit 1; }
! pgrep -x meshtasticd >/dev/null \
  || { echo "a meshtasticd process is running after the install" >&2; exit 1; }

echo "installed: meshtasticd $(dpkg-query -W -f '${Version}' meshtasticd), system service masked"
