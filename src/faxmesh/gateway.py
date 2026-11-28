"""The gateway daemon: one process, one connection to the Meshtastic node.

Input: the marker files that Asterisk writes into <spool>/fax beside each
received TIFF, and the text packets that the node delivers. Output: mesh
packets sent through faxmesh.mesh.MeshSender, and faxes queued to the local
machine through faxmesh.print_fax.

A Meshtastic node serves one TCP client at a time, so this process holds the
connection for both directions. Every piece of work is recorded in a file
under the state directory before it starts, and a restart continues from
those files.

Fax to mesh, one fax per marker:

  1. A marker older than `settle` seconds is passed to
     faxmesh.outbound.process_fax with a sender that collects the packets.
     The packets, the message ID and the destination are written to
     <state>/outbound/<marker name>.json. Nothing has been sent yet.
  2. One packet is sent per pass. After each acknowledgement the count of
     sent packets is written to the job file. A restart sends the remaining
     packets with the same message ID. A packet whose acknowledgement was
     not recorded is sent again, and the receiving gateway drops it as a
     duplicate part.
  3. A failed send is tried again after a delay that doubles from
     `retry_base` up to `retry_cap` seconds. After `max_attempts` failures
     in a row the fax is failed.
  4. After the last acknowledgement the TIFF, the marker and the job file
     are deleted, in that order.
  5. A fax that fails (bad marker, fax status not SUCCESS, OCR error, text
     too long, no acknowledgement after every retry) is moved with its
     marker to <spool>/fax/failed, beside a .reason file. It is not deleted.

  Faxes to one destination are sent in the order of their markers, and a
  fax that waits for a retry holds back later faxes to the same destination.

Mesh to fax:

  1. JournalReassembler writes each accepted FX1 part to
     <state>/pending/<sender>-<message ID>.json. A restart feeds the stored
     parts back into a new Reassembler.
  2. A whole message is written to <state>/inbox by the handler, in the
     thread that received the last part. A message whose key is already in
     inbox or done is dropped.
  3. The main loop passes each inbox entry to faxmesh.print_fax, then
     creates <state>/done/<key> and deletes the entry. Before the first
     call it records a job name in the entry: the key, a hyphen and eight
     random hex digits. print_fax names its files after the job and never
     queues a second call file for one job. After a restart the entry is
     passed to print_fax again with the same job name, and print_fax reads
     from its files which step it had reached.
  4. An entry that print_fax refuses `PRINT_ATTEMPTS` times is moved to
     <state>/unprinted.

Only connect_and_run() imports the Meshtastic library. Gateway imports
faxmesh.outbound and faxmesh.print_fax only when no replacement is passed
in, so the unit tests run it with the Python standard library alone.
"""

import argparse
import json
import os
import re
import secrets
import signal
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import mesh
from .addressing import dial_to_node_num, node_num_to_dial, node_num_to_id
from .framing import Message, Reassembler

DEFAULT_SPOOL = Path("/var/spool/asterisk")
DEFAULT_STATE = Path("/var/lib/faxmesh")

# The names asterisk/extensions.conf gives a marker: dialled digits, a
# hyphen and the channel's unique ID.
_MARKER_NAME = re.compile(r"([0-9]{10})-[0-9A-Za-z.]{1,64}\.done")
_FX1_ID = re.compile(r"FX1 ([0-9a-f]{6}) ")

SETTLE_SECONDS = 2.0            # age of a marker before it is read
RETRY_BASE = 30.0               # seconds before the first retry of a send
RETRY_CAP = 900.0               # longest delay between two retries
MAX_ATTEMPTS = 8                # failed sends in a row before a fax is failed
PRINT_ATTEMPTS = 5              # print_fax errors before a message is set aside
DONE_KEEP = 24 * 3600.0         # seconds a finished message key is remembered
IDLE_SECONDS = 1.0              # pause of the main loop when nothing was done
MAX_REASON_CHARS = 300

CONNECTION_LOST_TOPIC = "meshtastic.connection.lost"


def write_json(path: Path, data: dict) -> None:
    """Replace `path` with `data`. A reader sees the old or the new file."""
    staged = path.with_name(path.name + ".part")
    with open(staged, "w", encoding="ascii") as handle:
        json.dump(data, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(staged, path)
    sync_dir(path.parent)


def read_json(path: Path) -> dict | None:
    """Return the object in `path`, or None when it is missing or not JSON."""
    try:
        with open(path, encoding="ascii") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def sync_dir(folder: Path) -> None:
    """Flush a rename or an unlink in `folder` to disk."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def backoff(failures: int, base: float = RETRY_BASE, cap: float = RETRY_CAP) -> float:
    """Seconds to wait after the given number of failures in a row."""
    return min(cap, base * 2 ** max(0, min(failures, 32) - 1))


class Prepared:
    """PacketSender that keeps the packets of one fax instead of sending them."""

    def __init__(self):
        self.dest: int | None = None
        self.parts: list[str] = []

    def send(self, dest: int, payload: str) -> None:
        self.dest = dest
        self.parts.append(payload)


def prepare_fax(marker: Path, **options) -> dict:
    """OCR and split the fax of `marker`. Returns the fields of a job file.

    `options` go to faxmesh.outbound.process_fax.
    """
    from .outbound import process_fax     # imports Pillow through faxmesh.ocr
    collected = Prepared()
    sent = process_fax(marker, collected, **options)
    return {"dest": sent.dest, "msg_id": sent.msg_id, "parts": collected.parts}


class JournalReassembler(Reassembler):
    """A Reassembler whose unfinished messages are also kept on disk.

    add() stores every accepted FX1 part in <folder>/<key>.json, where the
    key is the sender's dial number and the message ID. `is_done(key)` is
    asked first, and a part of a finished message is dropped. restore()
    feeds the stored parts of every file back in and returns the messages
    that became whole. The owner deletes a file with forget() once the
    message is stored elsewhere.
    """

    def __init__(self, folder: Path, is_done: Callable[[str], bool], **kwargs):
        super().__init__(**kwargs)
        self.folder = Path(folder)
        self.is_done = is_done

    @staticmethod
    def key(sender: int, msg_id: str) -> str:
        return f"{node_num_to_dial(sender)}-{msg_id}"

    def add(self, sender: int, payload: str, now: float) -> Message | None:
        match = _FX1_ID.match(payload)
        if match is None:
            return super().add(sender, payload, now)
        key = self.key(sender, match.group(1))
        if self.is_done(key):
            self.last_refusal = None
            return None
        message = super().add(sender, payload, now)
        if message is not None or self.last_refusal is None:
            # Stored, a duplicate, or the last part. The last part is written
            # too, so that a restart before the handler has stored the whole
            # message finds every part.
            path = self.folder / f"{key}.json"
            entry = read_json(path) or {"sender": sender, "first_seen": now, "payloads": []}
            if payload not in entry["payloads"]:
                entry["payloads"].append(payload)
                write_json(path, entry)
        return message

    def restore(self) -> list[Message]:
        whole = []
        for path in sorted(self.folder.glob("*.json")):
            entry = read_json(path)
            try:
                sender, first_seen = int(entry["sender"]), float(entry["first_seen"])
                payloads = [str(payload) for payload in entry["payloads"]]
            except (TypeError, KeyError, ValueError):
                path.unlink(missing_ok=True)
                continue
            for payload in payloads:
                message = super().add(sender, payload, first_seen)
                if message is not None:
                    whole.append(message)
        return whole

    def forget(self, key: str) -> None:
        (self.folder / f"{key}.json").unlink(missing_ok=True)


class Gateway:
    """The work of the daemon, on an open interface to the node.

    start() prepares the state directory and restores unfinished messages.
    on_packet() takes each text packet the node delivers, from any thread.
    step() does one pass of the main loop and returns True when it did
    something, so that the caller pauses only when it returns False.

    `prepare` turns a marker path into the fields of a job file and raises
    on a fax that cannot be sent. `queue` has the signature of
    faxmesh.print_fax.queue_message. `sender` is a PacketSender that raises
    MeshSendError. The defaults are faxmesh.outbound, faxmesh.print_fax and
    a MeshSender on `interface`.
    """

    def __init__(self, interface: Any, *, spool: Path = DEFAULT_SPOOL,
                 state: Path = DEFAULT_STATE, paper: str = "letter",
                 prepare: Callable[[Path], dict] | None = None,
                 queue: Callable[..., Any] | None = None,
                 sender: Any = None,
                 ack_timeout: float = mesh.DEFAULT_ACK_TIMEOUT,
                 settle: float = SETTLE_SECONDS, retry_base: float = RETRY_BASE,
                 retry_cap: float = RETRY_CAP, max_attempts: int = MAX_ATTEMPTS,
                 done_keep: float = DONE_KEEP,
                 clock: Callable[[], float] = time.time,
                 log: Callable[[str], Any] = lambda line: None):
        self.interface = interface
        self.spool = Path(spool).resolve()
        self.state = Path(state).resolve()
        self.paper = paper
        self.prepare = prepare or prepare_fax
        self._queue = queue
        self.sender = sender or mesh.MeshSender(interface, ack_timeout=ack_timeout)
        self.own = mesh.local_node_num(interface)
        self.settle = settle
        self.retry_base = retry_base
        self.retry_cap = retry_cap
        self.max_attempts = max_attempts
        self.done_keep = done_keep
        self.clock = clock
        self.log = log
        self.fax_dir = self.spool / "fax"
        self.failed_dir = self.fax_dir / "failed"
        self.jobs = self.state / "outbound"
        self.pending = self.state / "pending"
        self.inbox = self.state / "inbox"
        self.done = self.state / "done"
        self.unprinted = self.state / "unprinted"
        self.receiver: mesh.MeshReceiver | None = None
        self._warned: set[str] = set()
        self._last_prune = 0.0

    # --- start ---------------------------------------------------------------

    def start(self) -> None:
        for folder in (self.jobs, self.pending, self.inbox, self.done, self.unprinted):
            folder.mkdir(parents=True, exist_ok=True)
            for leftover in folder.glob("*.part"):
                leftover.unlink(missing_ok=True)
        reassembler = JournalReassembler(
            self.pending, self._seen, max_parts=mesh.DEFAULT_MAX_PARTS,
            max_pending=mesh.MAX_PENDING_MESSAGES,
            max_pending_per_sender=mesh.MAX_PENDING_PER_SENDER)
        self.receiver = mesh.MeshReceiver(self.own, self._store_message,
                                          reassembler=reassembler, clock=self.clock,
                                          log=self.log)
        restored = len(list(self.pending.glob("*.json")))
        for message in reassembler.restore():
            self._store_message(message)
        if restored:
            self.log(f"restored the stored parts of {restored} unfinished messages")

    def on_packet(self, packet: Any) -> None:
        self.receiver.on_packet(packet)

    def step(self) -> bool:
        self.receiver.tick()
        worked = self._print_one()
        worked = self._send_one() or worked
        self._prune()
        return worked

    # --- mesh to fax ---------------------------------------------------------

    def _seen(self, key: str) -> bool:
        return (self.inbox / f"{key}.json").exists() or (self.done / key).exists()

    def _store_message(self, message: Message) -> None:
        """Handler of the MeshReceiver: write one whole message to the inbox."""
        dial = node_num_to_dial(message.sender)
        if message.msg_id is None:
            key = f"{dial}-p{time.time_ns():x}"     # a plain message has no ID
        else:
            key = f"{dial}-{message.msg_id}"
        if message.msg_id is not None and self._seen(key):
            self.log(f"dropped message {key}: already stored or printed")
        else:
            write_json(self.inbox / f"{key}.json", {
                "sender": message.sender, "msg_id": message.msg_id, "text": message.text,
                "first_seen": message.first_seen, "missing": message.missing,
                "job": _new_job_name(key)})
            self.log(f"stored message {key}, {len(message.text)} characters"
                     + ("" if message.complete else f", missing parts {message.missing}"))
        if message.msg_id is not None:
            self.receiver.reassembler.forget(key)

    def _mark_done(self, key: str, entry_path: Path) -> None:
        (self.done / key).touch()
        sync_dir(self.done)
        entry_path.unlink(missing_ok=True)
        sync_dir(self.inbox)

    def _print_one(self) -> bool:
        """Queue the oldest inbox entry that is due as a fax."""
        now = self.clock()
        for path in sorted(self.inbox.glob("*.json"), key=_age_key):
            key = path.stem
            entry = read_json(path)
            try:
                message = Message(sender=int(entry["sender"]), msg_id=entry["msg_id"],
                                  text=str(entry["text"]),
                                  first_seen=float(entry["first_seen"]),
                                  missing=[int(part) for part in entry["missing"]])
                dial = node_num_to_dial(message.sender)
            except (TypeError, KeyError, ValueError):
                self.log(f"dropped inbox entry {key}: not readable")
                path.unlink(missing_ok=True)
                return True
            if (self.done / key).exists():
                path.unlink(missing_ok=True)
                return True
            if now < float(entry.get("not_before", 0.0)) <= now + self.retry_cap:
                continue

            job = entry.get("job")
            if not (isinstance(job, str) and job.startswith(f"{key}-")):
                # An entry without a job name has never been passed to
                # print_fax by this code. The name is on disk before the
                # first call.
                job = entry["job"] = _new_job_name(key)
                write_json(path, entry)
            try:
                queued = self._queue_message(message, job)
            except Exception as error:
                failures = int(entry.get("failures", 0)) + 1
                reason = f"{type(error).__name__}: {str(error)[:MAX_REASON_CHARS]}"
                if failures >= PRINT_ATTEMPTS:
                    self.log(f"message {key} set aside in {self.unprinted} after "
                             f"{failures} errors: {reason}")
                    os.replace(path, self.unprinted / path.name)
                    (self.done / key).touch()
                    return True
                entry["failures"] = failures
                entry["not_before"] = now + backoff(failures, self.retry_base, self.retry_cap)
                write_json(path, entry)
                self.log(f"message {key} not queued, error {failures} of "
                         f"{PRINT_ATTEMPTS}: {reason}")
                return True
            self._mark_done(key, path)
            state = queued.state
            if state == "already":
                self.log(f"message {key} was queued before the restart, not queued again")
                return True
            pages = "the TIFF from before the restart" if state == "resumed" \
                else f"{queued.pages} pages"
            self.log(f"queued {queued.call_file} for {queued.tiff}, {pages}, "
                     f"from {dial} ({node_num_to_id(message.sender)}), "
                     f"msg {message.msg_id or 'none'}, {len(message.text)} characters"
                     + ("" if message.complete else f", missing parts {message.missing}"))
            return True
        return False

    def _queue_message(self, message: Message, job: str) -> Any:
        queue = self._queue
        if queue is None:
            from .print_fax import queue_message as queue
        return queue(message, spool=self.spool, paper=self.paper, job=job,
                     sender_name=mesh.sender_name(self.interface, message.sender))

    # --- fax to mesh ---------------------------------------------------------

    def _markers(self) -> list[Path] | None:
        """Return the markers in the spool, oldest first, or None on an error."""
        found = []
        try:
            names = os.listdir(self.fax_dir)
        except OSError as error:
            self._warn("spool", f"cannot list {self.fax_dir}: {error}")
            return None
        for name in names:
            if not _MARKER_NAME.fullmatch(name):
                continue
            path = self.fax_dir / name
            try:
                if stat.S_ISREG(os.lstat(path).st_mode):
                    found.append(path)
            except OSError:
                continue
        return sorted(found, key=_age_key)

    def _warn(self, key: str, line: str) -> None:
        """Log `line` once per key, so a standing fault does not fill the log."""
        if key not in self._warned:
            self._warned.add(key)
            self.log(line)

    def _send_one(self) -> bool:
        """Do one unit of work on the oldest fax that is due.

        One unit is: prepare a new fax, send one packet, delete a sent fax,
        or move a failed fax.
        """
        now = self.clock()
        markers = self._markers()
        if markers is None:
            return False        # job files stay, their markers may still exist
        stems = {marker.stem for marker in markers}
        for job_path in self.jobs.glob("*.json"):
            if job_path.stem not in stems:
                job_path.unlink(missing_ok=True)    # its marker is gone: finished
        waiting: set[str] = set()                   # destinations held back
        for marker in markers:
            stem = marker.stem
            dial = stem[:10]
            if dial in waiting:
                continue
            job_path = self.jobs / f"{stem}.json"
            if not job_path.exists():
                try:
                    if now - marker.stat().st_mtime < self.settle:
                        waiting.add(dial)
                        continue
                except OSError:
                    continue
                write_json(job_path, self._new_job(marker))
                return True
            job = read_json(job_path)
            if not _job_ok(job):
                # Sending it again could print it twice at the far end.
                job = {"failed": "the job file is not readable, the fax was not sent again"}
            if "failed" in job:
                if not self._move_failed(stem, str(job["failed"])):
                    waiting.add(dial)
                    continue
                return True
            parts, sent = job["parts"], job["sent"]
            if sent >= len(parts):
                self._finish(stem, job)
                return True
            if now < job["not_before"] <= now + self.retry_cap:
                waiting.add(dial)
                continue
            try:
                self.sender.send(job["dest"], parts[sent])
            except mesh.MeshSendError as error:
                job["failures"] += 1
                reason = str(error)[:MAX_REASON_CHARS]
                if job["failures"] >= self.max_attempts:
                    job["failed"] = (f"part {sent + 1} of {len(parts)} failed "
                                     f"{job['failures']} times in a row, last: {reason}")
                    self.log(f"fax {stem}: {job['failed']}")
                else:
                    delay = backoff(job["failures"], self.retry_base, self.retry_cap)
                    job["not_before"] = now + delay
                    self.log(f"fax {stem}: part {sent + 1} of {len(parts)} not sent "
                             f"(failure {job['failures']} of {self.max_attempts}), "
                             f"next try in {delay:g} seconds: {reason}")
                write_json(job_path, job)
                return True
            job["sent"] = sent + 1
            job["failures"] = 0
            job["not_before"] = 0.0
            write_json(job_path, job)
            self.log(f"fax {stem}: sent part {sent + 1} of {len(parts)} to "
                     f"{dial} ({node_num_to_id(job['dest'])}), msg {job['msg_id']}")
            return True
        return False

    def _new_job(self, marker: Path) -> dict:
        try:
            job = self.prepare(marker)
            if job["dest"] != dial_to_node_num(marker.stem[:10]):
                raise ValueError("the destination differs from the marker name")
            if job["dest"] == self.own:
                raise ValueError("the dialled number is this gateway's own node")
        except Exception as error:
            reason = f"{type(error).__name__}: {str(error)[:MAX_REASON_CHARS]}"
            self.log(f"fax {marker.stem}: cannot be sent: {reason}")
            return {"failed": reason}
        self.log(f"fax {marker.stem}: {len(job['parts'])} packets for "
                 f"{node_num_to_dial(job['dest'])} ({node_num_to_id(job['dest'])}), "
                 f"msg {job['msg_id']}")
        return {"dest": job["dest"], "msg_id": job["msg_id"], "parts": job["parts"],
                "sent": 0, "failures": 0, "not_before": 0.0}

    def _finish(self, stem: str, job: dict) -> None:
        """Delete a fax whose packets were all acknowledged."""
        (self.fax_dir / f"{stem}.tif").unlink(missing_ok=True)
        (self.fax_dir / f"{stem}.done").unlink(missing_ok=True)
        sync_dir(self.fax_dir)
        (self.jobs / f"{stem}.json").unlink(missing_ok=True)
        self.log(f"fax {stem}: all {len(job['parts'])} packets acknowledged, files deleted")

    def _move_failed(self, stem: str, reason: str) -> bool:
        """Move a failed fax and its marker to the failed folder."""
        try:
            self.failed_dir.mkdir(exist_ok=True)
            with open(self.failed_dir / f"{stem}.reason", "w", encoding="utf-8") as handle:
                handle.write(reason + "\n")
            # The marker goes last. While it is in the spool, a restart
            # finds the job and continues here.
            for name in (f"{stem}.tif", f"{stem}.done"):
                try:
                    os.replace(self.fax_dir / name, self.failed_dir / name)
                except FileNotFoundError:
                    pass
            sync_dir(self.fax_dir)
        except OSError as error:
            self._warn(stem, f"fax {stem}: cannot move it to {self.failed_dir}: {error}")
            return False
        (self.jobs / f"{stem}.json").unlink(missing_ok=True)
        self.log(f"fax {stem}: moved to {self.failed_dir}")
        return True

    # --- housekeeping --------------------------------------------------------

    def _prune(self) -> None:
        """Once a minute, delete old records of finished and stale messages."""
        now = self.clock()
        if now - self._last_prune < 60.0:
            return
        self._last_prune = now
        reassembler = self.receiver.reassembler
        stale = reassembler.timeout + reassembler.dedup_window
        for folder, keep in ((self.done, self.done_keep), (self.pending, stale)):
            for path in folder.iterdir():
                try:
                    if now - path.stat().st_mtime > keep:
                        path.unlink()
                except OSError:
                    continue


def _new_job_name(key: str) -> str:
    """A print_fax job name for the inbox entry `key`, new on every call.

    The random part keeps the name apart from the files of an older message
    with the same sender and message ID that are still in the spool.
    """
    return f"{key}-{secrets.token_hex(4)}"


def _age_key(path: Path) -> tuple[float, str]:
    try:
        return (path.stat().st_mtime, path.name)
    except OSError:
        return (0.0, path.name)


def _job_ok(job: dict | None) -> bool:
    if job is None:
        return False
    if "failed" in job:
        return True
    try:
        return (type(job["dest"]) is int and type(job["sent"]) is int
                and type(job["failures"]) is int
                and isinstance(job["not_before"], (int, float))
                and isinstance(job["msg_id"], str)
                and isinstance(job["parts"], list) and len(job["parts"]) >= 1
                and all(isinstance(part, str) for part in job["parts"])
                and 0 <= job["sent"] <= len(job["parts"]))
    except KeyError:
        return False


class _Stop(BaseException):
    """Raised in the main thread by SIGTERM and SIGINT."""


def connect_and_run(args: argparse.Namespace, log: Callable[[str], Any]) -> int:
    """Connect to the node and run the main loop until a signal or a lost link.

    Returns 0 after a signal and 1 when the connection to the node ended.
    The service unit starts the process again after a status of 1, and the
    state directory carries the work over.
    """
    try:
        from pubsub import pub
    except ImportError:
        raise mesh.MeshSendError("the Meshtastic library is not installed. "
                                 "Run: uv sync --locked --group mesh") from None

    # The listeners are in place before the connection opens, so a packet
    # the node hands over right after the connection is not missed. Packets
    # that arrive before the Gateway exists wait in `early`.
    lock = threading.Lock()
    early: list[Any] = []
    target: list[Gateway] = []
    lost = threading.Event()

    def on_text(packet=None, interface=None):
        with lock:
            if not target:
                early.append(packet)
                return
        target[0].on_packet(packet)

    def on_lost(interface=None):
        lost.set()

    pub.subscribe(on_text, mesh.TEXT_TOPIC)
    pub.subscribe(on_lost, CONNECTION_LOST_TOPIC)

    def stop(signum, frame):
        raise _Stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    interface = None
    try:
        interface = mesh.connect(*args.node)
        gateway = Gateway(interface, spool=args.spool, state=args.state, paper=args.paper,
                          ack_timeout=args.ack_timeout, retry_base=args.retry_base,
                          retry_cap=args.retry_cap, max_attempts=args.max_attempts, log=log)
        gateway.start()
        with lock:
            target.append(gateway)
            waiting, early[:] = list(early), []
        for packet in waiting:
            gateway.on_packet(packet)
        log(f"gateway running as node {node_num_to_dial(gateway.own)} "
            f"({node_num_to_id(gateway.own)}) on {args.node[0]}:{args.node[1]}, "
            f"spool {gateway.spool}, state {gateway.state}")
        while not lost.is_set():
            if not gateway.step():
                time.sleep(IDLE_SECONDS)
        log("the connection to the node ended")
        return 1
    except _Stop:
        log("stopping on a signal")
        return 0
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        if interface is not None:
            try:
                interface.close()
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gateway daemon: send received faxes as mesh packets and queue "
                    "received mesh messages as faxes, over one connection to the node.")
    parser.add_argument("--node", type=mesh.parse_node,
                        default=(mesh.DEFAULT_HOST, mesh.DEFAULT_PORT), metavar="HOST:PORT",
                        help=f"the node's TCP API (default {mesh.DEFAULT_HOST}:{mesh.DEFAULT_PORT})")
    parser.add_argument("--spool", type=Path, default=DEFAULT_SPOOL,
                        help=f"Asterisk spool directory (default {DEFAULT_SPOOL})")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE,
                        help=f"state directory (default {DEFAULT_STATE})")
    parser.add_argument("--paper", choices=("letter", "a4"), default="letter")
    parser.add_argument("--ack-timeout", type=float, default=mesh.DEFAULT_ACK_TIMEOUT,
                        help="seconds to wait for the acknowledgement of one packet")
    parser.add_argument("--retry-base", type=float, default=RETRY_BASE,
                        help="seconds before the first retry of a failed send")
    parser.add_argument("--retry-cap", type=float, default=RETRY_CAP,
                        help="longest delay in seconds between two retries")
    parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS,
                        help="failed sends in a row before a fax moves to the failed folder")
    args = parser.parse_args(argv)

    def log(line: str) -> None:
        print(line, flush=True)

    try:
        return connect_and_run(args, log)
    except mesh.MeshSendError as error:
        log(f"cannot start: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
