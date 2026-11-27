# fax-over-meshtastic

A fax gateway at each end of a Meshtastic LoRa mesh. Each gateway is a Raspberry Pi running Asterisk, an analogue telephone adapter (ATA) and a Meshtastic node. A sender dials the destination node number in decimal, padded to ten digits. The sending gateway receives the fax locally, runs OCR, and sends the text store-and-forward over the mesh. The receiving gateway renders the text to a TIFF and faxes it to its local machine. Plain Meshtastic direct messages to a gateway node also print as faxes.

No PSTN line is used. The only calls are between each fax machine and its own gateway.

Status: idea stage. The technical design is a draft and has not been reviewed.

Prototype order:

1. Asterisk receives a fax from the local machine into a TIFF. Passing in simulation since 2026-11-27 (see Development). Not yet tried with a real fax machine and ATA.
2. Inbound path: mesh text to printed fax. Passing in simulation since 2026-11-27 from message text to a fax received by a simulated machine (see Development). The mesh receive side is not attached, and no real fax machine or ATA has been tried.
3. OCR and the outbound path: fax to mesh text. Passing in simulation since 2026-11-27 from a received fax to packet files in an outbox folder (see Development). The mesh send side is not attached, and no real fax machine or ATA has been tried.
4. A second gateway at real distance.

## Development

Run the tests with `vm/test.sh` (see Sandbox). The OCR tests run only when `tesseract` is on `PATH`.

Run the prototype step 1 test with `vm/test-fax.sh`. It runs `setup/asterisk.sh` in the VM, then `tests/fax_receive/run.sh`. That test starts Asterisk with the config in `asterisk/`, sends it a two-page fax over loopback SIP as G.711 audio, and checks that a two-page Group 3 or Group 4 TIFF arrives in the spool directory. The first run builds Asterisk and takes several minutes.

`vm/test-fax.sh` then runs the prototype step 2 test, `tests/fax_print/run.sh`. That test starts a gateway Asterisk with the config in `asterisk/` and a second Asterisk on `127.0.0.1:5061` that stands in for the fax machine. It pipes a two-page message into `python -m faxmesh.print_fax`, which renders the TIFF and writes a call file into the gateway's spool. The test checks that the gateway reports a successful SendFAX, that the simulated machine holds a two-page TIFF, and that the call file is gone from the spool.

`vm/test-fax.sh` then runs the prototype step 3 test, `tests/fax_outbound/run.sh`, after installing Tesseract with `setup/ocr.sh`. That test sends the gateway a two-page fax of known text over loopback SIP. It checks that the dial plan writes a marker file beside the received TIFF, then runs `python -m faxmesh.outbound` on the marker. The test passes when the packet files in the outbox are addressed to the dialled node, hold at most 200 bytes each, and reassemble with `faxmesh.framing` to the typed text after `faxmesh.text.clean` on both sides.

GitHub CI runs none of the Asterisk tests. It runs the pytest suite, which covers `faxmesh.print_fax`, `faxmesh.ocr` and `faxmesh.outbound` without Asterisk. A stub program stands in for `tesseract` there.

## Dependencies

No third-party code lives in this repository. Python packages are declared in `pyproject.toml` and pinned with hashes in `uv.lock`. `setup/asterisk.sh` builds Asterisk 22.12.0 from the source release and checks the download against a pinned SHA256 first. It does the same for the pjproject 2.17 tarball that the Asterisk build bundles. SpanDSP and the other build dependencies are Debian 13 packages installed with apt. `setup/ocr.sh` installs Tesseract and its English data from Debian 13 with apt at pinned versions: `tesseract-ocr` and `libtesseract5` 5.5.0-1+b1, `tesseract-ocr-eng` and `tesseract-ocr-osd` 1:4.1.0-2. Those are the versions that Debian 13.7 on amd64 resolved on 2026-11-27. The version for Raspberry Pi OS on arm64 is not checked.

## Layout

- `src/faxmesh/addressing.py`: ten-digit dial string to and from a node number.
- `src/faxmesh/text.py`: ASCII normalisation before transmission.
- `src/faxmesh/framing.py`: split a message into mesh packets, reassemble with dedup and timeout.
- `src/faxmesh/render.py`: text to a multi-page Group 4 fax TIFF.
- `src/faxmesh/print_fax.py`: sender node number and message text to a TIFF in `<spool>/fax-out` and an Asterisk call file in `<spool>/outgoing`. `queue_message()` takes the output of the `framing` reassembly. It does not talk to a Meshtastic node.
- `src/faxmesh/ocr.py`: fax TIFF to one text string per page, by running the `tesseract` program once per page. It caps the page count, the page size, the time per page and the output size.
- `src/faxmesh/outbound.py`: marker file of one received fax to mesh packets. It reads the marker, takes the destination node from the dialled digits, runs the OCR, cleans and splits the text, and passes each packet to a send interface. `OutboxSender`, the only implementation, writes each packet to a file in `<spool>/mesh-out`. It does not talk to a Meshtastic node. `python -m faxmesh.outbound <marker>` processes one fax.
- `setup/asterisk.sh`: build and install Asterisk on Debian 13 or Raspberry Pi OS.
- `setup/ocr.sh`: install Tesseract at pinned Debian package versions.
- `asterisk/`: Asterisk config. A call to a ten-digit number is answered and received into `/var/spool/asterisk/fax/<digits>-<call ID>.tif`. When the call ends, the dial plan writes `<digits>-<call ID>.done` beside it with the dialled digits, the fax status, the page count and the TIFF name. A call file in `/var/spool/asterisk/outgoing` calls the fax machine endpoint and sends the TIFF it names with SendFAX.
- `tests/fax_receive/run.sh`: prototype step 1 test, run by `vm/test-fax.sh`.
- `tests/fax_print/run.sh`: prototype step 2 test, run by `vm/test-fax.sh`.
- `tests/fax_outbound/run.sh`: prototype step 3 test, run by `vm/test-fax.sh`.
- `docs/design.md`: technical design (draft).

## Sandbox

Third-party packages are installed and run only inside a KVM guest, never on the host.

```sh
vm/create.sh /path/to/debian-13-genericcloud-amd64.qcow2   # once; verify the image's SHA512 first
vm/test.sh                                                 # sync the tree into the VM and run pytest
vm/test-fax.sh                                             # install Asterisk and Tesseract in the VM and run the three fax tests
```

The VM sits on the libvirt `default` NAT network. Host ufw rules allow it DHCP, DNS and internet access, and deny it the LAN.
