"""Turn one received fax into mesh packets: the outbound path without a radio.

Input: the marker file that the [from-fax] dial plan in
asterisk/extensions.conf writes beside a received TIFF once ReceiveFAX has
returned. Output: the fax text as FX1 packets from faxmesh.framing, each
passed to a PacketSender together with the destination node number.

Steps: read and check the marker, take the destination from the dialled
digits (faxmesh.addressing), OCR each page (faxmesh.ocr), clean the text
(faxmesh.text), split it (faxmesh.framing), send each part.

Nothing in this module talks to a Meshtastic node. OutboxSender writes each
packet to a file. faxmesh.mesh.MeshSender sends each packet through a node,
and the --node option of the command line selects it.

The marker is the only thing this module reads from Asterisk. Its one line
must match a fixed pattern, and the TIFF it names must be the file with the
marker's own name beside it, so a marker cannot point this module at any
other path.
"""

import argparse
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from .addressing import dial_to_node_num, node_num_to_dial, node_num_to_id
from .framing import (DEFAULT_MAX_PARTS, DEFAULT_PAYLOAD_BYTES, MessageTooLong,
                      new_msg_id, split)
from .ocr import MAX_PAGES, ocr_tiff
from .text import clean

DEFAULT_OUTBOX = Path("/var/spool/asterisk/mesh-out")

MARKER_SUFFIX = ".done"
MAX_MARKER_BYTES = 256
# Must match the Set(FILE(...)=...) line in asterisk/extensions.conf.
_MARKER_RE = re.compile(
    r"FXM1 dial=([0-9]{10}) status=([A-Z_]{1,32}) pages=([0-9]{1,4}) "
    r"tiff=([0-9]{10}-[0-9A-Za-z.]{1,64}\.tif) end\n?")

MAX_TIFF_BYTES = 20 * 1024 * 1024
# Body bytes in one packet of DEFAULT_PAYLOAD_BYTES after the FX1 header.
_BODY_BYTES = DEFAULT_PAYLOAD_BYTES - len("FX1 ffffff 99/99\n")


class OutboundError(Exception):
    pass


@dataclass(frozen=True)
class Marker:
    dial: str
    status: str
    pages: int
    tiff: Path


class PacketSender(Protocol):
    def send(self, dest: int, payload: str) -> None:
        """Send one packet payload as a direct message to node `dest`."""


class OutboxSender:
    """Write each packet to its own file in `outbox`.

    A file is named <ten-digit destination>-<batch>-<sequence>.pkt and holds
    the payload bytes and nothing else. It is written under a .part name,
    synced, and renamed, so a reader that lists *.pkt sees only whole
    packets. Sorting the names of one batch gives the send order.
    """

    def __init__(self, outbox: Path):
        self.outbox = Path(outbox)
        self._batch = secrets.token_hex(6)
        self._sequence = 0
        self.written: list[Path] = []

    def send(self, dest: int, payload: str) -> None:
        data = payload.encode("ascii")
        self._sequence += 1
        name = f"{node_num_to_dial(dest)}-{self._batch}-{self._sequence:04d}"
        staged = self.outbox / f"{name}.part"
        final = self.outbox / f"{name}.pkt"
        try:
            with open(staged, "xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(staged, final)
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
        self.written.append(final)


@dataclass(frozen=True)
class SentFax:
    dest: int
    msg_id: str
    parts: int
    pages: int
    chars: int


def read_marker(path: Path) -> Marker:
    """Parse the marker at `path` and locate its TIFF in the same directory."""
    path = Path(path)
    if path.suffix != MARKER_SUFFIX:
        raise OutboundError(f"marker name must end in {MARKER_SUFFIX}: {path.name}")
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_MARKER_BYTES + 1)
    except OSError as error:
        raise OutboundError(f"cannot read marker {path}: {error}") from None
    try:
        match = _MARKER_RE.fullmatch(raw.decode("ascii"))
    except UnicodeDecodeError:
        match = None
    if not match:
        # Also the case while Asterisk is part way through writing the line.
        raise OutboundError(f"marker {path} is incomplete or malformed")
    dial, status, pages, tiff_name = match.groups()
    if tiff_name != path.stem + ".tif" or not tiff_name.startswith(dial + "-"):
        raise OutboundError(f"marker {path.name} names a different file: {tiff_name}")
    return Marker(dial=dial, status=status, pages=int(pages), tiff=path.with_name(tiff_name))


def process_fax(marker_path: Path, sender: PacketSender, *,
                max_pages: int = MAX_PAGES, max_parts: int = DEFAULT_MAX_PARTS,
                msg_id: str | None = None,
                ocr: Callable[..., list[str]] = ocr_tiff) -> SentFax:
    """OCR the fax that `marker_path` reports and send its text as packets.

    Raises OutboundError, OcrError, AddressError or MessageTooLong before the
    first packet is sent. An error from `sender` can leave earlier packets
    of the message sent.
    """
    marker = read_marker(marker_path)
    if marker.status != "SUCCESS":
        raise OutboundError(f"fax status is {marker.status}, not SUCCESS: {marker.tiff.name}")
    dest = dial_to_node_num(marker.dial)
    if not 1 <= marker.pages <= max_pages:
        raise OutboundError(f"marker reports {marker.pages} pages, allowed 1 to {max_pages}")

    try:
        info = os.lstat(marker.tiff)
    except OSError as error:
        raise OutboundError(f"cannot read {marker.tiff}: {error}") from None
    if not stat.S_ISREG(info.st_mode):
        raise OutboundError(f"{marker.tiff} is not a regular file")
    if info.st_size > MAX_TIFF_BYTES:
        raise OutboundError(f"{marker.tiff} is {info.st_size} bytes, more than {MAX_TIFF_BYTES}")

    page_texts = ocr(marker.tiff, max_pages=max_pages)
    text = clean("\n\n".join(page_texts))
    if not text:
        raise OutboundError(f"OCR found no text in {marker.tiff.name}")
    # The most text that max_parts packets can hold. split() applies the
    # exact limit, which is lower when a split falls before a space.
    limit = max_parts * _BODY_BYTES
    if len(text) > limit:
        raise MessageTooLong(f"fax text is {len(text)} characters, more than the "
                             f"{limit} that {max_parts} packets hold")
    msg_id = msg_id or new_msg_id()
    parts = split(text, msg_id=msg_id, max_parts=max_parts)
    for part in parts:
        sender.send(dest, part)
    return SentFax(dest=dest, msg_id=msg_id, parts=len(parts),
                   pages=len(page_texts), chars=len(text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="OCR one received fax and write its text as mesh packets to the "
                    "outbox, or send them through a Meshtastic node with --node.")
    parser.add_argument("marker", type=Path,
                        help=f"the {MARKER_SUFFIX} file Asterisk wrote beside the TIFF")
    parser.add_argument("--outbox", type=Path, default=DEFAULT_OUTBOX,
                        help=f"directory for the packet files (default {DEFAULT_OUTBOX})")
    parser.add_argument("--node", metavar="HOST:PORT",
                        help="send the packets through the Meshtastic node at this TCP "
                             "address and write no packet files")
    args = parser.parse_args(argv)
    if args.node is None:
        sent = process_fax(args.marker, OutboxSender(args.outbox))
        print(f"wrote {sent.parts} packets for node {node_num_to_dial(sent.dest)} "
              f"({node_num_to_id(sent.dest)}) to {args.outbox}: msg {sent.msg_id}, "
              f"{sent.pages} pages, {sent.chars} characters")
        return 0

    # Imported here so that the outbox path needs no Meshtastic library.
    from . import mesh
    try:
        host, port = mesh.parse_node(args.node)
    except argparse.ArgumentTypeError as error:
        parser.error(str(error))
    interface = mesh.connect(host, port)
    try:
        mesh_sender = mesh.MeshSender(interface)
        sent = process_fax(args.marker, mesh_sender)
    finally:
        interface.close()
    print(f"sent {sent.parts} packets to node {node_num_to_dial(sent.dest)} "
          f"({node_num_to_id(sent.dest)}) through {host}:{port}: msg {sent.msg_id}, "
          f"{sent.pages} pages, {sent.chars} characters, "
          f"{mesh_sender.acked} acknowledged by the destination, "
          f"{mesh_sender.implicit_acks} by another node")
    return 0


if __name__ == "__main__":
    sys.exit(main())
