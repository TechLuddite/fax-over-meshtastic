"""Simulation aid: carry radio packets between two simulated Meshtastic nodes.

A meshtasticd node with a simulated radio hands each packet it would
transmit to its TCP API client as a SIMULATOR_APP packet, and treats a
SIMULATOR_APP packet from that client as a packet heard on the air. The node
serves one TCP client at a time. This relay is therefore each node's only
client, and the gateway programs connect to the relay instead:

    gateway A  ->  relay 127.0.0.1:<listen A>  ->  node A
    gateway B  ->  relay 127.0.0.1:<listen B>  ->  node B

For each API frame from a node:
  - a SIMULATOR_APP packet is sent to every other node as heard on the air,
    and is not passed to the gateway,
  - any other frame is passed to the gateway connected for that node, or
    dropped when none is connected.
Frames from a gateway go to its node unchanged.

The relay listens on 127.0.0.1 only and connects to nodes on 127.0.0.1 only.
It asks each node for its configuration once at start, so that the node has
a configured client before a gateway connects. It exits with status 1 when a
node closes its connection.

Usage: relay.py LISTEN_PORT:NODE_PORT LISTEN_PORT:NODE_PORT
It prints one line per relayed radio packet.
"""

import os
import socket
import sys
import threading

from meshtastic.protobuf import mesh_pb2, portnums_pb2

HOST = "127.0.0.1"
START1, START2 = 0x94, 0xC3
MAX_FRAME = 512                 # MAX_TO_FROM_RADIO_SIZE in the stream protocol
RSSI, SNR = -50, 10.0           # reported to the hearing node


def frame(body: bytes) -> bytes:
    return bytes([START1, START2, len(body) >> 8, len(body) & 0xFF]) + body


def read_frames(sock: socket.socket):
    """Yield the body of each stream frame from `sock` until it closes.

    Bytes outside a frame are skipped. The library sends a run of START2
    bytes before its first frame, and those end here.
    """
    buf = bytearray()
    while True:
        try:
            chunk = sock.recv(4096)
        except OSError:
            return
        if not chunk:
            return
        buf += chunk
        while True:
            start = buf.find(bytes([START1, START2]))
            if start < 0:
                # Keep a trailing START1, its START2 may be in the next chunk.
                del buf[:len(buf) - 1 if buf.endswith(bytes([START1])) else len(buf)]
                break
            del buf[:start]
            if len(buf) < 4:
                break
            length = (buf[2] << 8) | buf[3]
            if length > MAX_FRAME:
                del buf[:2]
                continue
            if len(buf) < 4 + length:
                break
            yield bytes(buf[4:4 + length])
            del buf[:4 + length]


def say(line: str) -> None:
    print(line, flush=True)


class Link:
    """One node, the relay's connection to it, and the gateway connected for it."""

    def __init__(self, listen_port: int, node_port: int):
        self.listen_port = listen_port
        self.node_port = node_port
        self.others: list["Link"] = []
        self.node = socket.create_connection((HOST, node_port), timeout=10)
        self.node.settimeout(None)
        self.node_lock = threading.Lock()
        self.client: socket.socket | None = None
        self.client_lock = threading.Lock()
        self.server = socket.create_server((HOST, listen_port))
        self.relayed = 0

    def to_node(self, body: bytes) -> None:
        with self.node_lock:
            self.node.sendall(frame(body))

    def to_client(self, body: bytes) -> None:
        with self.client_lock:
            if self.client is None:
                return
            try:
                self.client.sendall(frame(body))
            except OSError:
                self.client = None

    def start(self) -> None:
        threading.Thread(target=self.from_node, daemon=True).start()
        threading.Thread(target=self.accept, daemon=True).start()
        self.to_node(mesh_pb2.ToRadio(want_config_id=1).SerializeToString())

    def from_node(self) -> None:
        for body in read_frames(self.node):
            message = mesh_pb2.FromRadio()
            try:
                message.ParseFromString(body)
            except Exception:
                continue
            packet = message.packet
            if (message.HasField("packet") and packet.HasField("decoded")
                    and packet.decoded.portnum == portnums_pb2.PortNum.SIMULATOR_APP):
                self.on_air(packet)
            else:
                self.to_client(body)
        say(f"relay: node on port {self.node_port} closed its connection")
        os._exit(1)

    def on_air(self, packet: mesh_pb2.MeshPacket) -> None:
        heard = mesh_pb2.MeshPacket()
        heard.CopyFrom(packet)
        heard.rx_rssi = RSSI
        heard.rx_snr = SNR
        body = mesh_pb2.ToRadio(packet=heard).SerializeToString()
        for other in self.others:
            other.to_node(body)
            self.relayed += 1
            say(f"relay: radio packet {self.node_port} -> {other.node_port}, "
                f"id {packet.id:08x}, from !{getattr(packet, 'from'):08x} to !{packet.to:08x}, "
                f"{len(packet.decoded.payload)} bytes")

    def accept(self) -> None:
        while True:
            client, _ = self.server.accept()
            with self.client_lock:
                if self.client is not None:
                    # One client at a time, as the node itself does.
                    try:
                        self.client.close()
                    except OSError:
                        pass
                self.client = client
            threading.Thread(target=self.from_client, args=(client,), daemon=True).start()

    def from_client(self, client: socket.socket) -> None:
        for body in read_frames(client):
            self.to_node(body)
        with self.client_lock:
            if self.client is client:
                self.client = None
        try:
            client.close()
        except OSError:
            pass


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__.strip().split("\n\n")[-1], file=sys.stderr)
        return 2
    links = []
    for pair in argv:
        listen_port, node_port = (int(value) for value in pair.split(":"))
        links.append(Link(listen_port, node_port))
    for link in links:
        link.others = [other for other in links if other is not link]
    for link in links:
        link.start()
        say(f"relay: {HOST}:{link.listen_port} -> node {HOST}:{link.node_port}")
    threading.Event().wait()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
