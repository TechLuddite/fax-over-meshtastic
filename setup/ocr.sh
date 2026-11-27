#!/usr/bin/env bash
# Install Tesseract OCR for the fax gateway on Debian 13 or Raspberry Pi OS.
#
# Input: the apt sources already configured on the machine. Output: the
# `tesseract` program and its English data at the versions pinned below.
# No apt source is added and nothing is downloaded outside apt.
#
# Run as a normal user with sudo rights. Safe to run again: apt does nothing
# when the pinned versions are installed.
#
# The versions are the ones Debian 13.7 on amd64 resolved on 2026-11-27. The
# "+b1" suffix marks a Debian rebuild for one architecture, so another
# architecture can carry a different suffix. apt then fails here and installs
# nothing. Set the variable to the version that `apt-cache policy` reports
# there, and record it.
set -euo pipefail

TESSERACT_VERSION=${FAXMESH_TESSERACT_VERSION:-5.5.0-1+b1}    # tesseract-ocr, libtesseract5
TESSDATA_VERSION=${FAXMESH_TESSDATA_VERSION:-1:4.1.0-2}       # tesseract-ocr-eng, tesseract-ocr-osd

[ "$(id -u)" -ne 0 ] || { echo "run as a normal user with sudo rights, not as root" >&2; exit 1; }

# tesseract-ocr-osd is not used. tesseract-ocr depends on it, so it is pinned
# with the rest.
sudo apt-get update --quiet
# Wait up to five minutes for another apt or dpkg run, such as
# unattended-upgrades, to release its lock.
sudo DEBIAN_FRONTEND=noninteractive apt-get install --quiet --yes --no-install-recommends \
  -o DPkg::Lock::Timeout=300 \
  "tesseract-ocr=$TESSERACT_VERSION" "libtesseract5=$TESSERACT_VERSION" \
  "tesseract-ocr-eng=$TESSDATA_VERSION" "tesseract-ocr-osd=$TESSDATA_VERSION"

echo "installed: $(tesseract --version 2>&1 | head -n 1)"
