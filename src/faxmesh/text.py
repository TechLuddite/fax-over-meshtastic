"""Normalise text before it goes on the mesh."""

import re
import unicodedata

# Characters NFKD does not decompose to ASCII but that OCR and phone
# keyboards produce often.
_REPLACEMENTS = {
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", "…": "...", " ": " ",
    "ß": "ss", "æ": "ae", "Æ": "AE", "ø": "o", "Ø": "O",
}


def to_ascii(text: str) -> str:
    """Transliterate to printable ASCII, dropping what has no equivalent."""
    text = "".join(_REPLACEMENTS.get(ch, ch) for ch in text)
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if ch == "\n" or (" " <= ch <= "~"))


def clean(text: str) -> str:
    """ASCII only, runs of spaces collapsed, at most one blank line in a row."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = to_ascii(text)
    lines = [re.sub(r" {2,}", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
