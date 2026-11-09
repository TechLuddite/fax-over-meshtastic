import shutil
import subprocess
from datetime import datetime, timezone

import pytest
from PIL import Image

from faxmesh.render import FAX_WIDTH, PAGE_HEIGHTS, PageHeader, render

HEADER = PageHeader(sender_name="Ridge", sender_id="!a1b2c3d4",
                    received=datetime(2026, 11, 8, 14, 5, tzinfo=timezone.utc),
                    msg_id="abc123")


def test_fax_format(tmp_path):
    out = tmp_path / "page.tif"
    pages = render("Hello mesh\n\nSecond paragraph.", HEADER, out)
    assert pages == 1
    with Image.open(out) as img:
        assert img.mode == "1"
        assert img.size == (FAX_WIDTH, PAGE_HEIGHTS["letter"])
        assert img.info["compression"] == "group4"
        assert tuple(round(v) for v in img.info["dpi"]) == (204, 196)


def test_long_text_paginates(tmp_path):
    out = tmp_path / "long.tif"
    pages = render("line\n" * 200, HEADER, out, paper="a4")
    assert pages > 1
    with Image.open(out) as img:
        assert img.n_frames == pages
        assert img.size[1] == PAGE_HEIGHTS["a4"]


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")
def test_rendered_page_is_ocr_readable(tmp_path):
    out = tmp_path / "ocr.tif"
    render("MEET AT THE NORTH GATE AT NOON", HEADER, out)
    text = subprocess.run(["tesseract", str(out), "-"], capture_output=True,
                          text=True, check=True).stdout
    assert "NORTH GATE" in text
    assert "REPLY 2712847316" in text


def test_header_lines_fit_the_page_width(tmp_path):
    from faxmesh.render import layout, load_font, FAX_WIDTH
    long_name = PageHeader(sender_name="North Ridge Volunteer Fire Station Three",
                           sender_id="!a1b2c3d4", received=HEADER.received,
                           msg_id="abc123", missing=[2, 5])
    columns = int((FAX_WIDTH - 160) // load_font(32).getlength("M"))
    for line in long_name.lines(12, 12):
        for wrapped in layout(line, columns):
            assert len(wrapped) <= columns
    render("body", long_name, tmp_path / "h.tif")


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")
def test_long_header_reply_number_survives(tmp_path):
    out = tmp_path / "long-header.tif"
    long_name = PageHeader(sender_name="North Ridge Volunteer Fire Station Three",
                           sender_id="!a1b2c3d4", received=HEADER.received,
                           msg_id="abc123", missing=[2])
    render("body text", long_name, out)
    text = subprocess.run(["tesseract", str(out), "-"], capture_output=True,
                          text=True, check=True).stdout
    assert "REPLY 2712847316" in text
    assert "INCOMPLETE: part 2 not received" in text
    assert "PAGE 1/1" in text
