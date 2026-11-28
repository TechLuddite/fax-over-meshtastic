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

queue_fax() moves through four states, and each change of state is one
rename:

  1. The TIFF is rendered to <spool>/tmp/<name>.tif.
  2. The call file is written to <spool>/tmp/<name>.call.part, synced and
     renamed to <spool>/tmp/<name>.call.
  3. The TIFF is renamed to <spool>/fax-out/<name>.tif.
  4. The call file is renamed to <spool>/outgoing/<name>.call. From here
     Asterisk owns it and deletes it after the call.

A caller that passes `job` fixes <name>, and may call queue_fax() again with
the same `job` after the process ended at any point. The files on disk tell
which step was reached:

  - No TIFF in fax-out: step 3 was not reached and Asterisk has seen
    nothing. Staged files are deleted and the work starts again.
  - A TIFF in fax-out and a call file in tmp: step 3 was reached and step 4
    was not. The call file is renamed into outgoing.
  - A TIFF in fax-out and no call file in tmp: step 4 was reached. Nothing
    is done.

The call file therefore enters outgoing exactly once per `job`. The check
needs the TIFF to stay in fax-out for as long as the caller may ask again.
"""

import argparse
import os
import re
import secrets
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .addressing import dial_to_node_num, node_num_to_dial, node_num_to_id
from .framing import Message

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

# A caller's job name: the sender's dial number, a hyphen, and lower case
# letters, digits and hyphens. It becomes part of file names in the spool.
_JOB_NAME = re.compile(r"[0-9]{10}-[0-9a-z]+(-[0-9a-z]+)*")
MAX_JOB_CHARS = 80


@dataclass(frozen=True)
class QueuedFax:
    """The result of queue_fax().

    `state` is "queued" when this call rendered the fax and queued it,
    "resumed" when an earlier call with the same job had put the TIFF in
    place and this call queued the call file, and "already" when an earlier
    call had queued the call file and this call did nothing. `pages` is None
    unless the state is "queued".
    """
    tiff: Path
    call_file: Path
    pages: int | None
    state: str = "queued"


def _render(text: str, sender_name: str, sender: int, received: datetime,
            msg_id: str | None, missing: list[int] | None, path: Path, paper: str) -> int:
    """Render the pages to `path` with faxmesh.render and return the page count.

    faxmesh.render imports Pillow, so it is imported here and not at the top.
    The unit tests of the steps in queue_fax() replace this function and run
    with the standard library alone.
    """
    from .render import PageHeader, render
    header = PageHeader(sender_name=sender_name, sender_id=node_num_to_id(sender),
                        received=received, msg_id=msg_id, missing=missing)
    return render(text, header, path, paper=paper)


def _sync_file(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _sync_dirs(*folders: Path) -> None:
    """Flush renames and unlinks in `folders` to disk."""
    for folder in folders:
        _sync_file(folder)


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
              paper: str = "letter", job: str | None = None) -> QueuedFax:
    """Render `text` and queue one call that faxes it to the local machine.

    `spool` is Asterisk's spool directory. Its subdirectories outgoing, tmp
    and fax-out must exist on one filesystem, and Asterisk must be able to
    read the TIFF and to rewrite and delete the call file.

    `job` names the files. It must start with the sender's dial number and a
    hyphen, and the caller must use one `job` for one message only. A second
    call with the same `job` continues where the first one ended and never
    queues a second call file. See the module text. Without `job` the name
    is random and every call queues a fax.
    """
    # The round trip refuses node 0, the broadcast address and anything
    # outside the 32-bit range. A page from those would carry a REPLY
    # number that the dial plan rejects.
    dial = node_num_to_dial(sender)
    dial_to_node_num(dial)
    if not text.strip():
        raise ValueError("message text is empty")
    if job is None:
        name = f"{dial}-{secrets.token_hex(8)}"
    elif (len(job) <= MAX_JOB_CHARS and _JOB_NAME.fullmatch(job)
          and job.startswith(f"{dial}-")):
        name = job
    else:
        raise ValueError(f"job name cannot be used for sender {dial}: {job!r}")

    spool = Path(spool).resolve()
    tmp, fax_out, outgoing = spool / "tmp", spool / "fax-out", spool / "outgoing"
    tiff = fax_out / f"{name}.tif"
    staged_tiff = tmp / f"{name}.tif"
    partial_call = tmp / f"{name}.call.part"
    staged_call = tmp / f"{name}.call"
    call_file = outgoing / f"{name}.call"
    call_text = call_file_text(tiff)

    if job is not None and tiff.exists():
        # An earlier call reached step 3. The call file is in tmp, or it
        # went into outgoing.
        if not staged_call.exists():
            return QueuedFax(tiff=tiff, call_file=call_file, pages=None, state="already")
        os.replace(staged_call, call_file)
        _sync_dirs(outgoing, tmp)
        return QueuedFax(tiff=tiff, call_file=call_file, pages=None, state="resumed")

    staged = (staged_tiff, partial_call, staged_call)
    for leftover in staged:             # of an earlier call that ended early
        leftover.unlink(missing_ok=True)
    try:
        pages = _render(text, sender_name or "unnamed node", sender,
                        received or datetime.now(timezone.utc), msg_id, missing,
                        staged_tiff, paper)
        _sync_file(staged_tiff)
        with open(partial_call, "x", encoding="ascii") as handle:
            handle.write(call_text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(partial_call, staged_call)
        _sync_dirs(tmp)
    except Exception:
        # Nothing is in fax-out or outgoing yet. An exception that is not an
        # Exception, such as the one a stop signal raises, skips this, and
        # the next call with the same job deletes the files.
        for leftover in staged:
            leftover.unlink(missing_ok=True)
        raise
    try:
        os.replace(staged_tiff, tiff)
        _sync_dirs(fax_out, tmp)
        # Asterisk reads a call file as soon as it appears in outgoing, so
        # the file was written in full in tmp, and the TIFF it names is in
        # place.
        os.replace(staged_call, call_file)
    except Exception:
        # With a job name the files stay, and the next call with that name
        # continues from them. A random name is never asked for again.
        if job is None:
            for leftover in (staged_tiff, staged_call, tiff):
                leftover.unlink(missing_ok=True)
        raise
    _sync_dirs(outgoing, tmp)
    return QueuedFax(tiff=tiff, call_file=call_file, pages=pages, state="queued")


def queue_message(message: Message, *, spool: Path = DEFAULT_SPOOL,
                  sender_name: str | None = None, paper: str = "letter",
                  job: str | None = None) -> QueuedFax:
    """Queue a Message from faxmesh.framing.Reassembler. `job` as in queue_fax()."""
    return queue_fax(message.sender, message.text, spool=spool,
                     received=datetime.fromtimestamp(message.first_seen, timezone.utc),
                     sender_name=sender_name, msg_id=message.msg_id,
                     missing=message.missing or None, paper=paper, job=job)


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
