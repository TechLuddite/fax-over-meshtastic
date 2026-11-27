import random

import pytest

from faxmesh.framing import (DEFAULT_PAYLOAD_BYTES, MessageTooLong, Reassembler, split)

SENDER = 0xA1B2C3D4
PAGE = ("The quick brown fox jumps over the lazy dog. " * 40).strip()


def test_every_part_fits_the_payload():
    parts = split(PAGE, msg_id="abc123")
    assert len(parts) > 1
    assert all(len(p.encode()) <= DEFAULT_PAYLOAD_BYTES for p in parts)


def test_splits_on_word_boundaries():
    parts = split(PAGE, msg_id="abc123")
    for p in parts[:-1]:
        assert p.endswith(" ")


def test_long_word_is_cut_hard():
    parts = split("x" * 500, msg_id="abc123", payload_bytes=100)
    assert "".join(p.split("\n", 1)[1] for p in parts) == "x" * 500


def test_out_of_order_with_duplicates_reassembles_exactly():
    parts = split(PAGE, msg_id="abc123")
    arrivals = parts + parts[:3]
    random.Random(1).shuffle(arrivals)
    r = Reassembler()
    done = [m for m in (r.add(SENDER, p, now=0) for p in arrivals) if m]
    assert len(done) == 1
    assert done[0].text == PAGE and done[0].complete and done[0].msg_id == "abc123"
    assert r.pending_count == 0


def test_same_msg_id_from_two_senders_kept_apart():
    r = Reassembler()
    a = split("from A", msg_id="000001")[0]
    b = split("from B", msg_id="000001")[0]
    assert r.add(1, a, now=0).text == "from A"
    assert r.add(2, b, now=0).text == "from B"


def test_retransmit_after_completion_is_dropped():
    r = Reassembler()
    p = split("hello", msg_id="00beef")[0]
    assert r.add(SENDER, p, now=0) is not None
    assert r.add(SENDER, p, now=5) is None


def test_plain_app_message_passes_through():
    m = Reassembler().add(SENDER, "Hi, print this please", now=0)
    assert m.msg_id is None and m.text == "Hi, print this please" and m.complete


def test_incomplete_message_expires_with_markers():
    parts = split(PAGE, msg_id="abc123")
    r = Reassembler(timeout=60)
    for p in parts[:1] + parts[2:]:
        assert r.add(SENDER, p, now=0) is None
    assert r.expire(now=59) == []
    [m] = r.expire(now=60)
    assert m.missing == [2]
    assert f"[part 2 of {len(parts)} missing]" in m.text
    assert r.add(SENDER, parts[1], now=61) is None   # late part after expiry


def test_part_cap():
    with pytest.raises(MessageTooLong):
        split("word " * 2000, msg_id="abc123", max_parts=5)


@pytest.mark.parametrize("bad", ["FX1 abc123 3/2\nx", "FX1 abc123 0/2\nx"])
def test_bad_part_numbers_are_ignored(bad):
    assert Reassembler().add(SENDER, bad, now=0) is None


def test_refuses_a_header_with_more_parts_than_the_cap():
    r = Reassembler()
    assert r.add(SENDER, "FX1 abc123 1/21\nx", now=0) is None
    assert r.last_refusal == "header claims more than 20 parts"
    assert r.pending_count == 0
    assert Reassembler(max_parts=99).add(SENDER, "FX1 abc123 1/21\nx", now=0) is None


def test_unfinished_messages_are_capped():
    r = Reassembler(max_pending=3, max_pending_per_sender=2)
    assert r.add(SENDER, "FX1 000001 1/2\na", now=0) is None and r.last_refusal is None
    r.add(SENDER, "FX1 000002 1/2\na", now=0)
    r.add(SENDER, "FX1 000003 1/2\na", now=0)
    assert r.last_refusal == "too many unfinished messages from one sender"
    r.add(SENDER + 1, "FX1 000001 1/2\na", now=0)
    r.add(SENDER + 2, "FX1 000001 1/2\na", now=0)
    assert r.last_refusal == "too many unfinished messages"
    assert r.pending_count == 3
    # A part of a stored message is still taken, and expiry frees the slots.
    assert r.add(SENDER, "FX1 000001 2/2\nb", now=0).text == "ab"
    assert len(r.expire(now=600)) == 2
    assert r.add(SENDER + 2, "FX1 000001 1/2\na", now=600) is None and r.last_refusal is None


def test_the_record_of_finished_messages_is_capped():
    r = Reassembler(max_done=2)
    for i in range(3):
        assert r.add(SENDER, f"FX1 00000{i} 1/1\nx", now=0) is not None
    assert r.add(SENDER, "FX1 000002 1/1\nx", now=1) is None      # still remembered
    assert r.add(SENDER, "FX1 000000 1/1\nx", now=1) is not None  # the oldest was dropped
