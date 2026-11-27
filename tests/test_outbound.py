import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from faxmesh import outbound
from faxmesh.addressing import AddressError
from faxmesh.framing import MessageTooLong, Reassembler
from faxmesh.ocr import OcrError
from faxmesh.outbound import OutboundError, OutboxSender, process_fax, read_marker
from faxmesh.render import PageHeader, render

DIAL = "2712847316"          # node !a1b2c3d4
DEST = 0xA1B2C3D4
NAME = f"{DIAL}-1764243000.7"


class ListSender:
    def __init__(self):
        self.sent = []

    def send(self, dest, payload):
        self.sent.append((dest, payload))


def write_fax(folder: Path, *, name: str = NAME, dial: str = DIAL, status: str = "SUCCESS",
              pages: int = 1, line: str | None = None) -> Path:
    """Write a stand-in TIFF and its marker, and return the marker path."""
    (folder / f"{name}.tif").write_bytes(b"not decoded in these tests")
    marker = folder / f"{name}.done"
    marker.write_text(line if line is not None else
                      f"FXM1 dial={dial} status={status} pages={pages} tiff={name}.tif end")
    return marker


def fake_ocr(*page_texts):
    def run(tiff, *, max_pages):
        assert tiff.name == f"{NAME}.tif"
        return list(page_texts)
    return run


def reassemble(packets):
    reassembler = Reassembler()
    message = None
    for dest, payload in packets:
        message = reassembler.add(dest, payload, now=0.0)
    return message


def test_marker_fields(tmp_path):
    marker = read_marker(write_fax(tmp_path, pages=2))
    assert (marker.dial, marker.status, marker.pages) == (DIAL, "SUCCESS", 2)
    assert marker.tiff == tmp_path / f"{NAME}.tif"


@pytest.mark.parametrize("line", [
    "",
    f"FXM1 dial={DIAL} status=SUCCESS pages=1 tiff={NAME}.tif",          # write not finished
    f"FXM1 dial={DIAL} status=SUCCESS pages=1 tiff={NAME}.ti",
    f"FXM1 dial={DIAL} status= pages= tiff={NAME}.tif end",
    f"FXM1 dial={DIAL} status=SUCCESS pages=1 tiff=../{NAME}.tif end",
    f"FXM1 dial={DIAL} status=SUCCESS pages=1 tiff=/etc/{NAME}.tif end",
    f"FXM1 dial={DIAL} status=SUCCESS pages=1 tiff={DIAL}-other.tif end",  # not this marker's file
    f"FXM1 dial=0000000001 status=SUCCESS pages=1 tiff={NAME}.tif end",    # digits disagree
    f"FXM1 dial={DIAL} status=SUCCESS pages=1 tiff={NAME}.tif end\nextra",
    f"FXM1 dial={DIAL} status=SUCCESS pages=1 tiff={NAME}.tif end" + " " * 300,
    "FXM1 dial=٢712847316 status=SUCCESS pages=1 tiff=x.tif end",
])
def test_refuses_malformed_markers(tmp_path, line):
    sender = ListSender()
    with pytest.raises(OutboundError):
        process_fax(write_fax(tmp_path, line=line), sender, ocr=fake_ocr("text"))
    assert sender.sent == []


def test_refuses_a_marker_with_another_suffix(tmp_path):
    marker = write_fax(tmp_path).rename(tmp_path / f"{NAME}.txt")
    with pytest.raises(OutboundError, match="must end in"):
        read_marker(marker)


def test_refuses_a_missing_marker(tmp_path):
    with pytest.raises(OutboundError, match="cannot read marker"):
        read_marker(tmp_path / f"{NAME}.done")


def test_short_fax_is_one_packet_to_the_dialled_node(tmp_path):
    sender = ListSender()
    sent = process_fax(write_fax(tmp_path), sender, msg_id="abc123",
                       ocr=fake_ocr("  Meet  at the “north gate”\n\n\n\nat noon \n"))
    assert sender.sent == [(DEST, 'FX1 abc123 1/1\nMeet at the "north gate"\n\nat noon')]
    assert (sent.dest, sent.msg_id, sent.parts, sent.pages) == (DEST, "abc123", 1, 1)


def test_pages_are_joined_and_split_into_packets_that_reassemble(tmp_path):
    pages = ["first page " + "alpha " * 80, "second page " + "bravo " * 80]
    sender = ListSender()
    sent = process_fax(write_fax(tmp_path, pages=2), sender, ocr=fake_ocr(*pages))
    assert sent.parts == len(sender.sent) > 1
    assert sent.pages == 2
    assert all(dest == DEST for dest, _ in sender.sent)
    assert all(len(payload.encode("ascii")) <= 200 for _, payload in sender.sent)
    message = reassemble(sender.sent)
    assert message.text == pages[0].strip() + "\n\n" + pages[1].strip()
    assert sent.chars == len(message.text)


@pytest.mark.parametrize("status", ["FAILED", "INPROGRESS"])
def test_refuses_a_fax_that_did_not_succeed(tmp_path, status):
    sender = ListSender()
    with pytest.raises(OutboundError, match="not SUCCESS"):
        process_fax(write_fax(tmp_path, status=status), sender, ocr=fake_ocr("text"))
    assert sender.sent == []


@pytest.mark.parametrize("dial", ["0000000000", "4294967295", "9999999999"])
def test_refuses_digits_that_are_not_a_node(tmp_path, dial):
    name = f"{dial}-1764243000.7"
    sender = ListSender()
    with pytest.raises(AddressError):
        process_fax(write_fax(tmp_path, name=name, dial=dial), sender, ocr=fake_ocr("text"))
    assert sender.sent == []


@pytest.mark.parametrize("pages", [0, 11])
def test_refuses_a_page_count_outside_the_cap(tmp_path, pages):
    with pytest.raises(OutboundError, match="pages"):
        process_fax(write_fax(tmp_path, pages=pages), ListSender(), ocr=fake_ocr("text"))


def test_refuses_a_missing_tiff(tmp_path):
    marker = write_fax(tmp_path)
    (tmp_path / f"{NAME}.tif").unlink()
    with pytest.raises(OutboundError, match="cannot read"):
        process_fax(marker, ListSender(), ocr=fake_ocr("text"))


def test_refuses_a_tiff_that_is_a_symlink(tmp_path):
    marker = write_fax(tmp_path)
    tiff = tmp_path / f"{NAME}.tif"
    tiff.rename(tmp_path / "elsewhere.tif")
    tiff.symlink_to(tmp_path / "elsewhere.tif")
    with pytest.raises(OutboundError, match="not a regular file"):
        process_fax(marker, ListSender(), ocr=fake_ocr("text"))


def test_refuses_an_oversized_tiff(tmp_path, monkeypatch):
    monkeypatch.setattr(outbound, "MAX_TIFF_BYTES", 10)
    with pytest.raises(OutboundError, match="bytes"):
        process_fax(write_fax(tmp_path), ListSender(), ocr=fake_ocr("text"))


@pytest.mark.parametrize("text", ["", " \n\t\n", "☃☃"])
def test_refuses_a_fax_with_no_text(tmp_path, text):
    sender = ListSender()
    with pytest.raises(OutboundError, match="no text"):
        process_fax(write_fax(tmp_path), sender, ocr=fake_ocr(text))
    assert sender.sent == []


def test_refuses_text_longer_than_the_packet_cap(tmp_path):
    sender = ListSender()
    with pytest.raises(MessageTooLong):
        process_fax(write_fax(tmp_path), sender, ocr=fake_ocr("word " * 2000))
    assert sender.sent == []
    with pytest.raises(MessageTooLong):
        process_fax(write_fax(tmp_path), sender, max_parts=2, ocr=fake_ocr("word " * 80))
    assert sender.sent == []


def test_ocr_failure_sends_nothing(tmp_path):
    def failing(tiff, *, max_pages):
        raise OcrError("tesseract ran longer than 60 seconds on one page")
    sender = ListSender()
    with pytest.raises(OcrError):
        process_fax(write_fax(tmp_path), sender, ocr=failing)
    assert sender.sent == []


def test_a_real_tiff_that_is_not_an_image_is_refused(tmp_path):
    with pytest.raises(OcrError):
        process_fax(write_fax(tmp_path), ListSender())


def test_outbox_files_hold_the_payload_and_sort_in_send_order(tmp_path):
    sender = OutboxSender(tmp_path)
    payloads = [f"FX1 abc123 {i}/3\nbody {i}" for i in (1, 2, 3)]
    for payload in payloads:
        sender.send(DEST, payload)
    files = sorted(tmp_path.iterdir())
    assert files == sender.written
    assert [f.read_bytes().decode("ascii") for f in files] == payloads
    assert all(f.name.startswith(DIAL + "-") and f.suffix == ".pkt" for f in files)


def test_outbox_packet_arrives_by_rename(tmp_path, monkeypatch):
    seen = []
    real_replace = os.replace

    def recording_replace(src, dst):
        src, dst = Path(src), Path(dst)
        assert src.suffix == ".part" and dst.suffix == ".pkt"
        assert src.read_text() == "FX1 abc123 1/1\nwhole"
        assert not dst.exists()
        seen.append(dst)
        real_replace(src, dst)

    monkeypatch.setattr(outbound.os, "replace", recording_replace)
    OutboxSender(tmp_path).send(DEST, "FX1 abc123 1/1\nwhole")
    assert [p.name for p in tmp_path.iterdir()] == [seen[0].name]


def test_outbox_failure_leaves_no_file(tmp_path):
    sender = OutboxSender(tmp_path / "absent")
    with pytest.raises(OSError):
        sender.send(DEST, "FX1 abc123 1/1\nbody")
    with pytest.raises(ValueError):
        OutboxSender(tmp_path).send(DEST, "not ascii ☃")
    assert list(tmp_path.iterdir()) == []


def test_two_senders_do_not_collide(tmp_path):
    OutboxSender(tmp_path).send(DEST, "FX1 abc123 1/1\none")
    OutboxSender(tmp_path).send(DEST, "FX1 def456 1/1\ntwo")
    assert len(list(tmp_path.glob("*.pkt"))) == 2


def test_command_line_with_a_stub_tesseract(tmp_path, monkeypatch, capsys):
    from PIL import Image
    fax = tmp_path / "fax"
    outbox = tmp_path / "outbox"
    fax.mkdir()
    outbox.mkdir()
    marker = write_fax(fax, pages=2)
    pages = [Image.new("1", (1728, 100), 1) for _ in range(2)]
    pages[0].save(fax / f"{NAME}.tif", format="TIFF", compression="group4",
                  dpi=(204, 196), save_all=True, append_images=pages[1:])
    monkeypatch.setattr("faxmesh.ocr.subprocess.run", lambda args, **kwargs: type(
        "Done", (), {"returncode": 0, "stdout": b"typed page\n", "stderr": b""})())
    assert outbound.main([str(marker), "--outbox", str(outbox)]) == 0
    out = capsys.readouterr().out
    assert f"wrote 1 packets for node {DIAL} (!a1b2c3d4)" in out
    assert "2 pages" in out
    (packet,) = outbox.glob("*.pkt")
    assert packet.read_text().split("\n", 1)[1] == "typed page\n\ntyped page"


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")
def test_rendered_fax_to_outbox_with_tesseract(tmp_path):
    fax = tmp_path / "fax"
    outbox = tmp_path / "outbox"
    fax.mkdir()
    outbox.mkdir()
    marker = write_fax(fax)
    header = PageHeader(sender_name="Ridge", sender_id="!a1b2c3d4",
                        received=datetime(2026, 11, 8, 14, 5, tzinfo=timezone.utc),
                        msg_id="abc123")
    render("MEET AT THE NORTH GATE AT NOON", header, fax / f"{NAME}.tif")
    sender = OutboxSender(outbox)
    process_fax(marker, sender)
    message = reassemble((DEST, p.read_text()) for p in sender.written)
    assert "MEET AT THE NORTH GATE AT NOON" in message.text
    assert "REPLY 2712847316" in message.text
