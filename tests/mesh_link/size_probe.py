"""Simulation aid: which text payload sizes cross from node A to node B.

Usage: size_probe.py RELAY_PORT_A RELAY_PORT_B NODE_B_NUMBER

Connects to both nodes through the relay with the Meshtastic library, waits
until node A holds node B's public key, then sends direct messages of
several sizes from A to B with faxmesh.mesh.MeshSender and prints one line
per size. A size passes when node B delivers the same bytes to its client
and node A reports node B's acknowledgement.

Exit status 1 unless the 200 byte payload passes, because that is the size
faxmesh.framing splits to. The larger sizes are printed as an observation.
One byte above the protobuf limit of 233 must be refused before sending.
The probe does not show whether a message was encrypted with the channel
key or with node B's public key.
"""

import sys
import threading
import time

from meshtastic.tcp_interface import TCPInterface
from pubsub import pub

from faxmesh.mesh import MeshSendError, MeshSender, TEXT_PORT

SIZES = (200, 228, 233)
REQUIRED = 200
PAUSE = 3.0                 # the node refuses text packets that follow too fast


def main(argv: list[str]) -> int:
    port_a, port_b, node_b = int(argv[0]), int(argv[1]), int(argv[2])
    a = TCPInterface("127.0.0.1", portNumber=port_a, timeout=30)
    b = TCPInterface("127.0.0.1", portNumber=port_b, timeout=30)
    got: dict[bytes, dict] = {}
    arrived = threading.Condition()

    def on_text(packet=None, interface=None):
        if interface is b:
            with arrived:
                got[packet["decoded"]["payload"]] = packet
                arrived.notify_all()

    pub.subscribe(on_text, "meshtastic.receive.text")
    try:
        # A node announces itself when it starts, before the relay was
        # there to carry it. Ask node B for its node info until node A
        # holds B's public key.
        key = None
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and not key:
            a.sendData(b"", destinationId=node_b, portNum=4, wantResponse=True)  # NODEINFO_APP
            for _ in range(20):
                key = (a.nodes or {}).get(f"!{node_b:08x}", {}).get("user", {}).get("publicKey")
                if key:
                    break
                time.sleep(0.5)
        print(f"size probe: node A {'holds' if key else 'does not hold'} node B's public key")

        sender = MeshSender(a, ack_timeout=90)
        passed = {}
        for size in SIZES:
            payload = (f"probe {size} " + "x" * size)[:size]
            try:
                if size <= REQUIRED:
                    sender.send(node_b, payload)
                else:
                    # Above what MeshSender allows, so call the library directly.
                    done = threading.Event()
                    reply = {}
                    a.sendData(payload.encode(), destinationId=node_b, portNum=TEXT_PORT,
                               wantAck=True, onResponseAckPermitted=True,
                               onResponse=lambda p: (reply.update(p), done.set()))
                    if not done.wait(90):
                        raise MeshSendError("no acknowledgement within 90 seconds")
                    reason = reply.get("decoded", {}).get("routing", {}).get("errorReason", "NONE")
                    if reason != "NONE" or reply.get("from") != node_b:
                        raise MeshSendError(f"node A reported {reason} from !{reply.get('from', 0):08x}")
                with arrived:
                    ok = arrived.wait_for(lambda: payload.encode() in got, timeout=30)
                passed[size] = ok
                print(f"size probe: {size} bytes: acknowledged by node B, "
                      f"{'delivered unchanged' if ok else 'NOT delivered'} to node B's client")
            except MeshSendError as error:
                passed[size] = False
                print(f"size probe: {size} bytes: failed: {error}")
            time.sleep(PAUSE)
        try:
            a.sendData(b"x" * 234, destinationId=node_b, portNum=TEXT_PORT)
            print("size probe: 234 bytes: NOT refused by the library")
            return 1
        except Exception as error:
            print(f"size probe: 234 bytes: refused by the library before sending ({error})")
        if not passed.get(REQUIRED):
            return 1
        print(f"PASS: a {REQUIRED} byte direct message from node A arrived at node B and was acknowledged")
        return 0
    finally:
        a.close()
        b.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
