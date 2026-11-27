"""Read the text of a received fax TIFF with Tesseract.

Input: a multi-page TIFF written by Asterisk's ReceiveFAX. Output: one
string per page, as Tesseract printed it. Cleaning is the caller's job
(faxmesh.text.clean).

Each page is decoded with Pillow, sent to the `tesseract` program as a PNG
on standard input, and read back from its standard output. The program is
started with an argument list and no shell, and no part of the fax reaches
the argument list. The page count, the page size, the time per page and the
output size are all capped, because every one of them comes from the caller
on the phone line.
"""

import io
import subprocess
from pathlib import Path

from PIL import Image

TESSERACT = "tesseract"
LANGUAGE = "eng"

MAX_PAGES = 10
# A fax page is 1728 pixels wide. Fine mode Letter is 3.7 million pixels and
# superfine A4 at 408 x 391 dpi is 15.8 million.
MAX_PAGE_PIXELS = 20_000_000
PAGE_TIMEOUT = 60.0          # seconds of Tesseract per page
MAX_PAGE_CHARS = 20_000      # a full typed page is about 2,000


class OcrError(Exception):
    pass


def _square_pixels(page: Image.Image) -> Image.Image:
    """Return the page with the same resolution in both directions.

    Standard mode fax is 204 x 98 dpi, so its letters are half height.
    Rows are repeated until the vertical resolution matches the horizontal.
    Fine mode (204 x 196) is returned unchanged.
    """
    try:
        xdpi, ydpi = (float(v) for v in page.info.get("dpi", (0, 0)))
    except (TypeError, ValueError):
        return page
    if xdpi <= 0 or ydpi <= 0:
        return page
    factor = round(xdpi / ydpi)
    if factor < 2 or factor > 4:
        return page
    return page.resize((page.width, page.height * factor), Image.NEAREST)


def ocr_image(page: Image.Image, *, timeout: float = PAGE_TIMEOUT,
              tesseract: str = TESSERACT) -> str:
    """Return Tesseract's text for one page image."""
    page = _square_pixels(page)
    if page.width * page.height > MAX_PAGE_PIXELS:
        raise OcrError(f"page is {page.width}x{page.height} pixels, "
                       f"more than {MAX_PAGE_PIXELS}")
    png = io.BytesIO()
    page.save(png, format="PNG")
    args = [tesseract, "stdin", "stdout", "-l", LANGUAGE, "--dpi", "204"]
    try:
        # run() kills the program when the timeout expires.
        done = subprocess.run(args, input=png.getvalue(), capture_output=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise OcrError(f"tesseract ran longer than {timeout:g} seconds on one page") from None
    except OSError as error:
        raise OcrError(f"cannot run {tesseract}: {error}") from None
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip()[-300:]
        raise OcrError(f"tesseract exited with status {done.returncode}: {detail}")
    text = done.stdout.decode("utf-8", "replace")
    if len(text) > MAX_PAGE_CHARS:
        raise OcrError(f"tesseract printed {len(text)} characters for one page, "
                       f"more than {MAX_PAGE_CHARS}")
    return text


def ocr_tiff(path: Path, *, max_pages: int = MAX_PAGES, timeout: float = PAGE_TIMEOUT,
             tesseract: str = TESSERACT) -> list[str]:
    """Return the OCR text of each page of the TIFF at `path`, in order."""
    try:
        with Image.open(path, formats=["TIFF"]) as img:
            pages = getattr(img, "n_frames", 1)
            if pages > max_pages:
                raise OcrError(f"fax has {pages} pages, more than {max_pages}")
            out = []
            for index in range(pages):
                img.seek(index)
                if img.width * img.height > MAX_PAGE_PIXELS:
                    raise OcrError(f"page {index + 1} is {img.width}x{img.height} pixels, "
                                   f"more than {MAX_PAGE_PIXELS}")
                out.append(ocr_image(img.copy(), timeout=timeout, tesseract=tesseract))
            return out
    except OcrError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise OcrError(f"cannot read {path} as a TIFF: {error}") from None
