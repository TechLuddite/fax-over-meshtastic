"""faxmesh.mesh against a fake interface: no Meshtastic library, no node."""

import threading
from types import SimpleNamespace

import pytest

from faxmesh import mesh, outbound
from faxmesh.addressing import AddressError
from faxmesh.framing import split
from faxmesh.mesh import MeshReceiver, MeshSendError, MeshSender, sender_name

OWN = 0xA1B2C3D3
PEER = 0xA1B2C3D4            # dial 2712847316


class FakeInterface:
    """Stands in for the library's TCPInterface.

    `reply` chooses what the node reports for each sent packet: "ack" from
    the destination, "implicit" from another node, an error name, or None
    for no report at all.
    """

    def __init__(self, own=OWN, reply="ack"):
        self.myInfo = SimpleNamespace(my_node_num=own)
        self.reply = reply
        self.sent = []
        self.nodes = {}
        self.closed = False

    def sendData(self, data, destinationId, portNum, wantAck, onResponse,
                 onResponseAckPermitted):
        self.sent.append(SimpleNamespace(data=data, dest=destinationId, port=portNum,
                                         want_ack=wantAck, ack_permitted=onResponseAckPermitted))
        if self.reply is None:
            return
        source = destinationId if self.reply != "implicit" else self.myInfo.my_node_num
        reason = "NONE" if self.reply in ("ack", "implicit") else self.reply
        packet = {"from": source, "decoded": {"routing": {"errorReason": reason}}}
        # The library calls back from its reader thread.
        threading.Thread(target=onResponse, args=(packet,)).start()

    def close(self):
        self.closed = True


def text_packet(payload, *, sender=PEER, to=OWN, portnum="TEXT_MESSAGE_APP"):
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return {"from": sender, "to": to, "decoded": {"portnum": portnum, "payload": payload}}


def receiver(**kwargs):
    got = []
    clock = kwargs.pop("clock", lambda: 1000.0)
    return MeshReceiver(OWN, got.append, clock=clock, **kwargs), got


@pytest.fixture(autouse=True)
def no_send_pause(monkeypatch):
    """Senders built without min_interval do not pause between packets."""
    monkeypatch.setattr(mesh, "DEFAULT_SEND_INTERVAL", 0.0)


# --- MeshSender ---------------------------------------------------------------

def test_sends_start_at_least_the_interval_apart():
    now = [100.0]
    slept = []

    def sleep(seconds):
        slept.append(round(seconds, 3))
        now[0] += seconds

    sender = MeshSender(FakeInterface(), ack_timeout=5, min_interval=3.0,
                        clock=lambda: now[0], sleep=sleep)
    sender.send(PEER, "one")            # the first send does not wait
    now[0] += 1.0
    sender.send(PEER, "two")            # 1 second after the first: waits 2 more
    now[0] += 5.0
    sender.send(PEER, "three")          # already more than the interval
    assert slept == [2.0]


def test_send_is_an_acknowledged_text_direct_message():
    interface = FakeInterface()
    sender = MeshSender(interface, ack_timeout=5)
    sender.send(PEER, "FX1 abc123 1/1\nhello")
    (sent,) = interface.sent
    assert sent.data == b"FX1 abc123 1/1\nhello"
    assert (sent.dest, sent.port, sent.want_ack, sent.ack_permitted) == (PEER, 1, True, True)
    assert (sender.acked, sender.implicit_acks) == (1, 0)


def test_send_counts_an_acknowledgement_from_another_node_as_implicit():
    sender = MeshSender(FakeInterface(reply="implicit"), ack_timeout=5)
    sender.send(PEER, "text")
    assert (sender.acked, sender.implicit_acks) == (0, 1)


def test_send_raises_when_the_node_reports_a_failure():
    sender = MeshSender(FakeInterface(reply="MAX_RETRANSMIT"), ack_timeout=5)
    with pytest.raises(MeshSendError, match="MAX_RETRANSMIT"):
        sender.send(PEER, "text")


def test_send_raises_when_no_acknowledgement_arrives():
    sender = MeshSender(FakeInterface(reply=None), ack_timeout=0.05)
    with pytest.raises(MeshSendError, match="no acknowledgement"):
        sender.send(PEER, "text")


def test_send_raises_when_the_library_raises():
    interface = FakeInterface()
    interface.sendData = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("socket closed"))
    with pytest.raises(MeshSendError, match="refused the packet"):
        MeshSender(interface).send(PEER, "text")


@pytest.mark.parametrize("dest", [0, 0xFFFFFFFF, 0x1_0000_0000, -1, "!a1b2c3d4", None, True])
def test_send_refuses_a_destination_that_is_not_a_node(dest):
    interface = FakeInterface()
    with pytest.raises(AddressError):
        MeshSender(interface).send(dest, "text")
    assert interface.sent == []


def test_send_refuses_its_own_node_and_bad_payloads():
    interface = FakeInterface()
    sender = MeshSender(interface)
    for dest, payload in [(OWN, "text"), (PEER, ""), (PEER, "x" * 201), (PEER, "snow ☃")]:
        with pytest.raises(MeshSendError):
            sender.send(dest, payload)
    assert interface.sent == []
    sender.send(PEER, "x" * 200)
    assert len(interface.sent) == 1


def test_sender_needs_a_node_number_from_the_interface():
    with pytest.raises(MeshSendError, match="no usable node number"):
        MeshSender(SimpleNamespace(myInfo=None))
    with pytest.raises(MeshSendError):
        MeshSender(FakeInterface(own=0))


# --- MeshReceiver -------------------------------------------------------------

def test_parts_from_the_mesh_reassemble_to_the_sent_text():
    text = "first line\n" + "alpha bravo charlie " * 30
    parts = split(text, msg_id="abc123")
    assert len(parts) > 2
    rx, got = receiver()
    for part in reversed(parts):               # any order
        rx.on_packet(text_packet(part))
    (message,) = got
    assert (message.sender, message.msg_id, message.text) == (PEER, "abc123", text)
    assert message.complete and rx.handled == 1 and rx.dropped == {}


def test_sender_and_receiver_work_end_to_end_through_a_fake_link():
    rx, got = receiver()

    class Link(FakeInterface):
        def sendData(self, data, destinationId, **kwargs):
            rx.on_packet(text_packet(data, sender=PEER, to=destinationId))
            super().sendData(data, destinationId, **kwargs)

    sender = MeshSender(Link(own=PEER), ack_timeout=5)
    for part in split("word " * 100, msg_id="0a0b0c"):
        sender.send(OWN, part)
    assert [m.text for m in got] == ["word " * 100]


def test_a_plain_app_message_is_cleaned_and_handed_on():
    rx, got = receiver()
    rx.on_packet(text_packet("Café  at “noon”\r\n"))
    assert [(m.sender, m.msg_id, m.text) for m in got] == [(PEER, None, 'Cafe at "noon"')]


@pytest.mark.parametrize("packet, reason", [
    ("not a dict", "not a packet dictionary"),
    (text_packet("hi", to=0xFFFFFFFF), "not addressed to this node"),
    (text_packet("hi", to=PEER), "not addressed to this node"),
    (text_packet("hi", sender=0), "sender is not a valid node number"),
    (text_packet("hi", sender=0xFFFFFFFF), "sender is not a valid node number"),
    (text_packet("hi", sender="!a1b2c3d4"), "sender is not a valid node number"),
    (text_packet("hi", sender=2 ** 40), "sender is not a valid node number"),
    (text_packet("hi", sender=OWN), "sender is this node"),
    (text_packet("hi", portnum="POSITION_APP"), "not a text packet"),
    ({"from": PEER, "to": OWN}, "not a text packet"),
    ({"from": PEER, "to": OWN, "decoded": "text"}, "not a text packet"),
    (text_packet(b""), "payload is empty, too long or not bytes"),
    (text_packet(b"x" * 234), "payload is empty, too long or not bytes"),
    ({"from": PEER, "to": OWN, "decoded": {"portnum": "TEXT_MESSAGE_APP", "payload": "str"}},
     "payload is empty, too long or not bytes"),
    (text_packet("☃ ☃"), "no printable text"),
    (text_packet(b"FX1 abc123 1/1\nbell \x07"), "FX1 packet is not printable ASCII"),
    (text_packet(b"FX1 abc123 1/1\n\xff\xfe"), "FX1 packet is not printable ASCII"),
    (text_packet("FX1 abc123 1/21\nx"), "header claims more than 20 parts"),
    (text_packet("FX1 abc123 3/2\nx"), "part number outside the header's total"),
])
def test_refused_packets_are_dropped_and_counted(packet, reason):
    rx, got = receiver()
    rx.on_packet(packet)
    assert got == [] and rx.dropped == {reason: 1}


def test_a_233_byte_payload_is_accepted():
    rx, got = receiver()
    rx.on_packet(text_packet(b"y" * 233))
    assert [len(m.text) for m in got] == [233]


def test_unfinished_messages_are_capped_per_sender_and_in_total():
    rx, got = receiver(max_pending=3, max_pending_per_sender=2)
    rx.on_packet(text_packet("FX1 000001 1/2\na"))
    rx.on_packet(text_packet("FX1 000002 1/2\na"))
    rx.on_packet(text_packet("FX1 000003 1/2\na"))
    assert rx.dropped == {"too many unfinished messages from one sender": 1}
    rx.on_packet(text_packet("FX1 000001 1/2\na", sender=PEER + 1))
    rx.on_packet(text_packet("FX1 000001 1/2\na", sender=PEER + 2))
    assert rx.dropped["too many unfinished messages"] == 1
    assert rx.reassembler.pending_count == 3 and got == []
    rx.on_packet(text_packet("FX1 000002 2/2\nb"))     # a stored message still completes
    assert [m.text for m in got] == ["ab"]


def test_whole_messages_are_capped_per_hour():
    now = [0.0]
    rx, got = receiver(clock=lambda: now[0], max_messages_per_hour=2)
    for _ in range(3):
        rx.on_packet(text_packet("print me"))
    assert len(got) == 2 and rx.dropped == {"more whole messages than the hourly cap": 1}
    now[0] = 3600.0
    rx.on_packet(text_packet("print me"))
    assert len(got) == 3


def test_tick_hands_on_an_incomplete_message_after_the_timeout():
    now = [0.0]
    rx, got = receiver(clock=lambda: now[0])
    rx.on_packet(text_packet("FX1 abc123 1/2\nfirst half"))
    rx.tick()
    assert got == []
    now[0] = 601.0
    rx.tick()
    (message,) = got
    assert message.missing == [2] and "[part 2 of 2 missing]" in message.text


def test_a_failing_handler_does_not_raise_into_the_caller():
    log = []

    def handler(message):
        raise ValueError("message text is empty")

    rx = MeshReceiver(OWN, handler, log=log.append)
    rx.on_packet(text_packet("hello"))
    assert (rx.handled, rx.failed) == (0, 1)
    assert "ValueError" in log[0]


def test_an_unexpected_error_is_counted_not_raised():
    rx, _ = receiver(clock=lambda: 1 / 0)
    rx.on_packet(text_packet("hello"))
    assert rx.dropped == {"internal error ZeroDivisionError": 1}


def test_receiver_refuses_an_own_number_that_is_not_a_node():
    with pytest.raises(AddressError):
        MeshReceiver(0xFFFFFFFF, lambda message: None)


# --- sender_name --------------------------------------------------------------

def test_sender_name_is_one_short_ascii_line():
    interface = FakeInterface()
    interface.nodes = {"!a1b2c3d4": {"user": {"longName": "North\nRidge  ☃ station " + "x" * 500}}}
    name = sender_name(interface, PEER)
    assert name.startswith("North Ridge station x") and len(name) == 40
    assert "\n" not in name and name.isascii()


@pytest.mark.parametrize("nodes", [None, {}, {"!a1b2c3d4": {}}, {"!a1b2c3d4": {"user": {"longName": 7}}},
                                   {"!a1b2c3d4": {"user": {"longName": "☃"}}}])
def test_sender_name_is_none_when_the_node_database_has_no_usable_name(nodes):
    interface = FakeInterface()
    interface.nodes = nodes
    assert sender_name(interface, PEER) is None


# --- command lines ------------------------------------------------------------

def test_parse_node():
    assert mesh.parse_node("127.0.0.1:4413") == ("127.0.0.1", 4413)
    assert mesh.parse_node("gateway") == ("gateway", 4403)
    for bad in ("host:", ":4403", "host:0", "host:70000", "host:port"):
        with pytest.raises(Exception):
            mesh.parse_node(bad)


def test_connect_reports_a_missing_library(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_meshtastic(name, *args, **kwargs):
        if name.startswith("meshtastic"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_meshtastic)
    with pytest.raises(MeshSendError, match="not installed"):
        mesh.connect()


def test_outbound_command_line_sends_through_a_node(tmp_path, monkeypatch, capsys):
    from PIL import Image
    name = "2712847316-1764243000.7"
    Image.new("1", (1728, 100), 1).save(tmp_path / f"{name}.tif", format="TIFF",
                                        compression="group4", dpi=(204, 196))
    marker = tmp_path / f"{name}.done"
    marker.write_text(f"FXM1 dial=2712847316 status=SUCCESS pages=1 tiff={name}.tif end")
    interface = FakeInterface()
    seen = {}

    def fake_connect(host, port):
        seen["node"] = (host, port)
        return interface

    monkeypatch.setattr(mesh, "connect", fake_connect)
    monkeypatch.setattr("faxmesh.ocr.subprocess.run", lambda args, **kwargs: SimpleNamespace(
        returncode=0, stdout=b"word " * 60, stderr=b""))
    assert outbound.main([str(marker), "--node", "127.0.0.1:4413"]) == 0
    out = capsys.readouterr().out
    assert seen["node"] == ("127.0.0.1", 4413)
    assert len(interface.sent) == 2 and all(s.dest == PEER for s in interface.sent)
    assert "sent 2 packets to node 2712847316 (!a1b2c3d4) through 127.0.0.1:4413" in out
    assert "2 acknowledged by the destination, 0 by another node" in out
    assert interface.closed
    assert list(tmp_path.glob("*.pkt")) == []


def test_receive_command_line_queues_a_fax(tmp_path, monkeypatch, capsys):
    for sub in ("fax-out", "outgoing", "tmp"):
        (tmp_path / sub).mkdir()
    interface = FakeInterface()
    interface.nodes = {"!a1b2c3d4": {"user": {"longName": "Ridge"}}}

    def fake_subscribe(iface, rx):
        for part in split("MEET AT THE NORTH GATE " * 12, msg_id="abc123"):
            rx.on_packet(text_packet(part))
        return object()

    monkeypatch.setattr(mesh, "connect", lambda host, port: interface)
    monkeypatch.setattr(mesh, "subscribe", fake_subscribe)
    assert mesh.main(["--spool", str(tmp_path), "--count", "1", "--timeout", "5"]) == 0
    out = capsys.readouterr().out
    assert "listening as node 2712847315 (!a1b2c3d3) on 127.0.0.1:4403" in out
    assert "from 2712847316 (!a1b2c3d4), msg abc123, 276 characters" in out
    (call_file,) = (tmp_path / "outgoing").glob("*.call")
    (tiff,) = (tmp_path / "fax-out").glob("2712847316-*.tif")
    assert f"Setvar: FAXFILE={tiff}" in call_file.read_text()
    assert interface.closed


def test_receive_command_line_times_out(tmp_path, monkeypatch, capsys):
    interface = FakeInterface()
    monkeypatch.setattr(mesh, "connect", lambda host, port: interface)
    monkeypatch.setattr(mesh, "subscribe", lambda iface, rx: object())
    assert mesh.main(["--spool", str(tmp_path), "--count", "1", "--timeout", "0.1"]) == 1
    assert "timed out" in capsys.readouterr().out and interface.closed
