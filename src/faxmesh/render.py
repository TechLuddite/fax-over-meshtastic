"""Render message text to a multi-page fax TIFF.

Output: 1-bit, CCITT Group 4, 1728 pixels wide, 204 x 196 dpi (fine mode),
one image per page. SpanDSP's SendFAX accepted Pillow's Group 4 output
unchanged for one two-page file in the prototype step 1 test
(tests/fax_receive/run.sh, 2026-11-27). Other files and a real fax machine
are not verified.
"""

import textwrap
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .addressing import node_id_to_num, node_num_to_dial

FAX_WIDTH = 1728
DPI = (204, 196)
PAGE_HEIGHTS = {
    "letter": round(11 * DPI[1]),            # 2156
    "a4": round(297 / 25.4 * DPI[1]),        # 2292
}

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",   # Raspberry Pi OS, Debian
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",               # Arch
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/liberation/LiberationMono-Regular.ttf",
)


@dataclass
class PageHeader:
    sender_name: str
    sender_id: str               # "!xxxxxxxx"
    received: datetime
    msg_id: str | None
    missing: list[int] | None = None

    def lines(self, page: int, pages: int) -> list[str]:
        # The dial number is printed because it is what the recipient dials
        # to reply, and digits survive OCR. The hex ID does not: Tesseract
        # reads "1" as "l" in it (tests/test_render.py).
        reply = node_num_to_dial(node_id_to_num(self.sender_id))
        first = f"FROM {self.sender_name} ({self.sender_id})  REPLY {reply}"
        second = [self.received.strftime("%Y-%m-%d %H:%M %Z").strip()]
        if self.msg_id:
            second.append(f"MSG {self.msg_id}")
        second.append(f"PAGE {page}/{pages}")
        out = [first, "  ".join(second)]
        if self.missing:
            out.append("INCOMPLETE: part " + ", ".join(map(str, self.missing))
                       + " not received")
        return out


def load_font(size: int, path: str | None = None) -> ImageFont.FreeTypeFont:
    if path:
        return ImageFont.truetype(path, size)
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default(size)


def layout(text: str, columns: int) -> list[str]:
    """Wrap each source line to `columns`, keeping blank lines."""
    out = []
    for line in text.split("\n"):
        out.extend(textwrap.wrap(line, columns, break_long_words=True,
                                 break_on_hyphens=False) or [""])
    return out


def render(text: str, header: PageHeader, out_path: Path, *,
           paper: str = "letter", font_size: int = 32,
           font_path: str | None = None, margin: int = 80) -> int:
    """Write the TIFF and return the page count."""
    height = PAGE_HEIGHTS[paper]
    font = load_font(font_size, font_path)
    char_w = font.getlength("M")
    line_h = round(font_size * 1.25)
    columns = max(1, int((FAX_WIDTH - 2 * margin) // char_w))

    # Header lines are wrapped, never cut, so a long node name costs a line
    # on every page rather than hiding the reply number. Size the header for
    # a three-digit page count so every page has the same body area.
    def head(page: int, pages: int) -> list[str]:
        return [w for h in header.lines(page, pages) for w in layout(h, columns)]

    header_lines = len(head(999, 999))
    body_top = margin + header_lines * line_h + line_h // 2
    per_page = max(1, (height - body_top - margin) // line_h)

    lines = layout(text, columns)
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[]]

    images = []
    for number, page_lines in enumerate(pages, 1):
        img = Image.new("1", (FAX_WIDTH, height), 1)
        draw = ImageDraw.Draw(img)
        y = margin
        for line in head(number, len(pages)):
            draw.text((margin, y), line, font=font, fill=0)
            y += line_h
        rule_y = body_top - line_h // 4
        draw.line((margin, rule_y, FAX_WIDTH - margin, rule_y), fill=0, width=2)
        y = body_top
        for line in page_lines:
            draw.text((margin, y), line, font=font, fill=0)
            y += line_h
        images.append(img)

    images[0].save(out_path, format="TIFF", compression="group4", dpi=DPI,
                   save_all=True, append_images=images[1:])
    return len(images)
