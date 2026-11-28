"""faxmesh.gateway against a fake interface and temporary directories.

These tests use the Python standard library only, so they also run without
pytest and without Pillow:

    PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_gateway.py'

PrintRecovery runs the real faxmesh.print_fax with a stand-in for the
renderer, and ends the process at each step between a whole message and its
call file. The last class runs the real faxmesh.outbound and
faxmesh.print_fax and is skipped when Pillow is not installed.
"""

import importlib.util
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from faxmesh import gateway, mesh, print_fax
from faxmesh.framing import Reassembler, split
from faxmesh.gateway import Gateway, backoff, read_json

OWN = 0xA1B2C3D3             # dial 2712847315
PEER = 0xA1B2C3D4            # dial 2712847316
OTHER = 0xA1B2C3D5           # dial 2712847317
PEER_DIAL = "2712847316"
OTHER_DIAL = "2712847317"
TEXT = "\n".join(f"Line {n} of the test fax, with some words to fill it." for n in range(12))

# Under the repository, not /tmp, like the pytest basetemp in pyproject.toml.
BASE = Path(__file__).resolve().parent.parent / ".pytest_tmp"


class FakeInterface:
    """Stands in for the library's TCPInterface. See tests/test_mesh.py."""

    def __init__(self, own=OWN, reply="ack"):
        self.myInfo = SimpleNamespace(my_node_num=own)
        self.reply = reply
        self.sent = []
        self.nodes = {}

    def sendData(self, data, destinationId, portNum, wantAck, onResponse,
                 onResponseAckPermitted):
        self.sent.append((destinationId, data.decode("ascii")))
        if self.reply is None:
            return
        reason = "NONE" if self.reply == "ack" else self.reply
        packet = {"from": destinationId, "decoded": {"routing": {"errorReason": reason}}}
        threading.Thread(target=onResponse, args=(packet,)).start()


class Clock:
    """Wall clock plus an offset the test moves forward."""

    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.time() + self.offset


class Crash(BaseException):
    """Stands in for the process ending at a chosen point."""


def text_packet(payload, *, sender=PEER, to=OWN):
    return {"from": sender, "to": to,
            "decoded": {"portnum": "TEXT_MESSAGE_APP", "payload": payload.encode("ascii")}}


class GatewayCase(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix="gateway.", dir=BASE))
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.spool = self.work / "spool"
        self.state = self.work / "state"
        for name in ("fax", "fax-out", "outgoing", "tmp"):
            (self.spool / name).mkdir(parents=True)
        self.interface = FakeInterface()
        self.clock = Clock()
        self.log = []
        self.prepared = []          # marker stems passed to prepare
        self.queued = []            # messages that queue made a fax of
        self.jobs = []              # job names passed to queue
        self.fail_prepare = None
        self.fail_queue = None

    def prepare(self, marker):
        self.prepared.append(marker.stem)
        if self.fail_prepare:
            raise self.fail_prepare
        msg_id = f"{len(self.prepared):06x}"
        return {"dest": int(marker.stem[:10]), "msg_id": msg_id,
                "parts": split(TEXT, msg_id=msg_id)}

    def queue(self, message, *, spool, paper, sender_name, job):
        """Stands in for print_fax.queue_message: one fax per job name."""
        if self.fail_queue:
            raise self.fail_queue
        self.jobs.append(job)
        tiff = Path(spool) / "fax-out" / f"{job}.tif"
        call_file = Path(spool) / "outgoing" / f"{job}.call"
        if tiff.exists():
            return SimpleNamespace(tiff=tiff, call_file=call_file, pages=None, state="already")
        self.queued.append(message)
        tiff.write_bytes(b"page")
        return SimpleNamespace(tiff=tiff, call_file=call_file, pages=1, state="queued")

    def start(self, **options):
        """Return a started Gateway on the test directories, as after a restart."""
        options.setdefault("sender", mesh.MeshSender(self.interface, ack_timeout=0.05,
                                                     min_interval=0.0))
        options.setdefault("settle", 0.0)
        options.setdefault("queue", self.queue)
        gw = Gateway(self.interface, spool=self.spool, state=self.state,
                     prepare=self.prepare, clock=self.clock,
                     log=self.log.append, **options)
        gw.start()
        return gw

    def fax(self, name="1764243000.7", dial=PEER_DIAL):
        stem = f"{dial}-{name}"
        (self.spool / "fax" / f"{stem}.tif").write_bytes(b"tiff")
        marker = self.spool / "fax" / f"{stem}.done"
        marker.write_text(f"FXM1 dial={dial} status=SUCCESS pages=1 tiff={stem}.tif end")
        return stem

    def run_until_idle(self, gw, limit=200):
        for _ in range(limit):
            if not gw.step():
                return
        self.fail("the gateway did not become idle")

    def spool_files(self):
        return sorted(p.name for p in (self.spool / "fax").iterdir() if p.is_file())

    def reassemble(self, sent):
        """Feed sent packets to a receiving Reassembler, return whole messages."""
        reassembler = Reassembler()
        whole = [reassembler.add(OWN, payload, 0.0) for _, payload in sent]
        return [message for message in whole if message is not None]


class FaxToMesh(GatewayCase):
    def test_sends_every_part_then_deletes_the_fax(self):
        stem = self.fax()
        gw = self.start()
        self.run_until_idle(gw)
        parts = split(TEXT, msg_id="000001")
        self.assertGreaterEqual(len(parts), 3)
        self.assertEqual(self.interface.sent, [(PEER, part) for part in parts])
        self.assertEqual(self.spool_files(), [])
        self.assertEqual(list((self.state / "outbound").iterdir()), [])
        self.assertIn(f"fax {stem}: all {len(parts)} packets acknowledged, files deleted",
                      self.log)

    def test_fax_stays_until_the_last_acknowledgement(self):
        stem = self.fax()
        gw = self.start()
        gw.step()                   # prepare
        gw.step()                   # part 1
        self.assertEqual(len(self.interface.sent), 1)
        self.assertEqual(self.spool_files(), [f"{stem}.done", f"{stem}.tif"])
        self.assertEqual(read_json(self.state / "outbound" / f"{stem}.json")["sent"], 1)

    def test_young_marker_waits(self):
        self.fax()
        gw = self.start(settle=30.0)
        self.assertFalse(gw.step())
        self.assertEqual(self.prepared, [])
        self.clock.offset = 31.0
        self.assertTrue(gw.step())
        self.assertEqual(len(self.prepared), 1)

    def test_restart_continues_with_the_same_message(self):
        self.fax()
        first = self.start()
        for _ in range(3):          # prepare, part 1, part 2
            first.step()
        self.assertEqual(len(self.interface.sent), 2)
        second = self.start()       # the process started again
        self.run_until_idle(second)
        self.assertEqual(self.prepared, [self.prepared[0]])     # no second OCR
        self.assertEqual(self.interface.sent,
                         [(PEER, part) for part in split(TEXT, msg_id="000001")])
        self.assertEqual(self.spool_files(), [])

    def test_crash_before_the_acknowledgement_is_recorded(self):
        self.fax()
        real = mesh.MeshSender(self.interface, ack_timeout=0.05, min_interval=0.0)

        class DiesAfterSecondSend:
            sends = 0

            def send(self, dest, payload):
                real.send(dest, payload)
                self.sends += 1
                if self.sends == 2:
                    raise Crash()

        first = self.start(sender=DiesAfterSecondSend())
        with self.assertRaises(Crash):
            self.run_until_idle(first)
        second = self.start()
        self.run_until_idle(second)
        parts = split(TEXT, msg_id="000001")
        # Part 2 went out twice. The receiving side joins one message.
        self.assertEqual(len(self.interface.sent), len(parts) + 1)
        whole = self.reassemble(self.interface.sent)
        self.assertEqual([message.text for message in whole], [TEXT])
        self.assertEqual(self.spool_files(), [])

    def test_crash_after_the_last_part_does_not_send_again(self):
        stem = self.fax()
        first = self.start()
        parts = split(TEXT, msg_id="000001")
        for _ in range(1 + len(parts)):
            first.step()            # every part is sent, the files are still there
        self.assertEqual(self.spool_files(), [f"{stem}.done", f"{stem}.tif"])
        second = self.start()
        self.run_until_idle(second)
        self.assertEqual(len(self.interface.sent), len(parts))
        self.assertEqual(self.spool_files(), [])

    def test_failed_send_is_retried_with_a_growing_bounded_delay(self):
        stem = self.fax()
        self.interface.reply = None             # the node reports nothing
        gw = self.start(retry_base=10.0, retry_cap=35.0, max_attempts=5)
        job_path = self.state / "outbound" / f"{stem}.json"
        delays = []
        gw.step()                               # prepare
        for attempt in range(1, 5):
            before = self.clock()
            self.assertTrue(gw.step())          # one failed send
            job = read_json(job_path)
            self.assertEqual(job["failures"], attempt)
            delays.append(round(job["not_before"] - before))
            self.assertFalse(gw.step())         # not due yet
            self.assertEqual(len(self.interface.sent), attempt)
            self.clock.offset += 36.0
        self.assertEqual(delays, [10, 20, 35, 35])
        self.assertEqual(self.spool_files(), [f"{stem}.done", f"{stem}.tif"])

        self.interface.reply = "ack"            # the link is back
        self.run_until_idle(gw)
        self.assertEqual(self.spool_files(), [])
        self.assertEqual(len(self.reassemble(self.interface.sent)), 1)

    def test_fax_moves_to_failed_after_the_last_attempt(self):
        stem = self.fax()
        self.interface.reply = "MAX_RETRANSMIT"
        gw = self.start(retry_base=1.0, retry_cap=2.0, max_attempts=3)
        for _ in range(20):
            gw.step()
            self.clock.offset += 3.0
        self.assertEqual(len(self.interface.sent), 3)
        self.assertEqual(self.spool_files(), [])
        failed = self.spool / "fax" / "failed"
        self.assertEqual(sorted(p.name for p in failed.iterdir()),
                         [f"{stem}.done", f"{stem}.reason", f"{stem}.tif"])
        self.assertEqual((failed / f"{stem}.tif").read_bytes(), b"tiff")
        self.assertIn("failed 3 times in a row", (failed / f"{stem}.reason").read_text())
        self.assertIn("MAX_RETRANSMIT", (failed / f"{stem}.reason").read_text())
        self.assertEqual(list((self.state / "outbound").iterdir()), [])

    def test_fax_that_cannot_be_prepared_moves_to_failed_unsent(self):
        stem = self.fax()
        self.fail_prepare = ValueError("fax status is FAILED, not SUCCESS")
        gw = self.start()
        self.run_until_idle(gw)
        self.assertEqual(self.interface.sent, [])
        failed = self.spool / "fax" / "failed"
        self.assertTrue((failed / f"{stem}.tif").exists())
        self.assertTrue((failed / f"{stem}.done").exists())
        self.assertEqual((failed / f"{stem}.reason").read_text(),
                         "ValueError: fax status is FAILED, not SUCCESS\n")
        self.assertEqual(self.spool_files(), [])

    def test_fax_to_the_own_node_moves_to_failed(self):
        stem = self.fax(dial="2712847315")
        gw = self.start()
        self.run_until_idle(gw)
        self.assertEqual(self.interface.sent, [])
        self.assertIn("own node",
                      (self.spool / "fax" / "failed" / f"{stem}.reason").read_text())

    def test_unreadable_job_file_fails_the_fax_instead_of_sending_again(self):
        stem = self.fax()
        gw = self.start()
        gw.step()
        gw.step()
        (self.state / "outbound" / f"{stem}.json").write_text("{not json")
        self.run_until_idle(self.start())
        self.assertEqual(len(self.interface.sent), 1)
        self.assertTrue((self.spool / "fax" / "failed" / f"{stem}.tif").exists())

    def test_waiting_fax_holds_back_later_faxes_to_its_destination_only(self):
        first = self.fax("1764243000.1")
        os.utime(self.spool / "fax" / f"{first}.done", (1, 1))      # the oldest
        second = self.fax("1764243000.2")
        other = self.fax("1764243000.3", dial=OTHER_DIAL)
        self.interface.reply = None
        gw = self.start(retry_base=1000.0, retry_cap=1000.0)
        gw.step()                               # prepare the first
        gw.step()                               # its part 1 fails, it now waits
        self.interface.reply = "ack"
        self.run_until_idle(gw)
        sent_to = {dest for dest, _ in self.interface.sent[1:]}
        self.assertEqual(sent_to, {OTHER})
        self.assertEqual(self.spool_files(),
                         [f"{first}.done", f"{first}.tif", f"{second}.done", f"{second}.tif"])
        self.assertNotIn(other, " ".join(self.spool_files()))

    def test_spool_listing_error_keeps_the_job_files(self):
        stem = self.fax()
        gw = self.start()
        gw.step()
        gw.step()
        fax_dir = self.spool / "fax"
        fax_dir.rename(self.spool / "fax.away")
        self.assertFalse(gw.step())
        (self.spool / "fax.away").rename(fax_dir)
        self.assertEqual(read_json(self.state / "outbound" / f"{stem}.json")["sent"], 1)

    def test_other_files_in_the_spool_are_left_alone(self):
        (self.spool / "fax" / "notes.done").write_text("x")
        (self.spool / "fax" / f"{PEER_DIAL}-1.tif").write_bytes(b"no marker")
        os.symlink("/etc/hostname", self.spool / "fax" / f"{PEER_DIAL}-2.done")
        gw = self.start()
        self.assertFalse(gw.step())
        self.assertEqual(self.prepared, [])
        self.assertEqual(len(self.spool_files()), 3)

    def test_backoff_doubles_up_to_the_cap(self):
        self.assertEqual([backoff(n, 30.0, 900.0) for n in range(1, 9)],
                         [30.0, 60.0, 120.0, 240.0, 480.0, 900.0, 900.0, 900.0])
        self.assertEqual(backoff(10_000, 30.0, 900.0), 900.0)


class MeshToFax(GatewayCase):
    def parts(self, msg_id="abc123"):
        return split(TEXT, msg_id=msg_id)

    def test_whole_message_is_queued_once(self):
        gw = self.start()
        for part in self.parts():
            gw.on_packet(text_packet(part))
        self.assertEqual(self.queued, [])           # the handler only stores it
        self.run_until_idle(gw)
        self.assertEqual([(m.sender, m.msg_id, m.text) for m in self.queued],
                         [(PEER, "abc123", TEXT)])
        self.assertTrue((self.state / "done" / f"{PEER_DIAL}-abc123").exists())
        for folder in ("inbox", "pending"):
            self.assertEqual(list((self.state / folder).iterdir()), [])

    def test_repeated_parts_do_not_print_again_even_after_a_restart(self):
        gw = self.start()
        for part in self.parts():
            gw.on_packet(text_packet(part))
        self.run_until_idle(gw)
        gw = self.start()                           # the Reassembler's memory is gone
        for part in self.parts():
            gw.on_packet(text_packet(part))
        self.run_until_idle(gw)
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(list((self.state / "pending").iterdir()), [])

    def test_parts_received_before_a_restart_are_kept(self):
        parts = self.parts()
        first = self.start()
        for part in parts[:-1]:
            first.on_packet(text_packet(part))
        self.assertEqual(len(list((self.state / "pending").iterdir())), 1)
        second = self.start()
        self.assertIn("restored the stored parts of 1 unfinished messages", self.log)
        second.on_packet(text_packet(parts[-1]))
        self.run_until_idle(second)
        self.assertEqual([m.text for m in self.queued], [TEXT])
        self.assertEqual(self.queued[0].missing, [])

    def test_restart_between_storing_and_queueing(self):
        first = self.start()
        for part in self.parts():
            first.on_packet(text_packet(part))
        second = self.start()                       # the inbox entry is on disk
        self.run_until_idle(second)
        self.assertEqual(len(self.queued), 1)

    def test_restart_after_queueing_before_the_done_record(self):
        gw = self.start()
        for part in self.parts():
            gw.on_packet(text_packet(part))
        gw._mark_done = lambda key, path: (_ for _ in ()).throw(Crash())
        with self.assertRaises(Crash):
            gw.step()
        self.assertEqual(len(self.queued), 1)       # the TIFF is in fax-out
        second = self.start()
        self.run_until_idle(second)
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(len(self.jobs), 2)         # asked again, same job name
        self.assertEqual(self.jobs[0], self.jobs[1])
        self.assertRegex(self.jobs[0], rf"^{PEER_DIAL}-abc123-[0-9a-f]{{8}}$")
        self.assertIn(f"message {PEER_DIAL}-abc123 was queued before the restart, "
                      "not queued again", self.log)
        self.assertEqual(list((self.state / "inbox").iterdir()), [])

    def test_restart_before_the_fax_was_written_queues_it(self):
        gw = self.start()
        for part in self.parts():
            gw.on_packet(text_packet(part))
        self.fail_queue = Crash()                   # ends before any file exists
        with self.assertRaises(Crash):
            gw.step()
        self.fail_queue = None
        self.run_until_idle(self.start())
        self.assertEqual(len(self.queued), 1)

    def test_queue_error_is_retried_then_set_aside(self):
        gw = self.start(retry_base=1.0, retry_cap=2.0)
        gw.on_packet(text_packet("a plain message"))
        self.fail_queue = OSError("no space left on device")
        for _ in range(30):
            gw.step()
            self.clock.offset += 3.0
        self.assertEqual(list((self.state / "inbox").iterdir()), [])
        kept = list((self.state / "unprinted").iterdir())
        self.assertEqual(len(kept), 1)
        self.assertEqual(read_json(kept[0])["text"], "a plain message")
        self.assertEqual(read_json(kept[0])["failures"], gateway.PRINT_ATTEMPTS - 1)

    def test_queue_error_then_success(self):
        gw = self.start(retry_base=1.0, retry_cap=2.0)
        gw.on_packet(text_packet("a plain message"))
        self.fail_queue = OSError("busy")
        gw.step()
        self.fail_queue = None
        self.assertFalse(gw.step())                 # waits for the retry time
        self.clock.offset += 3.0
        self.run_until_idle(gw)
        self.assertEqual([m.text for m in self.queued], ["a plain message"])

    def test_plain_messages_are_each_queued(self):
        gw = self.start()
        gw.on_packet(text_packet("first note"))
        gw.on_packet(text_packet("first note"))     # no ID, so no way to tell a repeat
        self.run_until_idle(gw)
        self.assertEqual([m.msg_id for m in self.queued], [None, None])

    def test_packet_for_another_node_is_not_stored(self):
        gw = self.start()
        gw.on_packet(text_packet("hello", to=OTHER))
        self.assertFalse(gw.step())
        self.assertEqual(list((self.state / "inbox").iterdir()), [])

    def test_incomplete_message_prints_after_the_timeout_across_a_restart(self):
        parts = self.parts()
        first = self.start()
        first.on_packet(text_packet(parts[0]))
        second = self.start()
        self.clock.offset = second.receiver.reassembler.timeout + 1.0
        self.run_until_idle(second)
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(self.queued[0].missing, list(range(2, len(parts) + 1)))
        self.assertEqual(list((self.state / "pending").iterdir()), [])

    def test_old_done_records_are_pruned(self):
        gw = self.start(done_keep=100.0)
        for part in self.parts():
            gw.on_packet(text_packet(part))
        self.run_until_idle(gw)
        self.clock.offset = 200.0
        gw.step()
        self.assertEqual(list((self.state / "done").iterdir()), [])

    def test_both_directions_in_one_process(self):
        self.fax()
        gw = self.start()
        gw.step()
        gw.step()                                   # one part out
        for part in self.parts():
            gw.on_packet(text_packet(part))         # a message in, between two sends
        self.run_until_idle(gw)
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(len(self.reassemble(self.interface.sent)), 1)
        self.assertEqual(self.spool_files(), [])


def fake_render(text, sender_name, sender, received, msg_id, missing, path, paper):
    """Stands in for print_fax._render, which needs Pillow. Writes one page."""
    Path(path).write_bytes(b"II*\x00 " + text.encode("ascii"))
    return 1


def half_render(text, sender_name, sender, received, msg_id, missing, path, paper):
    """The process ends while the TIFF is being written."""
    Path(path).write_bytes(b"II*")
    raise Crash()


# Where the process ends. The steps are the ones in the module text of
# faxmesh.print_fax, followed by the two the daemon does after it.
CRASH_POINTS = (
    "while the TIFF is written",
    "before the call file is whole in tmp",
    "after the call file is whole in tmp",
    "after the TIFF is in fax-out",
    "after the call file is in outgoing",
    "after the done record",
)


class PrintRecovery(GatewayCase):
    """The process ends at each step between a whole message and its call file.

    The real faxmesh.print_fax runs with fake_render in place of the
    renderer. A Crash raised inside a step stands in for the end of the
    process: no code of print_fax or the daemon handles it, so the files
    stay as that step left them. Every call file that enters outgoing is
    counted, also one that Asterisk has taken away since.
    """

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(print_fax, "_render", fake_render)
        patch.start()
        self.addCleanup(patch.stop)
        self.taken = []             # call file text that "Asterisk" took

    def crash_at(self, point):
        """Return the patches that end the process at `point`."""
        real_replace, real_sync = os.replace, gateway.sync_dir

        def replace(src, dst):
            dst = Path(dst)
            if point == "before the call file is whole in tmp" and dst.parent.name == "tmp":
                raise Crash()
            real_replace(src, dst)
            if (point, dst.parent.name) in (
                    ("after the call file is whole in tmp", "tmp"),
                    ("after the TIFF is in fax-out", "fax-out"),
                    ("after the call file is in outgoing", "outgoing")):
                raise Crash()

        def sync_dir(folder):
            real_sync(folder)
            if point == "after the done record" and Path(folder).name == "done":
                raise Crash()

        patches = [mock.patch.object(os, "replace", replace),
                   mock.patch.object(gateway, "sync_dir", sync_dir)]
        if point == "while the TIFF is written":
            patches.append(mock.patch.object(print_fax, "_render", half_render))
        return patches

    def asterisk_takes_call_files(self):
        """What pbx_spool does after an answered call: read and delete."""
        for call_file in sorted((self.spool / "outgoing").iterdir()):
            self.taken.append(call_file.read_text())
            call_file.unlink()

    def restart(self):
        gw = self.start(queue=None)
        self.run_until_idle(gw)
        return gw

    def check_one_fax(self):
        waiting = [path.read_text() for path in (self.spool / "outgoing").iterdir()]
        calls = self.taken + waiting
        self.assertEqual(len(calls), 1, "call files that entered outgoing")
        tiffs = list((self.spool / "fax-out").iterdir())
        self.assertEqual(len(tiffs), 1)
        self.assertIn(f"Setvar: FAXFILE={tiffs[0]}\n", calls[0])
        self.assertIn(TEXT.encode("ascii"), tiffs[0].read_bytes())
        self.assertEqual(list((self.spool / "tmp").iterdir()), [])
        self.assertEqual(list((self.state / "inbox").iterdir()), [])
        self.assertTrue((self.state / "done" / f"{PEER_DIAL}-abc123").exists())

    def crash_then_recover(self, point, asterisk_runs_between):
        gw = self.start(queue=None)
        for part in split(TEXT, msg_id="abc123"):
            gw.on_packet(text_packet(part))
        patches = self.crash_at(point)
        for patch in patches:
            patch.start()
        try:
            with self.assertRaises(Crash):
                self.run_until_idle(gw)
        finally:
            for patch in patches:
                patch.stop()
        if asterisk_runs_between:
            self.asterisk_takes_call_files()
        self.restart()
        self.check_one_fax()
        if asterisk_runs_between:
            self.asterisk_takes_call_files()
        self.restart()              # a second restart changes nothing
        self.check_one_fax()

    def test_crash_at_each_step_queues_exactly_one_fax(self):
        for point in CRASH_POINTS:
            for asterisk_runs_between in (False, True):
                with self.subTest(point=point, asterisk_runs_between=asterisk_runs_between):
                    self.tearDown_state()
                    self.crash_then_recover(point, asterisk_runs_between)

    def tearDown_state(self):
        """Empty the directories between two subtests."""
        self.taken = []
        for folder in (self.spool, self.state):
            shutil.rmtree(folder, ignore_errors=True)
        for name in ("fax", "fax-out", "outgoing", "tmp"):
            (self.spool / name).mkdir(parents=True)

    def test_files_on_disk_name_the_step_that_was_reached(self):
        """The state after each crash point, as the restart finds it."""
        expected = {
            "while the TIFF is written": (["tif"], [], []),
            "before the call file is whole in tmp": (["call.part", "tif"], [], []),
            "after the call file is whole in tmp": (["call", "tif"], [], []),
            "after the TIFF is in fax-out": (["call"], ["tif"], []),
            "after the call file is in outgoing": ([], ["tif"], ["call"]),
            "after the done record": ([], ["tif"], ["call"]),
        }
        for point in CRASH_POINTS:
            with self.subTest(point=point):
                self.tearDown_state()
                gw = self.start(queue=None)
                for part in split(TEXT, msg_id="abc123"):
                    gw.on_packet(text_packet(part))
                patches = self.crash_at(point)
                for patch in patches:
                    patch.start()
                try:
                    with self.assertRaises(Crash):
                        self.run_until_idle(gw)
                finally:
                    for patch in patches:
                        patch.stop()
                found = tuple(sorted(path.name.split(".", 1)[1] for path in
                                     (self.spool / name).iterdir())
                              for name in ("tmp", "fax-out", "outgoing"))
                self.assertEqual(found, expected[point])
                entry = read_json(self.state / "inbox" / f"{PEER_DIAL}-abc123.json")
                self.assertRegex(entry["job"], rf"^{PEER_DIAL}-abc123-[0-9a-f]{{8}}$")

    def test_no_crash_queues_one_fax(self):
        gw = self.start(queue=None)
        for part in split(TEXT, msg_id="abc123"):
            gw.on_packet(text_packet(part))
        self.run_until_idle(gw)
        self.check_one_fax()
        self.assertTrue(any(line.startswith("queued ") and ", 1 pages, " in line
                            for line in self.log))

    def test_resumed_and_already_queued_are_logged(self):
        for point, line in (("after the TIFF is in fax-out",
                             "the TIFF from before the restart"),
                            ("after the call file is in outgoing",
                             "was queued before the restart, not queued again")):
            with self.subTest(point=point):
                self.tearDown_state()
                self.log.clear()
                self.crash_then_recover(point, True)
                self.assertEqual(len([entry for entry in self.log if line in entry]), 1)

    def test_old_files_of_the_same_message_id_do_not_hide_a_new_message(self):
        """A TIFF of an earlier message with this sender and ID is in fax-out."""
        old = self.spool / "fax-out" / f"{PEER_DIAL}-abc123-00000000.tif"
        old.write_bytes(b"old")
        gw = self.start(queue=None)
        for part in split(TEXT, msg_id="abc123"):
            gw.on_packet(text_packet(part))
        self.run_until_idle(gw)
        self.assertEqual(len(list((self.spool / "outgoing").iterdir())), 1)
        self.assertEqual(len(list((self.spool / "fax-out").iterdir())), 2)

    def test_inbox_entry_without_a_job_name_gets_one_before_the_first_call(self):
        gw = self.start(queue=None)
        key = f"{PEER_DIAL}-abc123"
        gateway.write_json(self.state / "inbox" / f"{key}.json", {
            "sender": PEER, "msg_id": "abc123", "text": TEXT, "first_seen": 0.0,
            "missing": [], "started": 1.0})
        with mock.patch.object(print_fax, "_render", half_render):
            with self.assertRaises(Crash):
                gw.step()
        entry = read_json(self.state / "inbox" / f"{key}.json")
        self.assertRegex(entry["job"], rf"^{key}-[0-9a-f]{{8}}$")
        self.restart()
        self.check_one_fax()

    def test_plain_message_survives_a_crash_between_the_renames(self):
        gw = self.start(queue=None)
        gw.on_packet(text_packet("a plain message"))
        patches = self.crash_at("after the TIFF is in fax-out")
        for patch in patches:
            patch.start()
        try:
            with self.assertRaises(Crash):
                self.run_until_idle(gw)
        finally:
            for patch in patches:
                patch.stop()
        self.restart()
        self.restart()
        self.assertEqual(len(list((self.spool / "outgoing").iterdir())), 1)
        self.assertEqual(len(list((self.spool / "fax-out").iterdir())), 1)
        self.assertEqual(list((self.state / "inbox").iterdir()), [])

    def test_error_in_the_last_rename_is_retried_without_a_second_fax(self):
        """An OSError, not a crash: outgoing cannot be written for a while."""
        gw = self.start(queue=None)
        for part in split(TEXT, msg_id="abc123"):
            gw.on_packet(text_packet(part))
        (self.spool / "outgoing").rmdir()
        self.run_until_idle(gw)
        self.assertIn("error 1 of 5", self.log[-1])
        (self.spool / "outgoing").mkdir()
        self.clock.offset += 60
        self.run_until_idle(gw)
        self.check_one_fax()

    def test_job_name_must_belong_to_the_sender(self):
        for job in (f"{OTHER_DIAL}-abc123-00000000", f"{PEER_DIAL}-../x", f"{PEER_DIAL}-",
                    f"{PEER_DIAL}-A", f"{PEER_DIAL}-" + "a" * 80):
            with self.subTest(job=job):
                with self.assertRaises(ValueError):
                    print_fax.queue_fax(PEER, "text", spool=self.spool, job=job)
        self.assertEqual(list((self.spool / "tmp").iterdir()), [])

    def test_without_a_job_name_every_call_queues_a_fax(self):
        first = print_fax.queue_fax(PEER, "text", spool=self.spool)
        second = print_fax.queue_fax(PEER, "text", spool=self.spool)
        self.assertNotEqual(first.call_file, second.call_file)
        self.assertEqual((first.state, second.state), ("queued", "queued"))
        self.assertEqual(len(list((self.spool / "outgoing").iterdir())), 2)


@unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow is not installed")
class RealModules(GatewayCase):
    """The default prepare and queue: faxmesh.outbound and faxmesh.print_fax."""

    def test_fax_out_and_message_in(self):
        stem = self.fax()
        gw = Gateway(self.interface, spool=self.spool, state=self.state, settle=0.0,
                     prepare=lambda marker: gateway.prepare_fax(
                         marker, ocr=lambda tiff, max_pages: [TEXT]),
                     sender=mesh.MeshSender(self.interface, ack_timeout=0.05, min_interval=0.0),
                     log=self.log.append)
        gw.start()
        self.run_until_idle(gw)
        whole = self.reassemble(self.interface.sent)
        self.assertEqual([message.text for message in whole], [TEXT])
        self.assertEqual(self.spool_files(), [])

        for dest, payload in self.interface.sent:
            gw.on_packet(text_packet(payload))
        self.run_until_idle(gw)
        calls = list((self.spool / "outgoing").glob(f"{PEER_DIAL}-*.call"))
        tiffs = list((self.spool / "fax-out").glob(f"{PEER_DIAL}-*.tif"))
        self.assertEqual((len(calls), len(tiffs)), (1, 1))
        self.assertIn(f"Setvar: FAXFILE={tiffs[0]}", calls[0].read_text())

    def test_fax_with_a_failed_status_moves_to_failed(self):
        stem = self.fax()
        (self.spool / "fax" / f"{stem}.done").write_text(
            f"FXM1 dial={PEER_DIAL} status=FAILED pages=0 tiff={stem}.tif end")
        gw = Gateway(self.interface, spool=self.spool, state=self.state, settle=0.0,
                     log=self.log.append)
        gw.start()
        self.run_until_idle(gw)
        reason = (self.spool / "fax" / "failed" / f"{stem}.reason").read_text()
        self.assertIn("OutboundError: fax status is FAILED", reason)
        self.assertEqual(self.interface.sent, [])


if __name__ == "__main__":
    unittest.main()
