"""Send and receive fax text through a Meshtastic node.

MeshSender implements faxmesh.outbound.PacketSender. It sends each packet
as a text direct message with want_ack set and waits for the node to report
the acknowledgement. MeshReceiver takes the text packets a node delivers,
checks them, feeds them to faxmesh.framing.Reassembler and passes each
whole message to a handler. `python -m faxmesh.mesh` connects a receiver to
faxmesh.print_fax.queue_message().

The node is reached through an interface object from the Meshtastic Python
library. Only connect() and subscribe() import that library, so the two
classes run in the unit tests against a fake interface, without the library
and without a node. Install the library with "uv sync --locked --group mesh".

Everything a packet carries comes from whoever is on the mesh. The receiver
therefore accepts only text packets addressed to this node from a valid
sender number, caps the payload size, the parts per message, the unfinished
messages per sender and in total, and the messages handed on per hour. The
sender name is cut to one short ASCII line. A packet that fails a check is
dropped and counted, and no error reaches the library's reader thread.
"""

import argparse
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

from .addressing import AddressError, dial_to_node_num, node_num_to_dial, node_num_to_id
from .framing import DEFAULT_MAX_PARTS, DEFAULT_PAYLOAD_BYTES, Message, Reassembler
from .text import clean

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 4403                 # meshtasticd's TCP API port

# PortNum.TEXT_MESSAGE_APP in the Meshtastic protobufs, as a number and as
# the name the library puts in a received packet.
TEXT_PORT = 1
TEXT_PORT_NAME = "TEXT_MESSAGE_APP"
TEXT_TOPIC = "meshtastic.receive.text"

# Constants.DATA_PAYLOAD_LEN in the Meshtastic protobufs: the most a node
# accepts from the library in one packet. A received payload above it did
# not come from a conforming node.
MAX_RECEIVE_BYTES = 233
# What this gateway sends: the packet size faxmesh.framing splits to.
MAX_SEND_BYTES = DEFAULT_PAYLOAD_BYTES

# The firmware retransmits an unacknowledged packet before it reports a
# failure, so the report can take tens of seconds.
DEFAULT_ACK_TIMEOUT = 120.0

# Seconds from the start of one send to the start of the next. meshtasticd
# 2.7.26 refused a text packet from its client that started 1.9 seconds
# after the previous one and accepted one after 2.6 seconds (simulated
# nodes, 2026-11-27). Its refusal did not reach the library as a reply to
# the packet, so the sender saw only a timeout.
DEFAULT_SEND_INTERVAL = 3.0

MAX_PENDING_MESSAGES = 16           # unfinished messages, all senders
MAX_PENDING_PER_SENDER = 2
MAX_MESSAGES_PER_HOUR = 30          # whole messages passed to the handler
MAX_NAME_CHARS = 40


class MeshSendError(Exception):
    pass


def _check_peer(num: Any) -> int:
    """Return `num` if it is a node a fax can go to or come from.

    The round trip through faxmesh.addressing refuses node 0, the broadcast
    address and anything outside the 32-bit range.
    """
    if type(num) is not int:
        raise AddressError(f"node number is not an integer: {num!r}")
    return dial_to_node_num(node_num_to_dial(num))


def local_node_num(interface: Any) -> int:
    """Return the number of the node that `interface` is connected to."""
    info = getattr(interface, "myInfo", None)
    num = getattr(info, "my_node_num", None)
    try:
        return _check_peer(num)
    except AddressError:
        raise MeshSendError(f"the node reported no usable node number: {num!r}") from None


class MeshSender:
    """Send packets as acknowledged text direct messages through one node.

    send() returns when the node reports an acknowledgement for the packet.
    It raises MeshSendError when the node reports a failure or reports
    nothing within `ack_timeout` seconds. An acknowledgement that comes from
    a node other than the destination means another node repeated the
    packet. It is counted in `implicit_acks` and treated as sent, because
    the firmware stops retransmitting at that point.

    Two sends start at least `min_interval` seconds apart, because the node
    refuses text packets from its client that follow each other too fast.
    """

    def __init__(self, interface: Any, *, ack_timeout: float = DEFAULT_ACK_TIMEOUT,
                 min_interval: float | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Any] = time.sleep):
        self.interface = interface
        self.ack_timeout = ack_timeout
        self.min_interval = DEFAULT_SEND_INTERVAL if min_interval is None else min_interval
        self.clock = clock
        self.sleep = sleep
        self.own = local_node_num(interface)
        self.acked = 0
        self.implicit_acks = 0
        self._last_send: float | None = None

    def send(self, dest: int, payload: str) -> None:
        dest = _check_peer(dest)
        if dest == self.own:
            raise MeshSendError(f"destination {node_num_to_id(dest)} is this gateway's own node")
        try:
            data = payload.encode("ascii")
        except UnicodeEncodeError:
            raise MeshSendError("packet payload is not ASCII") from None
        if not 1 <= len(data) <= MAX_SEND_BYTES:
            raise MeshSendError(f"packet payload is {len(data)} bytes, allowed 1 to {MAX_SEND_BYTES}")

        if self._last_send is not None:
            wait = self._last_send + self.min_interval - self.clock()
            if wait > 0:
                self.sleep(wait)
        self._last_send = self.clock()

        done = threading.Event()
        reply: dict = {}

        def on_response(packet: dict) -> None:
            reply["packet"] = packet
            done.set()

        try:
            self.interface.sendData(data, destinationId=dest, portNum=TEXT_PORT,
                                    wantAck=True, onResponse=on_response,
                                    onResponseAckPermitted=True)
        except Exception as error:
            raise MeshSendError(f"the node refused the packet: {error}") from None
        if not done.wait(self.ack_timeout):
            raise MeshSendError(f"no acknowledgement from {node_num_to_id(dest)} "
                                f"within {self.ack_timeout:g} seconds")

        packet = reply["packet"] if isinstance(reply["packet"], dict) else {}
        decoded = packet.get("decoded")
        routing = decoded.get("routing") if isinstance(decoded, dict) else None
        reason = routing.get("errorReason", "NONE") if isinstance(routing, dict) else "no routing reply"
        if reason != "NONE":
            raise MeshSendError(f"the node reported {str(reason)[:40]} for a packet "
                                f"to {node_num_to_id(dest)}")
        if packet.get("from") == dest:
            self.acked += 1
        else:
            self.implicit_acks += 1


class MeshReceiver:
    """Check received text packets and pass whole messages to `handler`.

    on_packet() takes the packet dictionary the Meshtastic library
    publishes on "meshtastic.receive.text". tick() hands on messages that
    stayed incomplete past the Reassembler's timeout. Call it every few
    seconds. Both take a lock, because the library calls on_packet() from
    its own thread.

    `dropped` counts refused packets by reason. `handled` counts messages
    the handler returned from, and `failed` those it raised on.
    """

    def __init__(self, own: int, handler: Callable[[Message], Any], *,
                 reassembler: Reassembler | None = None,
                 clock: Callable[[], float] = time.time,
                 max_parts: int = DEFAULT_MAX_PARTS,
                 max_pending: int = MAX_PENDING_MESSAGES,
                 max_pending_per_sender: int = MAX_PENDING_PER_SENDER,
                 max_messages_per_hour: int = MAX_MESSAGES_PER_HOUR,
                 log: Callable[[str], Any] = lambda line: None):
        self.own = _check_peer(own)
        self.handler = handler
        self.reassembler = reassembler or Reassembler(
            max_parts=max_parts, max_pending=max_pending,
            max_pending_per_sender=max_pending_per_sender)
        self.clock = clock
        self.max_messages_per_hour = max_messages_per_hour
        self.log = log
        self.dropped: dict[str, int] = {}
        self.handled = 0
        self.failed = 0
        self._recent: deque[float] = deque()
        self._lock = threading.Lock()

    def _drop(self, reason: str) -> None:
        self.dropped[reason] = self.dropped.get(reason, 0) + 1
        self.log(f"dropped a packet: {reason}")

    def on_packet(self, packet: Any) -> None:
        try:
            with self._lock:
                self._on_packet(packet)
        except Exception as error:      # never raise into the library's thread
            self._drop(f"internal error {type(error).__name__}")

    def _on_packet(self, packet: Any) -> None:
        if not isinstance(packet, dict):
            return self._drop("not a packet dictionary")
        if packet.get("to") != self.own:
            return self._drop("not addressed to this node")
        try:
            sender = _check_peer(packet.get("from"))
        except AddressError:
            return self._drop("sender is not a valid node number")
        if sender == self.own:
            return self._drop("sender is this node")
        decoded = packet.get("decoded")
        if not isinstance(decoded, dict) or decoded.get("portnum") != TEXT_PORT_NAME:
            return self._drop("not a text packet")
        payload = decoded.get("payload")
        if not isinstance(payload, bytes) or not 1 <= len(payload) <= MAX_RECEIVE_BYTES:
            return self._drop("payload is empty, too long or not bytes")

        text = payload.decode("utf-8", "replace")
        if text.startswith("FX1 "):
            # A gateway sends printable ASCII and newlines only. Part bodies
            # are joined unchanged, so anything else is refused here.
            if not all(ch == "\n" or " " <= ch <= "~" for ch in text):
                return self._drop("FX1 packet is not printable ASCII")
        else:
            text = clean(text)          # a plain message from a Meshtastic app
            if not text:
                return self._drop("no printable text")

        now = self.clock()
        message = self.reassembler.add(sender, text, now)
        if message is None:
            if self.reassembler.last_refusal:
                self._drop(self.reassembler.last_refusal)
            return None
        self._deliver(message, now)

    def tick(self) -> None:
        with self._lock:
            now = self.clock()
            for message in self.reassembler.expire(now):
                self._deliver(message, now)

    def _deliver(self, message: Message, now: float) -> None:
        while self._recent and now - self._recent[0] >= 3600.0:
            self._recent.popleft()
        if len(self._recent) >= self.max_messages_per_hour:
            return self._drop("more whole messages than the hourly cap")
        self._recent.append(now)
        try:
            self.handler(message)
        except Exception as error:
            self.failed += 1
            self.log(f"message from {node_num_to_id(message.sender)} not handled: "
                     f"{type(error).__name__}: {str(error)[:200]}")
            return
        self.handled += 1


def sender_name(interface: Any, sender: int) -> str | None:
    """Return the sender's long name from the node's database, bounded.

    The name was set by the sender. It is cleaned to one ASCII line of at
    most MAX_NAME_CHARS characters, and None is returned when nothing is left.
    """
    try:
        user = interface.nodes[node_num_to_id(sender)]["user"]
        name = user["longName"]
    except (AttributeError, KeyError, TypeError):
        return None
    if not isinstance(name, str):
        return None
    name = " ".join(clean(name[:4 * MAX_NAME_CHARS]).split())[:MAX_NAME_CHARS].strip()
    return name or None


def connect(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, *, timeout: int = 60) -> Any:
    """Open the Meshtastic library's TCP interface to a node and return it."""
    try:
        from meshtastic.tcp_interface import TCPInterface
    except ImportError:
        raise MeshSendError("the Meshtastic library is not installed. "
                            "Run: uv sync --locked --group mesh") from None
    try:
        return TCPInterface(host, portNumber=port, timeout=timeout)
    except Exception as error:
        raise MeshSendError(f"cannot connect to the node at {host}:{port}: {error}") from None


def subscribe(interface: Any, receiver: MeshReceiver) -> Callable:
    """Deliver the text packets of `interface` to `receiver`.

    Returns the listener. The caller must keep a reference to it, because
    the library's publisher holds listeners weakly.
    """
    from pubsub import pub

    def listener(packet=None, interface=None, _mine=interface):
        if interface is _mine:
            receiver.on_packet(packet)

    pub.subscribe(listener, TEXT_TOPIC)
    return listener


def parse_node(value: str) -> tuple[str, int]:
    """Parse "host:port" or "host" for a command line."""
    host, sep, port = value.rpartition(":")
    if not sep:
        return value, DEFAULT_PORT
    if not host or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise argparse.ArgumentTypeError(f"expected host:port, got {value!r}")
    return host, int(port)


def main(argv: list[str] | None = None) -> int:
    from .print_fax import DEFAULT_SPOOL, queue_message

    parser = argparse.ArgumentParser(
        description="Receive mesh messages from a Meshtastic node and queue each one "
                    "as a fax to the local machine.")
    parser.add_argument("--node", type=parse_node, default=(DEFAULT_HOST, DEFAULT_PORT),
                        metavar="HOST:PORT",
                        help=f"the node's TCP API (default {DEFAULT_HOST}:{DEFAULT_PORT})")
    parser.add_argument("--spool", type=Path, default=DEFAULT_SPOOL,
                        help=f"Asterisk spool directory (default {DEFAULT_SPOOL})")
    parser.add_argument("--paper", choices=("letter", "a4"), default="letter")
    parser.add_argument("--count", type=int, default=0,
                        help="exit after this many messages (default 0: run until stopped)")
    parser.add_argument("--timeout", type=float, default=0.0,
                        help="exit with status 1 after this many seconds (default 0: none)")
    args = parser.parse_args(argv)

    def say(line: str) -> None:
        print(line, flush=True)

    interface = connect(*args.node)
    try:
        def handle(message: Message) -> None:
            queued = queue_message(message, spool=args.spool, paper=args.paper,
                                   sender_name=sender_name(interface, message.sender))
            say(f"queued {queued.call_file} for {queued.tiff}, {queued.pages} pages, "
                f"from {node_num_to_dial(message.sender)} ({node_num_to_id(message.sender)}), "
                f"msg {message.msg_id or 'none'}, {len(message.text)} characters"
                + ("" if message.complete else f", missing parts {message.missing}"))

        receiver = MeshReceiver(local_node_num(interface), handle, log=say)
        listener = subscribe(interface, receiver)
        say(f"listening as node {node_num_to_dial(receiver.own)} "
            f"({node_num_to_id(receiver.own)}) on {args.node[0]}:{args.node[1]}")
        started = time.monotonic()
        try:
            while not args.count or receiver.handled < args.count:
                if args.timeout and time.monotonic() - started > args.timeout:
                    say(f"timed out after {args.timeout:g} seconds with "
                        f"{receiver.handled} messages")
                    return 1
                time.sleep(0.5)
                receiver.tick()
        except KeyboardInterrupt:
            pass
        del listener
        return 0
    finally:
        interface.close()


if __name__ == "__main__":
    sys.exit(main())
