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
