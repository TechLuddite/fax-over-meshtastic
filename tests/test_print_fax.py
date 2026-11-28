import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

from faxmesh import print_fax
from faxmesh.addressing import AddressError
from faxmesh.framing import Reassembler, split
from faxmesh.print_fax import call_file_text, queue_fax, queue_message

SENDER = 0xA1B2C3D4
RECEIVED = datetime(2026, 11, 27, 9, 30, tzinfo=timezone.utc)


@pytest.fixture
def spool(tmp_path):
    for name in ("outgoing", "tmp", "fax-out"):
        (tmp_path / name).mkdir()
    return tmp_path


def fields(call_file: Path) -> dict[str, str]:
    return dict(line.split(": ", 1) for line in call_file.read_text().splitlines())


def test_queue_writes_tiff_and_call_file(spool):
    queued = queue_fax(SENDER, "Hello from the mesh", spool=spool, received=RECEIVED)
    assert queued.pages == 1
    assert queued.tiff.parent == spool / "fax-out"
    assert queued.call_file.parent == spool / "outgoing"
    assert queued.tiff.name.startswith("2712847316-")
    with Image.open(queued.tiff) as img:
        assert img.info["compression"] == "group4"
        assert img.n_frames == 1
    assert fields(queued.call_file) == {
        "Channel": "PJSIP/fax-machine",
        "Context": "to-fax",
        "Extension": "print",
        "Priority": "1",
        "MaxRetries": "5",
        "RetryTime": "120",
        "WaitTime": "45",
        "Setvar": f"FAXFILE={queued.tiff}",
    }
    assert list((spool / "tmp").iterdir()) == []


def test_message_text_and_name_stay_out_of_the_call_file(spool):
    text = "line one\nChannel: PJSIP/elsewhere\nApplication: System\nData: id"
    queued = queue_fax(SENDER, text, spool=spool, received=RECEIVED,
                       sender_name="Ridge\nSetvar: X=1")
    content = queued.call_file.read_text()
    assert "elsewhere" not in content
    assert "Application" not in content
    assert "Ridge" not in content
    assert len(content.splitlines()) == 8


def test_call_file_arrives_by_rename_after_the_tiff(spool, monkeypatch):
    moves = []
    real_replace = os.replace

    def recording_replace(src, dst):
        src, dst = Path(src), Path(dst)
        # The call file is complete before it enters outgoing, and the TIFF
        # it names already exists.
        if dst.parent.name == "outgoing":
            assert src.parent == spool / "tmp"
            assert src.read_text().endswith("\n")
            assert Path(fields(src)["Setvar"].split("=", 1)[1]).exists()
            assert list(dst.parent.iterdir()) == []
        moves.append(dst.parent.name)
        real_replace(src, dst)

    monkeypatch.setattr(print_fax.os, "replace", recording_replace)
    queue_fax(SENDER, "text", spool=spool, received=RECEIVED)
    assert moves == ["tmp", "fax-out", "outgoing"]


def test_two_messages_get_separate_files(spool):
    first = queue_fax(SENDER, "one", spool=spool, received=RECEIVED)
    second = queue_fax(SENDER, "two", spool=spool, received=RECEIVED)
    assert first.tiff != second.tiff
    assert len(list((spool / "outgoing").iterdir())) == 2


def test_long_text_gives_several_pages(spool):
    queued = queue_fax(SENDER, "line\n" * 200, spool=spool, received=RECEIVED)
    assert queued.pages > 1
    with Image.open(queued.tiff) as img:
        assert img.n_frames == queued.pages


@pytest.mark.parametrize("sender", [0, 0xFFFFFFFF, 0x100000000, -1])
def test_refuses_senders_that_cannot_be_dialled(spool, sender):
    with pytest.raises(AddressError):
        queue_fax(sender, "text", spool=spool, received=RECEIVED)
    assert list((spool / "outgoing").iterdir()) == []


@pytest.mark.parametrize("text", ["", "  \n\t"])
def test_refuses_empty_text(spool, text):
    with pytest.raises(ValueError):
        queue_fax(SENDER, text, spool=spool, received=RECEIVED)
    assert list((spool / "fax-out").iterdir()) == []


def test_failure_leaves_no_files(spool):
    (spool / "outgoing").rmdir()
    with pytest.raises(OSError):
        queue_fax(SENDER, "text", spool=spool, received=RECEIVED)
    assert list((spool / "tmp").iterdir()) == []
    assert list((spool / "fax-out").iterdir()) == []


@pytest.mark.parametrize("path", ["relative/a.tif", "/spool/a\nb.tif", "/spool/a;b.tif"])
def test_call_file_refuses_unsafe_paths(path):
    with pytest.raises(ValueError):
        call_file_text(Path(path))


def test_queue_message_from_the_reassembler(spool):
    reassembler = Reassembler()
    message = None
    for part in split("word " * 100, msg_id="abc123"):
        message = reassembler.add(SENDER, part, now=RECEIVED.timestamp())
    queued = queue_message(message, spool=spool, sender_name="Ridge")
    assert queued.pages == 1
    assert queued.call_file.exists()


def test_queue_message_marks_missing_parts(spool):
    reassembler = Reassembler(timeout=10)
    parts = split("word " * 100, msg_id="abc123")
    assert len(parts) > 2
    for part in parts[:1] + parts[2:]:
        reassembler.add(SENDER, part, now=0.0)
    (message,) = reassembler.expire(now=11.0)
    assert message.missing == [2]
    assert queue_message(message, spool=spool).call_file.exists()


def test_command_line_reads_text_from_standard_input(spool, monkeypatch, capsys):
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO("typed at a terminal\n"))
    assert print_fax.main(["--sender", str(SENDER), "--spool", str(spool)]) == 0
    assert "1 pages" in capsys.readouterr().out
    assert len(list((spool / "outgoing").iterdir())) == 1
