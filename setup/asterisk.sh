#!/usr/bin/env bash
# Build and install Asterisk for the fax gateway on Debian 13 or Raspberry Pi OS.
#
# Input: a pinned Asterisk source release and a pinned pjproject tarball,
# each checked against a SHA256 below before anything is unpacked.
# Output: Asterisk in /usr with only the modules that fax receive and fax
# send over SIP need, the config from asterisk/ in /etc/asterisk, and the
# spool directories. It does not create a service or start Asterisk.
#
# Run as a normal user with sudo rights. Safe to run again: the build is
# skipped when the installed version matches the pin and every module in
# MODULES is installed, and the config is copied every time. Set
# FAXMESH_REBUILD=1 to force a build.
set -euo pipefail

ASTERISK_VERSION=22.12.0
# Published in asterisk-22.12.0.sha256 on the download site, read 2026-11-27.
ASTERISK_SHA256=f8b2ba98aac6c4ff3376bc0a2868bea6ed577ca684efb7ec739ae6e8ce6e35e2
ASTERISK_URL=https://downloads.asterisk.org/pub/telephony/asterisk/asterisk-$ASTERISK_VERSION.tar.gz

# Asterisk bundles pjproject by downloading it during the build and checking
# it against an MD5 shipped in the Asterisk tarball. This script downloads it
# first and checks a SHA256, then the build reads it from the cache directory.
# The project publishes no SHA256 for this file. The value below was computed
# on 2026-11-27 from a download whose MD5 matched the one in the verified
# Asterisk tarball. It must match PJPROJECT_VERSION in third-party/versions.mak.
PJPROJECT_VERSION=2.17
PJPROJECT_SHA256=04b2eb1f0f01aa0ad1945b167171843448a51aa6b7c3e806496d434f13a112b7
PJPROJECT_URL=https://raw.githubusercontent.com/asterisk/third-party/master/pjproject/$PJPROJECT_VERSION/pjproject-$PJPROJECT_VERSION.tar.bz2

BUILD_DIR=${FAXMESH_BUILD_DIR:-$HOME/.cache/faxmesh-build}
SPOOL_DIR=/var/spool/asterisk
MODULE_DIR=/usr/lib/asterisk/modules
ASTERISK=/usr/sbin/asterisk   # not on PATH for a normal user on Debian
here=$(cd "$(dirname "$0")" && pwd)

# Everything else stays disabled. Dependencies of these are enabled by
# menuselect.
MODULES=(
  chan_pjsip res_pjsip res_pjsip_session res_pjsip_sdp_rtp
  res_pjsip_endpoint_identifier_ip res_pjsip_caller_id
  res_geolocation res_statsd            # res_pjsip does not load without these
  res_sorcery_config res_sorcery_memory res_rtp_asterisk res_timing_timerfd
  res_fax res_fax_spandsp
  codec_ulaw codec_alaw
  pbx_config app_verbose res_clioriginate
  pbx_spool                             # reads call files from <spool>/outgoing
  func_env                              # FILE(), writes the fax marker file
)

[ "$(id -u)" -ne 0 ] || { echo "run as a normal user with sudo rights, not as root" >&2; exit 1; }

fetch() {  # fetch URL SHA256 DEST
  local url=$1 sum=$2 dest=$3
  if ! echo "$sum  $dest" | sha256sum --check --status 2>/dev/null; then
    curl --fail --silent --show-error --location --proto '=https' --output "$dest.part" "$url"
    echo "$sum  $dest.part" | sha256sum --check --status \
      || { echo "SHA256 mismatch for $url" >&2; rm -f "$dest.part"; exit 1; }
    mv "$dest.part" "$dest"
  fi
}

installed_version() {
  [ -x "$ASTERISK" ] && "$ASTERISK" -V | awk '{print $2}' || true
}

# True when every module in MODULES is installed. A module added to the list
# after an earlier run makes this false, and the script builds again.
modules_installed() {
  local module
  for module in "${MODULES[@]}"; do
    [ -f "$MODULE_DIR/$module.so" ] || return 1
  done
}

sudo apt-get update --quiet
# Wait up to five minutes for another apt or dpkg run, such as
# unattended-upgrades, to release its lock.
sudo DEBIAN_FRONTEND=noninteractive apt-get install --quiet --yes --no-install-recommends \
  -o DPkg::Lock::Timeout=300 \
  build-essential bzip2 ca-certificates curl patch pkg-config \
  libedit-dev libjansson-dev libsqlite3-dev libssl-dev libxml2-dev libxslt1-dev uuid-dev \
  libspandsp-dev libtiff-dev

if [ "$(installed_version)" != "$ASTERISK_VERSION" ] || ! modules_installed \
   || [ -n "${FAXMESH_REBUILD:-}" ]; then
  mkdir -p "$BUILD_DIR/externals"
  fetch "$ASTERISK_URL" "$ASTERISK_SHA256" "$BUILD_DIR/asterisk-$ASTERISK_VERSION.tar.gz"
  fetch "$PJPROJECT_URL" "$PJPROJECT_SHA256" \
        "$BUILD_DIR/externals/pjproject-$PJPROJECT_VERSION.tar.bz2"

  src=$BUILD_DIR/asterisk-$ASTERISK_VERSION
  rm -rf "$src"
  tar -xzf "$BUILD_DIR/asterisk-$ASTERISK_VERSION.tar.gz" -C "$BUILD_DIR"
  grep -qx "PJPROJECT_VERSION=$PJPROJECT_VERSION" "$src/third-party/versions.mak" \
    || { echo "pjproject pin does not match third-party/versions.mak" >&2; exit 1; }

  cd "$src"
  ./configure --with-pjproject-bundled --with-externals-cache="$BUILD_DIR/externals" \
              --without-jansson-bundled --without-libjwt-bundled
  make menuselect.makeopts
  menuselect/menuselect --disable-all menuselect.makeopts
  for module in "${MODULES[@]}"; do
    menuselect/menuselect --enable "$module" menuselect.makeopts
  done
  # Fail here, not at run time, if a module could not be enabled.
  for module in "${MODULES[@]}"; do
    if grep -E '^MENUSELECT_[A-Z_]+=' menuselect.makeopts | grep -vE '^MENUSELECT_(BUILD_DEPS|DEPSFAILED)=' | grep -qw "$module"; then
      echo "menuselect left $module disabled, a build dependency is missing" >&2
      exit 1
    fi
  done
  make -j"$(nproc)"
  sudo make install
  cd "$here"
fi

sudo install -d -m 0755 /etc/asterisk
sudo install -m 0644 "$here"/../asterisk/*.conf /etc/asterisk/
# fax: received TIFFs. fax-out: TIFFs to send. outgoing: call files, read by
# pbx_spool. tmp: where a call file is written before it is renamed into
# outgoing. Those four must be on one filesystem. mesh-out: packet files
# written by faxmesh.outbound. An existing directory is left as it is,
# because setup/gateway.sh gives four of them another owner and mode.
for dir in fax fax-out outgoing tmp mesh-out; do
  [ -d "$SPOOL_DIR/$dir" ] || sudo install -d -m 0755 "$SPOOL_DIR/$dir"
done

echo "installed: $("$ASTERISK" -V)"
