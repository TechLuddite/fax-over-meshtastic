# fax-over-meshtastic

A fax gateway at each end of a Meshtastic LoRa mesh. Each gateway is a Raspberry Pi running Asterisk, an analogue telephone adapter (ATA) and a Meshtastic node. A sender dials the destination node number in decimal, padded to ten digits. The sending gateway receives the fax locally, runs OCR, and sends the text store-and-forward over the mesh. The receiving gateway renders the text to a TIFF and faxes it to its local machine. Plain Meshtastic direct messages to a gateway node also print as faxes.

No PSTN line is used. The only calls are between each fax machine and its own gateway.

Status: idea stage. The technical design is a draft and has not been reviewed.

Prototype order:

1. Asterisk receives a fax from the local machine into a TIFF.
2. Inbound path: mesh text to printed fax.
3. OCR and the outbound path: fax to mesh text.
4. A second gateway at real distance.

## Development

Run the tests with `vm/test.sh` (see Sandbox). The OCR tests run only when `tesseract` is on `PATH`.

## Dependencies

No third-party code lives in this repository. Python packages are declared in `pyproject.toml` and pinned with hashes in `uv.lock`. System packages for the gateway (Asterisk, SpanDSP, Tesseract) will be installed by a setup script that pins versions.

## Layout

- `src/faxmesh/addressing.py`: ten-digit dial string to and from a node number.
- `src/faxmesh/text.py`: ASCII normalisation before transmission.
- `src/faxmesh/framing.py`: split a message into mesh packets, reassemble with dedup and timeout.
- `src/faxmesh/render.py`: text to a multi-page Group 4 fax TIFF.
- `docs/design.md`: technical design (draft).

## Sandbox

Third-party packages are installed and run only inside a KVM guest, never on the host.

```sh
vm/create.sh /path/to/debian-13-genericcloud-amd64.qcow2   # once; verify the image's SHA512 first
vm/test.sh                                                 # sync the tree into the VM and run pytest
```

The VM sits on the libvirt `default` NAT network. Host ufw rules allow it DHCP, DNS and internet access, and deny it the LAN.
