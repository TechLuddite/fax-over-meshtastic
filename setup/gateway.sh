#!/usr/bin/env bash
# Install the gateway daemon and the two service units on Debian 13 or
# Raspberry Pi OS.
#
# Input: this repository, Asterisk from setup/asterisk.sh, Tesseract from
# setup/ocr.sh, and uv for the Python packages pinned in uv.lock.
# Output:
#   - the system users "asterisk" and "faxmesh" and the group "faxspool",
#     with both users as members,
#   - the spool directories fax, fax/failed, fax-out, outgoing and tmp owned
#     by asterisk:faxspool with mode 2770, so that both services can use
#     them and no other user can,
#   - /etc/asterisk/logger.conf, which sends Asterisk's log to its standard
#     output and so to the journal,
#   - the code in /opt/faxmesh, owned by root, with the locked packages of
#     the "mesh" group in /opt/faxmesh/.venv on the system Python,
#   - /etc/faxmesh/gateway.env, when it does not exist yet,
#   - faxmesh-asterisk.service and faxmesh-gateway.service in
#     /etc/systemd/system.
# It does not enable or start the services. The last lines it prints say how.
#
# Run as a normal user with sudo rights, after setup/asterisk.sh and
# setup/ocr.sh. Safe to run again: users, directories and files are created
# or replaced in place, and gateway.env is kept.
set -euo pipefail

SPOOL_DIR=/var/spool/asterisk
INSTALL_DIR=/opt/faxmesh
UNIT_DIR=/etc/systemd/system
UV=${UV:-$HOME/.local/bin/uv}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)

[ "$(id -u)" -ne 0 ] || { echo "run as a normal user with sudo rights, not as root" >&2; exit 1; }
[ -x /usr/sbin/asterisk ] || { echo "Asterisk is not installed, run setup/asterisk.sh" >&2; exit 1; }
command -v tesseract >/dev/null || { echo "Tesseract is not installed, run setup/ocr.sh" >&2; exit 1; }
[ -x "$UV" ] || { echo "uv is not at $UV, set UV to its path" >&2; exit 1; }

# --- users and the shared group ----------------------------------------------
getent group faxspool >/dev/null || sudo groupadd --system faxspool
for user in asterisk faxmesh; do
  getent passwd "$user" >/dev/null \
    || sudo useradd --system --user-group --no-create-home --home-dir /nonexistent \
                    --shell /usr/sbin/nologin "$user"
  sudo usermod --append --groups faxspool "$user"
done

# --- spool -----------------------------------------------------------------
# The setgid bit gives every new file the group faxspool. fax: TIFFs and
# markers from Asterisk, read and deleted by the daemon. fax/failed: faxes
# the daemon could not send. fax-out, tmp, outgoing: TIFFs and call files
# from the daemon, read by Asterisk.
for dir in fax fax/failed fax-out outgoing tmp; do
  sudo install -d -o asterisk -g faxspool -m 2770 "$SPOOL_DIR/$dir"
done

# --- Asterisk log ------------------------------------------------------------
# With "asterisk -f" under systemd the console channel is the unit's
# standard output, which the journal stores.
sudo tee /etc/asterisk/logger.conf >/dev/null <<'CONF'
; Written by setup/gateway.sh.
[general]

[logfiles]
console => notice,warning,error,verbose(3)
CONF

# --- the code and its packages ---------------------------------------------
# The packages are installed as the current user and the tree is then given
# to root, so neither service can change the code it runs.
sudo install -d -o "$(id -un)" -g "$(id -gn)" -m 0755 "$INSTALL_DIR"
sudo chown -R "$(id -un):$(id -gn)" "$INSTALL_DIR"
rm -rf "$INSTALL_DIR/src"
mkdir -p "$INSTALL_DIR/src"
cp -r "$repo/src/faxmesh" "$INSTALL_DIR/src/"
find "$INSTALL_DIR/src" -name __pycache__ -prune -exec rm -rf {} +
cp "$repo/pyproject.toml" "$repo/uv.lock" "$INSTALL_DIR/"
# The system Python, so the environment does not point into a home
# directory, which the services cannot read. Files are copied, not linked
# from the user's cache.
(cd "$INSTALL_DIR" && UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy \
  "$UV" sync --locked --no-dev --group mesh --python /usr/bin/python3 --quiet)
sudo chown -R root:root "$INSTALL_DIR"
sudo chmod -R go+rX,go-w "$INSTALL_DIR"

# --- daemon options ----------------------------------------------------------
sudo install -d -m 0755 /etc/faxmesh
if [ ! -e /etc/faxmesh/gateway.env ]; then
  sudo tee /etc/faxmesh/gateway.env >/dev/null <<'CONF'
# Options of "python -m faxmesh.gateway", read by faxmesh-gateway.service.
# --node is the TCP API of the Meshtastic node.
FAXMESH_GATEWAY_ARGS=--node 127.0.0.1:4403
CONF
fi

# --- units -------------------------------------------------------------------
sudo install -m 0644 "$repo/systemd/faxmesh-asterisk.service" \
                     "$repo/systemd/faxmesh-gateway.service" "$UNIT_DIR/"
sudo systemctl daemon-reload

echo "installed: faxmesh-asterisk.service and faxmesh-gateway.service, not enabled"
echo "start them with: sudo systemctl enable --now faxmesh-asterisk.service faxmesh-gateway.service"
