# Simulation and packaging findings, 2026-11-09

Status: working notes, written by an AI agent, not human reviewed. Not yet in Substrata.

## Confirmed

1. Asterisk has no Debian 13 package. sources.debian.org lists it only in forky, sid, experimental, bullseye and older. Raspberry Pi OS is based on Debian 13, so the real gateway has the same gap.
2. `meshtasticd` (the firmware built for Linux) is packaged for Debian 13 in the `network:Meshtastic:beta` OBS repository. Source: `docs/meshtasticd/installation/debian.mdx` in `meshtastic/meshtastic`.
3. `meshtasticd` has a simulated radio, enabled with `Module: sim` in its config (`bin/config-dist.yaml` in `meshtastic/firmware`) or `--sim`. `src/platform/portduino/SimRadio.cpp` sends each outgoing radio packet to the connected API client as a `SIMULATOR_APP` packet, and accepts packets injected the same way.
4. `meshtasticd` serves one TCP API client at a time. A new connection force-closes the previous one (`src/mesh/api/ServerAPI.cpp`, "Force close previous TCP connection").
5. Meshtasticator's interactive simulator (`meshtastic/Meshtasticator`, `INTERACTIVE_SIM.md`) relays `SIMULATOR_APP` packets between `meshtasticd` instances over TCP. Because of finding 4, it cannot share a node with our daemon.

## Proposed simulation layout

Two gateway VMs, `gw-a` and `gw-b`, each standing in for a Pi:

- `meshtasticd --sim`
- A relay that is the node's only TCP client. It passes API frames through to the gateway daemon and carries `SIMULATOR_APP` packets to the other gateway's relay over the libvirt NAT network.
- Asterisk, the gateway daemon, and a simulated fax machine that sends over SIP in place of the ATA.

This tests the real firmware and the real Meshtastic Python library, with only the LoRa link simulated.

## Open before building

- A2. Review the full Scout report for `meshtastic/python` (9 high, 14 medium known-advisory findings in its locked versions, 1 medium workspace-settings finding): `python3 -I -S ~/Projects/Public/Luddite-Scout/bin/scout meshtastic/python`. Owner: TechLuddite.

## Prototype step 1, 2026-11-27

Status: written by an AI agent, not human reviewed.

1. D1 is decided: `setup/asterisk.sh` builds Asterisk 22 LTS from a pinned source release. The pin is 22.12.0, SHA256 `f8b2ba98aac6c4ff3376bc0a2868bea6ed577ca684efb7ec739ae6e8ce6e35e2`, as published in `asterisk-22.12.0.sha256` and `asterisk-22-current.sha256` on the Asterisk download site on 2026-11-27.
2. The release also has a detached GPG signature. The script does not check it. The signature names key fingerprint `F2FC93DB7587BD1FB49E045A5D984BE337191CE7`, and no second official source was found to confirm that this is the project's release key.
3. The Asterisk build bundles pjproject 2.17 and downloads it separately. The project publishes only an MD5 for it, inside the Asterisk tarball. The script pins a SHA256 computed from a download whose MD5 matched.
4. Debian 13 has no `libpjproject-dev` package, so the bundled pjproject is the only option without another source build. SpanDSP comes from Debian 13 as `libspandsp-dev` 0.0.6.
5. `res_pjsip` does not load unless `res_geolocation` and `res_statsd` are also built, so the module list includes them.
6. `vm/test-fax.sh` passes in the `fax-dev` VM. Asterisk calls its own ten-digit number over loopback SIP, sends a two-page TIFF from `faxmesh.render` with SendFAX as G.711 u-law audio, and ReceiveFAX writes a two-page Group 3 TIFF, 1728 pixels wide, with status `SUCCESS`. T.38 is not built.
7. SendFAX accepted Pillow's Group 4 output unchanged for that two-page file. This answers the open note at the top of `src/faxmesh/render.py` for one file. Sending to a real machine is still prototype step 2.
8. Not covered: a real fax machine, a real ATA, ATA registration or authentication, a system service for Asterisk, and the Raspberry Pi build. The setup script has only run on amd64.
9. A1 is done. Luddite Scout 0.4.0 in agent mode on `meshtastic/firmware` at commit `eb99f95814128956ec6e708ecde9bf564fd93efb` reports highest severity high: 2 high (`S2.hooks`, `S2.mcp-local-program`), 7 medium (5 in S2 agent instruction files, 1 `S3.hidden-in-file`, 1 `S6.direnv`) and 48 low. The high findings are in agent tooling files in the source tree. `meshtasticd` is not installed yet. The same scan on `asterisk/asterisk` at commit `cfb0aa2a84a2c78a64c8764b213bfd0623975596` reports highest severity medium: 1 medium (`S3.hidden-in-file`) and 7 low.
10. A3. Review the full Scout report for `meshtastic/firmware` before an agent opens a checkout of it: `python3 -I -S ~/Projects/Public/Luddite-Scout/bin/scout meshtastic/firmware`. Owner: TechLuddite.

## Prototype step 2, 2026-11-27

Status: written by an AI agent, not human reviewed. D2, D3 and D4 were decided by TechLuddite on 2026-11-27.

1. D2 is decided: the gateway starts a fax call by writing an Asterisk call file into the outgoing spool, which `pbx_spool` reads. AMI is not used. The repository installs no `manager.conf`, and the gateway log in the test reports that AMI found no configuration.
2. D3 is decided: the fax machine endpoint stays identified by source address. The repository holds no password or secret. Registration with a secret waits for a real ATA.
3. D4 is decided: this step installs neither `meshtasticd` nor the Meshtastic Python library, because A2 and A3 are still open. `faxmesh.print_fax.queue_fax()` takes a sender node number and message text. `queue_message()` takes a `Message` from `faxmesh.framing.Reassembler`. The mesh receive side attaches there later.
4. `setup/asterisk.sh` adds one module, `pbx_spool`. It now rebuilds when a module in its list is not installed. The rebuild in `fax-dev` used the two source tarballs cached by step 1, with unchanged SHA256 values, and downloaded no new source. `apt-get` refreshed its package indexes and installed no package.
5. `vm/test-fax.sh` passes both tests in the `fax-dev` VM. In the step 2 test, `python -m faxmesh.print_fax` renders a two-page message and renames a call file into the gateway's `outgoing` directory. The gateway calls `PJSIP/fax-machine` at the contact in `asterisk/pjsip.conf`, and the `[to-fax]` context sends the TIFF with SendFAX as G.711 u-law audio. A second Asterisk instance on `127.0.0.1:5061` answers and runs ReceiveFAX. Both sides report status `SUCCESS` with two pages, and the received file is a two-page Group 3 TIFF, 1728 by 2156 pixels.
6. The sending side reports `status=SUCCESS` together with `error=HANGUP`. The receiving side hangs up after the last page, and the page count and the received file match. This is recorded as an observation, and the cause of the `HANGUP` value was not traced in the SpanDSP or `res_fax` source.
7. The call file holds fixed keywords, integers and the TIFF path. Message text and the sender name go only into the TIFF image. A unit test checks that text containing call file keywords adds no line to the call file.
8. `pbx_spool` deletes the call file when the call is answered (`pbx/pbx_spool.c` in 22.12.0, "Call completed"). It retries only calls that are not answered. The call file asks for five retries, 120 seconds apart. A fax that fails after the answer is not retried.
9. `pbx_spool` rewrites the call file between retries and deletes it at the end. The Asterisk process therefore needs write access to the file and to the `outgoing` directory. In the test, one user runs both programs.
10. Not covered: a real fax machine, a real ATA and its contact address, a busy or unanswered machine, retry after a failed send, and the Raspberry Pi build.

Open items after step 2:

- O1. A systemd unit and a service user for Asterisk. The test did not need them, so none were added. The spool directories that `setup/asterisk.sh` creates are owned by root, and the user that runs the gateway daemon and the user that runs Asterisk must both be able to write there. Owner: TechLuddite, to decide the user layout.
- O2. Nothing deletes a TIFF from `fax-out` after it is sent. Design risk R4 asks for a purge schedule. Owner: the gateway daemon work in step 3.
- O3. Retrying a fax that fails after the machine answers. Owner: the gateway daemon work in step 3.
- O4. The `[fax-machine]` AOR contact and the identify address in `asterisk/pjsip.conf` are simulation values. Owner: first prototype build with an ATA.
- O5. The edits to `docs/design.md` on 2026-11-27 are not in the Substrata document it was copied from. Owner: TechLuddite.

## Prototype step 3, 2026-11-27

Status: written by an AI agent, not human reviewed. D5, D6, D7 and D8 were decided by TechLuddite on 2026-11-27.

1. D5 is decided: this step installs neither `meshtasticd` nor the Meshtastic Python library, because A2 and A3 are still open. The mesh send is behind the `PacketSender` interface in `faxmesh.outbound`: one method, `send(dest, payload)`, called once per packet. `OutboxSender` is the only implementation. It writes each packet to `<outbox>/<ten-digit destination>-<batch>-<sequence>.pkt` under a `.part` name, syncs it and renames it.
2. D6 is decided: Asterisk reports a finished fax by writing a marker file beside the TIFF with the dial plan function `FILE()` from `func_env`. `System()`, AGI and the manager interface are not used. `app_system` and `res_agi` are not built, and the step 3 test fails if either is loaded.
3. `FILE()` can create a new file from the dial plan. Source read in the guest: `funcs/func_env.c` in 22.12.0. `file_write()` opens the file with `fopen(filename, "w")` when no offset, length or append option is given, and the function is registered with `ast_custom_function_register_escalating(&file_function, AST_CFE_BOTH)`. Its documentation says that with `live_dangerously` set to `no` it runs only from the dial plan and not from external protocols. The step 3 test then confirmed it: the marker appeared with the expected line. The fallback to `app_system` was not needed.
4. The marker is one line: `FXM1 dial=<ten digits> status=<FAXOPT status> pages=<FAXOPT pages> tiff=<digits>-<channel unique ID>.tif end`. The digits come from an extension that matched `_XXXXXXXXXX`. The `h` extension writes the marker, because the caller hangs up after the last page and the priority after ReceiveFAX is not reached. No marker is written when the fax status is empty.
5. `FILE()` writes the line in place, not by rename. The line therefore ends with the word `end`, and `faxmesh.outbound.read_marker()` refuses a marker that does not match the whole pattern. It also requires the TIFF name to be the marker's own name with `.tif`, so a marker cannot name a file in another directory.
6. D7 is decided: OCR is Tesseract from the Debian 13 package, English only, with no Python OCR package. `setup/ocr.sh` pins `tesseract-ocr` and `libtesseract5` to 5.5.0-1+b1, and `tesseract-ocr-eng` and `tesseract-ocr-osd` to 1:4.1.0-2. Those are the versions Debian 13.7 on amd64 resolved in `fax-dev` on 2026-11-27. `tesseract-ocr-osd` is not used and is installed because `tesseract-ocr` depends on it. The `+b1` suffix marks a rebuild for one architecture, so Raspberry Pi OS on arm64 can need a different value. `FAXMESH_TESSERACT_VERSION` and `FAXMESH_TESSDATA_VERSION` override the pins.
7. `faxmesh.ocr` starts `tesseract stdin stdout -l eng --dpi 204` once per page with an argument list and no shell. The page goes in as a PNG on standard input, so no file name from the fax reaches the command. Limits: 10 pages, 20 million pixels per page, 60 seconds per page, 20,000 characters of output per page. `faxmesh.outbound` adds: a marker of at most 256 bytes, a TIFF of at most 20 MB that is a regular file, and text that fits 20 packets. A fax over any limit is refused whole.
8. A page in standard mode (204 by 98 dpi) has its rows repeated before OCR so that letters keep their shape. A unit test checks the resize. No standard mode fax has been through Tesseract.
9. D8 is decided: there is no gateway daemon yet. `process_fax()` and `python -m faxmesh.outbound <marker>` process one finished fax.
10. `setup/asterisk.sh` adds one module, `func_env`. The rebuild in `fax-dev` used the two cached source tarballs with unchanged SHA256 values and downloaded no new source. It also creates `<spool>/mesh-out`. Both setup scripts now pass `DPkg::Lock::Timeout=300` to `apt-get install`, because `unattended-upgrades` held the dpkg lock in the guest during one run and the script failed.
11. `vm/test-fax.sh` passes all three tests in the `fax-dev` VM. In the step 3 test a two-page fax of 441 typed characters is sent to the gateway over loopback SIP as G.711 u-law audio. ReceiveFAX reports `SUCCESS` with two pages, the marker holds the expected line, and `python -m faxmesh.outbound` writes three packet files, the largest 197 bytes. The packets reassemble with `faxmesh.framing.Reassembler` to text equal to the typed text after `faxmesh.text.clean` on both sides: similarity 1.0000, an exact match.
12. That accuracy is for pages drawn by the test in DejaVu Sans Mono at 32 pixels and faxed in fine mode with no line noise. It says nothing about a scanned page, another font, handwriting or standard mode.
13. Not covered: a real fax machine and ATA, a failed or abandoned fax call (the marker for those is covered only by unit tests of the reader), a Meshtastic node, and the Raspberry Pi build.

Open items after step 3:

- O1 is still open. A systemd unit and a service user for Asterisk. The gateway user must now also read `<spool>/fax` and write `<spool>/mesh-out`. Owner: TechLuddite, to decide the user layout.
- O2 is still open and wider. Nothing deletes a TIFF from `fax-out` after it is sent. Nothing deletes or marks a received TIFF, its marker or a packet file after processing, so running the command twice on one marker writes the packets twice under a new message ID. Owner: the gateway daemon work.
- O3 is still open and wider. Retrying a fax that fails after the machine answers. Retrying after a failed mesh send: an error from the send interface part way through a message leaves the earlier packets sent. Owner: the gateway daemon work.
- O4 and O5 are unchanged. O5 now also covers the step 3 edits to `docs/design.md`.
- O6. The sender of a refused fax (too many pages, too much text, no text, a digit string that is not a node) gets no notice. Owner: TechLuddite, to decide whether the gateway faxes an error page back.
- O7. A mesh sender that implements `PacketSender` with a Meshtastic node. Blocked on A2 and A3. Owner: TechLuddite.
- O8. The Tesseract package version on Raspberry Pi OS arm64. Owner: first prototype build.

## Host state left in place

- KVM guest `fax-dev` in pool `vms`, on the libvirt `default` NAT network.
- ufw rules on `virbr0`: DHCP (`67/udp` from `68/udp`), DNS to `192.168.122.1`, routed deny to `172.20.20.0/24`, routed allow to `br0`.
- `dnsmasq` 2.93-1 installed. The system `dnsmasq.service` is disabled; libvirt runs its own instance.
- SSH key `~/.ssh/fax-vm_ed25519` and known-hosts file `~/.ssh/known_hosts.fax-vm`, for the VM only.
