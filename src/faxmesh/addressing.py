"""Convert between dialled digits and Meshtastic node numbers.

A node number is a 32-bit unsigned integer. The apps show it as "!" plus
eight lowercase hex characters. Senders dial it in decimal, padded to ten
digits, because a keypad has no hex letters.
"""

import re

DIAL_LENGTH = 10
MAX_NODE_NUM = 0xFFFFFFFF
# Firmware reserves 0xFFFFFFFF as the broadcast address. A fax is always a
# direct message, so the dial plan refuses it.
BROADCAST_NUM = 0xFFFFFFFF

_NODE_ID_RE = re.compile(r"^!([0-9a-fA-F]{8})$")


class AddressError(ValueError):
    pass


def dial_to_node_num(digits: str) -> int:
    """Return the node number for a ten-digit dial string."""
    if len(digits) != DIAL_LENGTH or not digits.isdigit() or not digits.isascii():
        raise AddressError(f"dial string must be {DIAL_LENGTH} ASCII digits: {digits!r}")
    num = int(digits)
    if num > MAX_NODE_NUM:
        raise AddressError(f"dial string exceeds the 32-bit node range: {digits}")
    if num == BROADCAST_NUM:
        raise AddressError("dial string is the broadcast address")
    if num == 0:
        raise AddressError("dial string is node 0")
    return num


def node_num_to_dial(num: int) -> str:
    """Return the ten-digit dial string for a node number."""
    _check_num(num)
    return f"{num:0{DIAL_LENGTH}d}"


def node_num_to_id(num: int) -> str:
    """Return the "!xxxxxxxx" form the Meshtastic apps display."""
    _check_num(num)
    return f"!{num:08x}"


def node_id_to_num(node_id: str) -> int:
    """Parse the "!xxxxxxxx" form into a node number."""
    match = _NODE_ID_RE.match(node_id)
    if not match:
        raise AddressError(f"node ID must be '!' plus 8 hex characters: {node_id!r}")
    return int(match.group(1), 16)


def dial_to_node_id(digits: str) -> str:
    return node_num_to_id(dial_to_node_num(digits))


def _check_num(num: int) -> None:
    if not 0 <= num <= MAX_NODE_NUM:
        raise AddressError(f"node number out of 32-bit range: {num}")
