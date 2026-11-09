"""Split a message into mesh-sized parts and put the parts back together.

Wire format of one part, ASCII:

    FX1 <msg id, 6 hex> <part>/<total>\n<body>

The sender's node number is not in the header. The receiver takes it from
the packet's "from" field. A text packet that does not match the header is
a plain direct message from a Meshtastic app and is treated as one complete
message.

Part bodies concatenate to the original text exactly. Splits fall after a
newline or a space where one exists inside the byte budget.
"""

import re
import secrets
from dataclasses import dataclass, field

# Meshtastic protobufs (mesh.proto, Constants.DATA_PAYLOAD_LEN) cap the
# Data.payload field at 233 bytes. Firmware takes 12 more bytes from the
# radio frame for PKI direct messages (MESHTASTIC_PKC_OVERHEAD in
# src/mesh/RadioInterface.h). 200 leaves margin for both. Checked against
# protobufs master and firmware master on 2026-11-08, not against a radio.
DEFAULT_PAYLOAD_BYTES = 200

# Airtime cap, risk R2 in docs/design.md. About two full pages of text.
DEFAULT_MAX_PARTS = 20

MAGIC = "FX1"
_HEADER_RE = re.compile(r"^FX1 ([0-9a-f]{6}) (\d{1,2})/(\d{1,2})\n")
_MAX_HEADER_BYTES = len(f"{MAGIC} ffffff 99/99\n")


class MessageTooLong(ValueError):
    pass


def new_msg_id() -> str:
    return secrets.token_hex(3)


def split(text: str, msg_id: str | None = None,
          payload_bytes: int = DEFAULT_PAYLOAD_BYTES,
          max_parts: int = DEFAULT_MAX_PARTS) -> list[str]:
    """Return the packet payloads for one message. Text must be ASCII."""
    if not text.isascii():
        raise ValueError("text must be ASCII; run faxmesh.text.clean first")
    if not text:
        raise ValueError("text is empty")
    if max_parts > 99:
        raise ValueError("the header holds at most 99 parts")
    msg_id = msg_id or new_msg_id()
    if not re.fullmatch(r"[0-9a-f]{6}", msg_id):
        raise ValueError(f"msg_id must be 6 lowercase hex characters: {msg_id!r}")

    budget = payload_bytes - _MAX_HEADER_BYTES
    if budget < 1:
        raise ValueError("payload_bytes leaves no room for a body")

    bodies = []
    rest = text
    while rest:
        if len(rest) <= budget:
            bodies.append(rest)
            break
        window = rest[:budget]
        cut = max(window.rfind("\n"), window.rfind(" "))
        cut = cut + 1 if cut > 0 else budget
        bodies.append(rest[:cut])
        rest = rest[cut:]
        if len(bodies) > max_parts:
            break

    if len(bodies) > max_parts:
        raise MessageTooLong(
            f"message needs more than {max_parts} parts of {payload_bytes} bytes")

    total = len(bodies)
    return [f"{MAGIC} {msg_id} {i}/{total}\n{body}" for i, body in enumerate(bodies, 1)]


@dataclass
class Message:
    sender: int
    msg_id: str | None          # None for a plain app message
    text: str
    first_seen: float
    missing: list[int] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.missing


@dataclass
class _Pending:
    total: int
    first_seen: float
    parts: dict[int, str] = field(default_factory=dict)


class Reassembler:
    """Collect parts per (sender, msg id).

    add() returns a Message once every part has arrived. expire() returns
    messages that are still incomplete after `timeout` seconds, with a
    marker in place of each missing part. The caller supplies `now`, so
    the class has no clock of its own.
    """

    def __init__(self, timeout: float = 600.0, dedup_window: float = 3600.0):
        self.timeout = timeout
        self.dedup_window = dedup_window
        self._pending: dict[tuple[int, str], _Pending] = {}
        self._done: dict[tuple[int, str], float] = {}

    def add(self, sender: int, payload: str, now: float) -> Message | None:
        match = _HEADER_RE.match(payload)
        if not match:
            return Message(sender=sender, msg_id=None, text=payload, first_seen=now)

        msg_id, part, total = match.group(1), int(match.group(2)), int(match.group(3))
        body = payload[match.end():]
        key = (sender, msg_id)
        if key in self._done or not 1 <= part <= total:
            return None  # retransmit of a finished message, or a bad header

        pending = self._pending.setdefault(key, _Pending(total=total, first_seen=now))
        if pending.total != total:
            return None  # header disagrees with earlier parts
        pending.parts.setdefault(part, body)

        if len(pending.parts) < total:
            return None
        del self._pending[key]
        self._done[key] = now
        text = "".join(pending.parts[i] for i in range(1, total + 1))
        return Message(sender=sender, msg_id=msg_id, text=text, first_seen=pending.first_seen)

    def expire(self, now: float) -> list[Message]:
        out = []
        for key, pending in list(self._pending.items()):
            if now - pending.first_seen < self.timeout:
                continue
            del self._pending[key]
            self._done[key] = now
            missing = [i for i in range(1, pending.total + 1) if i not in pending.parts]
            text = "".join(
                pending.parts.get(i, f"\n[part {i} of {pending.total} missing]\n")
                for i in range(1, pending.total + 1))
            out.append(Message(sender=key[0], msg_id=key[1], text=text,
                               first_seen=pending.first_seen, missing=missing))
        for key, done_at in list(self._done.items()):
            if now - done_at >= self.dedup_window:
                del self._done[key]
        return out

    @property
    def pending_count(self) -> int:
        return len(self._pending)
