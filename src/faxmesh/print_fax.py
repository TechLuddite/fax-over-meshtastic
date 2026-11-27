"""Queue a received mesh message as a fax to the local machine.

Input: the sender's node number and the message text, or a Message from
faxmesh.framing.Reassembler. Output: a TIFF from faxmesh.render in
<spool>/fax-out, and an Asterisk call file in <spool>/outgoing that points
at it. Asterisk's pbx_spool module reads the call file, calls the fax
machine endpoint and runs the [to-fax] context in asterisk/extensions.conf,
which sends the TIFF with SendFAX.

Nothing here talks to a Meshtastic node. The mesh receive side,
faxmesh.mesh, calls queue_message() with each Message it gets from the
Reassembler.

The call file holds only values built in this module: fixed keywords,
integers and the TIFF path. The message text and the sender name go into
the TIFF image and never into the call file, so no mesh input can add a
line to it.
"""

import argparse
import os
import secrets
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .addressing import dial_to_node_num, node_num_to_dial, node_num_to_id
from .framing import Message
from .render import PageHeader, render

DEFAULT_SPOOL = Path("/var/spool/asterisk")

# Must match asterisk/pjsip.conf and asterisk/extensions.conf.
CHANNEL = "PJSIP/fax-machine"
CONTEXT = "to-fax"
EXTENSION = "print"

# pbx_spool retries only while the call is not answered: busy, no answer or
# unreachable. MaxRetries is the number of retries after the first attempt.
MAX_RETRIES = 5
RETRY_SECONDS = 120
WAIT_SECONDS = 45


@dataclass(frozen=True)
class QueuedFax:
    tiff: Path
    call_file: Path
    pages: int


def call_file_text(tiff: Path, *, max_retries: int = MAX_RETRIES,
                   retry_seconds: int = RETRY_SECONDS,
                   wait_seconds: int = WAIT_SECONDS) -> str:
    """Return the call file that sends `tiff` to the fax machine."""
    path = str(tiff)
    if not tiff.is_absolute():
        raise ValueError(f"TIFF path must be absolute: {path!r}")
    # A call file is one "Key: value" per line, and Asterisk reads ";" as
    # the start of a comment.
    if any(ch in path for ch in "\r\n;") or not path.isprintable():
        raise ValueError(f"TIFF path cannot go in a call file: {path!r}")
    return (
        f"Channel: {CHANNEL}\n"
        f"Context: {CONTEXT}\n"
        f"Extension: {EXTENSION}\n"
        "Priority: 1\n"
        f"MaxRetries: {int(max_retries)}\n"
        f"RetryTime: {int(retry_seconds)}\n"
        f"WaitTime: {int(wait_seconds)}\n"
        f"Setvar: FAXFILE={path}\n"
    )


def queue_fax(sender: int, text: str, *, spool: Path = DEFAULT_SPOOL,
              received: datetime | None = None, sender_name: str | None = None,
              msg_id: str | None = None, missing: list[int] | None = None,
              paper: str = "letter") -> QueuedFax:
    """Render `text` and queue one call that faxes it to the local machine.

    `spool` is Asterisk's spool directory. Its subdirectories outgoing, tmp
    and fax-out must exist on one filesystem, and Asterisk must be able to
    read the TIFF and to rewrite and delete the call file.
    """
    # The round trip refuses node 0, the broadcast address and anything
    # outside the 32-bit range. A page from those would carry a REPLY
    # number that the dial plan rejects.
    dial = node_num_to_dial(sender)
    dial_to_node_num(dial)
    if not text.strip():
        raise ValueError("message text is empty")

    spool = Path(spool).resolve()
    name = f"{dial}-{secrets.token_hex(8)}"
    tiff = spool / "fax-out" / f"{name}.tif"
    staged_tiff = spool / "tmp" / f"{name}.tif"
    staged_call = spool / "tmp" / f"{name}.call"
    call_file = spool / "outgoing" / f"{name}.call"
    call_text = call_file_text(tiff)

    header = PageHeader(sender_name=sender_name or "unnamed node",
                        sender_id=node_num_to_id(sender),
                        received=received or datetime.now(timezone.utc),
                        msg_id=msg_id, missing=missing)
    try:
        pages = render(text, header, staged_tiff, paper=paper)
        os.replace(staged_tiff, tiff)
        # Asterisk reads a call file as soon as it appears in outgoing, so
        # the file is written in full elsewhere and then renamed into place.
        # The TIFF is in place before that rename.
        with open(staged_call, "x", encoding="ascii") as handle:
            handle.write(call_text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staged_call, call_file)
    except BaseException:
        for leftover in (staged_tiff, staged_call, tiff):
            leftover.unlink(missing_ok=True)
        raise
    return QueuedFax(tiff=tiff, call_file=call_file, pages=pages)


def queue_message(message: Message, *, spool: Path = DEFAULT_SPOOL,
                  sender_name: str | None = None, paper: str = "letter") -> QueuedFax:
    """Queue a Message from faxmesh.framing.Reassembler."""
    return queue_fax(message.sender, message.text, spool=spool,
                     received=datetime.fromtimestamp(message.first_seen, timezone.utc),
                     sender_name=sender_name, msg_id=message.msg_id,
                     missing=message.missing or None, paper=paper)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Queue the text on standard input as a fax to the local machine.")
    parser.add_argument("--sender", required=True, type=int,
                        help="sender node number in decimal")
    parser.add_argument("--sender-name", help="sender node name for the page header")
    parser.add_argument("--spool", type=Path, default=DEFAULT_SPOOL,
                        help=f"Asterisk spool directory (default {DEFAULT_SPOOL})")
    parser.add_argument("--paper", choices=("letter", "a4"), default="letter")
    args = parser.parse_args(argv)
    queued = queue_fax(args.sender, sys.stdin.read(), spool=args.spool,
                       sender_name=args.sender_name, paper=args.paper)
    print(f"queued {queued.call_file} for {queued.tiff}, {queued.pages} pages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
