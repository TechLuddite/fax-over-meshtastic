import shutil
import stat
import sys
from datetime import datetime, timezone

import pytest
from PIL import Image

from faxmesh import ocr
from faxmesh.ocr import OcrError, ocr_image, ocr_tiff
from faxmesh.render import PageHeader, render
from faxmesh.text import clean

HEADER = PageHeader(sender_name="Ridge", sender_id="!a1b2c3d4",
                    received=datetime(2026, 11, 8, 14, 5, tzinfo=timezone.utc),
                    msg_id="abc123")
needs_tesseract = pytest.mark.skipif(not shutil.which("tesseract"),
                                     reason="tesseract not installed")


def stub(tmp_path, body):
    """A program that stands in for tesseract. It records its arguments."""
    path = tmp_path / "stub-tesseract"
    path.write_text(f"#!{sys.executable}\nimport sys, time\n"
                    f"open({str(tmp_path / 'args')!r}, 'a').write(repr(sys.argv[1:]) + '\\n')\n"
                    "data = sys.stdin.buffer.read()\n" + body + "\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def blank_tiff(path, pages=1, size=(1728, 200), dpi=(204, 196)):
    images = [Image.new("1", size, 1) for _ in range(pages)]
    images[0].save(path, format="TIFF", compression="group4", dpi=dpi,
                   save_all=True, append_images=images[1:])
    return path


def test_one_call_per_page_with_a_fixed_argument_list(tmp_path):
    program = stub(tmp_path, "print('page text')\nassert data.startswith(b'\\x89PNG')")
    texts = ocr_tiff(blank_tiff(tmp_path / "three.tif", pages=3), tesseract=program)
    assert texts == ["page text\n"] * 3
    calls = (tmp_path / "args").read_text().splitlines()
    assert calls == [repr(["stdin", "stdout", "-l", "eng", "--dpi", "204"])] * 3


def test_refuses_more_pages_than_the_cap_before_any_ocr(tmp_path):
    program = stub(tmp_path, "print('x')")
    with pytest.raises(OcrError, match="3 pages"):
        ocr_tiff(blank_tiff(tmp_path / "three.tif", pages=3), max_pages=2, tesseract=program)
    assert not (tmp_path / "args").exists()


def test_page_timeout_stops_the_program(tmp_path):
    program = stub(tmp_path, "time.sleep(30)")
    with pytest.raises(OcrError, match="longer than"):
        ocr_tiff(blank_tiff(tmp_path / "slow.tif"), timeout=0.5, tesseract=program)


def test_refuses_oversized_output(tmp_path):
    program = stub(tmp_path, f"print('x' * {ocr.MAX_PAGE_CHARS + 1})")
    with pytest.raises(OcrError, match="characters"):
        ocr_tiff(blank_tiff(tmp_path / "big.tif"), tesseract=program)


def test_refuses_an_oversized_page(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PAGE_PIXELS", 1000)
    program = stub(tmp_path, "print('x')")
    with pytest.raises(OcrError, match="pixels"):
        ocr_tiff(blank_tiff(tmp_path / "wide.tif"), tesseract=program)
    assert not (tmp_path / "args").exists()


def test_reports_a_failing_program(tmp_path):
    program = stub(tmp_path, "sys.stderr.write('bad image'); sys.exit(1)")
    with pytest.raises(OcrError, match="status 1: bad image"):
        ocr_tiff(blank_tiff(tmp_path / "one.tif"), tesseract=program)


def test_reports_a_missing_program(tmp_path):
    with pytest.raises(OcrError, match="cannot run"):
        ocr_tiff(blank_tiff(tmp_path / "one.tif"), tesseract=str(tmp_path / "absent"))


def test_refuses_a_file_that_is_not_a_tiff(tmp_path):
    path = tmp_path / "not.tif"
    path.write_bytes(b"FX1 this is not an image")
    with pytest.raises(OcrError, match="cannot read"):
        ocr_tiff(path)


def test_standard_mode_rows_are_doubled(tmp_path):
    program = stub(tmp_path, "from PIL import Image; import io\n"
                             "print(Image.open(io.BytesIO(data)).size)")
    page = Image.new("1", (1728, 100), 1)
    page.info["dpi"] = (204, 98)
    assert ocr_image(page, tesseract=program).strip() == "(1728, 200)"
    page.info["dpi"] = (204, 196)
    assert ocr_image(page, tesseract=program).strip() == "(1728, 100)"


@needs_tesseract
def test_reads_each_rendered_page(tmp_path):
    out = tmp_path / "two.tif"
    body = "MEET AT THE NORTH GATE AT NOON\n" + "line\n" * 60 + "BRING THE SPARE RADIO"
    assert render(body, HEADER, out) == 2
    first, second = (clean(text) for text in ocr_tiff(out))
    assert "MEET AT THE NORTH GATE AT NOON" in first
    assert "PAGE 1/2" in first
    assert "BRING THE SPARE RADIO" in second
    assert "PAGE 2/2" in second
