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

Built on 2026-11-27 in one VM instead of two, with one relay process for both nodes. See "Prototype step 4" below.

## Open before building

- A2. Review the full Scout report for `meshtastic/python` (9 high, 14 medium known-advisory findings in its locked versions, 1 medium workspace-settings finding): `python3 -I -S ~/Projects/Public/Luddite-Scout/bin/scout meshtastic/python`. Owner: TechLuddite. Done on 2026-11-27, see "Prototype step 4" item 1.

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

## Prototype step 4: mesh link in simulation, 2026-11-27

Status: written by an AI agent, not human reviewed. D9 to D14 were decided by TechLuddite on 2026-11-27.

Result: `vm/test-fax.sh` passes all four tests in the `fax-dev` VM. In the step 4 test a two-page fax of 441 typed characters goes into gateway A, crosses two simulated Meshtastic nodes as three acknowledged text packets, and comes out of gateway B as a one-page fax on which OCR finds all 12 typed lines and gateway A's reply number.

Decisions:

1. A2 and A3 are done. TechLuddite judged the Luddite Scout reports on 2026-11-27. For `meshtastic/python` the high findings are known advisories for `pyarrow` and `soupsieve` in its `poetry.lock`, with medium ones for `setuptools` and `werkzeug`. Those are development or optional dependencies. D9 is decided: install only the library and its required runtime dependencies, and check that none of those four packages comes with it. Checked: none of the four is in `uv.lock`, and none is installed in the VM's environment.
2. D10 is decided: for `meshtastic/firmware` the findings are agent tooling files in the source tree, so only the packaged `meshtasticd` binary is installed. The `meshtastic/firmware` and `meshtastic/python` source trees are not cloned, downloaded or opened, on the host or in the VM. The facts below come from this file, from the installed packages' own files and from `meshtasticd --help`.
3. D11 is decided: both simulated nodes run in the one existing VM `fax-dev`, on different TCP ports, with separate config and data directories. No VM was added.
4. D12 is decided: Python dependencies stay in `pyproject.toml` and `uv.lock`, and the Meshtastic library is in the dependency group `mesh`. A plain `uv sync --locked` leaves it out. The 156 unit tests pass in the VM with the library not installed.
5. D13 is decided: `meshtasticd` comes from the `network:Meshtastic:beta` repository for Debian 13 named in finding 2. `setup/meshtasticd.sh` adds that apt source in the VM only, pins the signing key by fingerprint and pins the package version.
6. D14 is decided: there is no gateway daemon and no service unit yet. The entry points are `python -m faxmesh.outbound --node HOST:PORT <marker>` and `python -m faxmesh.mesh --node HOST:PORT`.

Packages:

7. `uv lock` ran in the VM with uv 0.13.7 and added 27 entries to `uv.lock`. `uv sync --locked --group mesh` installs 13 of them on Linux: `meshtastic` 2.7.11, `bleak` 3.1.0, `dbus-fast` 5.2.0, `protobuf` 7.36.2, `pypubsub` 4.0.7, `pyserial` 3.5, `pyyaml` 6.0.4, `requests` 2.34.2, `certifi` 2026.11.20, `charset-normalizer` 3.5.3, `idna` 3.20, `urllib3` 2.8.0 and `tabulate` 0.9.0. The other 14 are `typing-extensions` and the macOS and Windows dependencies of `bleak` (`pyobjc` and `winrt` packages), which are locked and not installed on Linux.
8. The repository key has fingerprint `426AA6B0285C2096B70D9FC2528423A469A77D9A`. It is an RSA 4096 key with the user ID "network OBS Project", created on 2025-06-17, and its expiry date read 2027-08-26. It is the key of the whole OBS `network` project, not a key specific to Meshtastic. The fingerprint was read in the VM on 2026-11-27 with `gpg --show-keys` from `Release.key` in the repository on download.opensuse.org, and from the signing key download of the project `network:Meshtastic:beta` on build.opensuse.org. Both gave the same key. openSUSE runs both hosts, so this is a pin on first use, and no source outside openSUSE confirms it.
9. The script stops before it adds an apt source when the downloaded key does not hold exactly one primary key with that fingerprint. The apt source names the key file with `Signed-By`, so the key signs for no other source. An apt preference gives every package from that host priority -1 except `meshtasticd` at the pinned version. The repository also holds `platformio`, and `apt-cache policy platformio` shows no install candidate.
10. Installed in the VM: `meshtasticd` `2.7.26.61~obs54e0d8d~beta` for amd64, reported by `meshtasticd --version` as 2.7.26. The repository index lists its SHA256 as `e4638e200c7d9e8be042209c7002c5d732f9fbfb46b9b5b62ac52da53fb9ba3e`. apt installed 60 Debian 13 packages as its dependencies, among them `libsdl2-2.0-0`, `libinput10`, `libulfius2.7t64`, `liborcania2.3`, `libgpiod3`, `libi2c0`, `libusb-1.0-0` and `libyaml-cpp0.8`. The script also installs `gpg` from Debian, 2.4.7-21+deb13u1+b5 here, to read the fingerprint.
11. The package's install script creates a system user `meshtasticd` and the groups `spi` and `gpio`, and enables and starts `meshtasticd.service` with a default config that looks for radio hardware. `setup/meshtasticd.sh` forbids service starts during the install with a temporary `policy-rc.d`, then disables and masks the unit. Checked after the install: the unit is masked and inactive, and no `meshtasticd` process runs.
12. The repository keeps only its newest build. The version pin therefore fails once a newer build is published, and the script then installs nothing. `FAXMESH_MESHTASTICD_VERSION` overrides the pin.

What the installed software does:

13. `meshtasticd --sim --hwid <number> --port <port> --fsdir <dir> --config <file>` starts a node with a simulated radio. The node number equals the `--hwid` value, so `--hwid 2712847316` gives node `!a1b2c3d4`. The log line "Activate sim radio" confirms the mode.
14. `meshtasticd` listens for its TCP API on every address (`0.0.0.0`), and `--help` shows no option to bind one address. The test therefore runs everything in a new network namespace that holds only a loopback interface (`unshare --user --map-root-user --net`). The API port is not reachable from the VM's network, and the nodes have no route to any server. The relay listens on 127.0.0.1 only.
15. A new node has no LoRa region and no public key. Its MQTT module is off, and it holds the address and the default login of the project's public MQTT server. The firmware puts that address back when it is cleared. `tests/mesh_link/node_config.py` writes MQTT off, MQTT client proxy off, no mesh transport over the network, Bluetooth off and region US, and the test fails unless a second read shows all of them. Writing the settings restarts the node, which ends the process with status 1, and the test starts it again on the same data directory. With a region set the node holds a 32 byte public key.
16. Findings 3 and 4 hold for this version. A node hands each packet it would transmit to its TCP client as a `SIMULATOR_APP` packet and accepts one from the client as heard on the air. The library's own test harness, `meshtastic/tests/firmware_harness.py` in the installed package, bridges nodes that way inside one Python process. Two gateway programs are separate processes, so that harness does not fit, and `tests/mesh_link/relay.py` is the only TCP client of both nodes. It carries `SIMULATOR_APP` packets across and passes every other API frame between each node and its gateway. The relay asks each node for its configuration once at start, so that the node has a configured client before a gateway connects. Whether a node hands packets to a client that never asked was not tested.
17. The node refuses text packets from its client that follow each other too fast. A second text packet that started 1.9 seconds after the first was refused (node log: "Rate limit portnum 1"), and one that started 2.6 seconds after passed. The refusal did not reach the library as a reply to that packet, so the sender saw no reply at all. `MeshSender` starts sends at least 3 seconds apart.
18. Payload size, design question Q2: text payloads of 200 to 228 bytes sent as a direct message with want_ack were delivered unchanged and acknowledged. 233 bytes was refused by the sending node with `TOO_LARGE`, and the library refuses 234 bytes itself. 229 to 232 bytes were not tried. The sending node's log showed these packets with channel hash `0x8`, which is likely channel encryption and not public-key encryption, although node A held node B's public key. The limit for a public-key direct message is therefore still not measured.
19. For a direct message to a neighbouring node the acknowledgement came back within about one second as a routing reply whose `from` field is the destination node.

The code:

20. `faxmesh.mesh.MeshSender` implements `PacketSender`. It checks the destination with `faxmesh.addressing`, refuses its own node, refuses a payload that is not ASCII or not 1 to 200 bytes, sends with `sendData` on the text port with want_ack, and raises `MeshSendError` on a failure report or after 120 seconds without a reply.
21. `faxmesh.mesh.MeshReceiver` takes the packet dictionaries the library publishes on `meshtastic.receive.text`. The checks and caps are listed in `docs/design.md`, inbound path steps 1 and 2. A refused packet is counted by reason. An error in the handler is counted and logged and does not reach the library's thread.
22. `faxmesh.framing.Reassembler` gained the caps: parts per message, unfinished messages per sender and in total, and the size of its record of finished messages.
23. The sender's node name on the page comes from the node's database, which the sender controls. It is cut to one ASCII line of at most 40 characters and goes only into the TIFF image.
24. In the step 4 test node B acknowledged each of the three packets, 8 radio packets crossed the relay during the send in one run and 9 in another, and gateway B's page carried `REPLY 2712847315`.

25. Luddite Scout in the CI job read the new `uv.lock` on the pull request for this step: 1 lockfile, 34 unique package versions. The gate passed at fail-on medium with no accepted entries, and the repository has no `.scout-accepted.json`. The job log does not say which advisory data the dependency check read.

Not covered: a real radio and real distance, a public-key direct message, more than one hop, a lost or repeated radio packet (the relay drops none), a message that times out with parts missing on a live node, sending and receiving through one node at the same time, the arm64 and armhf builds of the `meshtasticd` package, airtime and duty-cycle limits, and a real fax machine and ATA.

Open items after step 4:

- O7 is closed. `MeshSender` is the mesh sender.
- O1, O2, O3, O4, O6 and O8 are unchanged. O5 now also covers the step 4 edits to `docs/design.md`.
- O9. A gateway daemon that holds the one TCP connection a node allows and uses it for both directions. `python -m faxmesh.outbound --node` and `python -m faxmesh.mesh` each open their own connection, so on one real node the second one to connect ends the first one's session (finding 4). Owner: TechLuddite, to schedule the daemon.
- O10. Confirm the repository key fingerprint from a source outside openSUSE, or accept the pin on first use. Owner: TechLuddite.
- O11. The largest text payload for a public-key direct message, on hardware (Q2). Owner: first prototype build.
- O12. A sender that starts within about 2 seconds of another process's send gets no reply and fails after 120 seconds (item 17). Owner: the gateway daemon work.
- O13. The `meshtasticd` version pin needs a new value each time the repository publishes a build (item 12). Owner: whoever next runs `setup/meshtasticd.sh` on a fresh machine.

## Prototype step 5: gateway daemon and services in simulation, 2026-11-27

Written by an AI agent, not human reviewed.

Result: `vm/test-fax.sh` passes all five tests in the `fax-dev` VM. In the step 5 test a two-page fax of 441 typed characters goes into gateway A, whose daemon is stopped after the first of three packets and started again. Gateway B's daemon is restarted while it holds one part. The fax comes out of gateway B once, as a one-page fax on which OCR finds all 12 typed lines and gateway A's reply number. Nothing new from a third party was installed for this step.

Decisions:

1. D15 is decided: `faxmesh.gateway` is one process with one connection to the node. It calls `faxmesh.outbound.process_fax` with a sender that collects the packets, sends them with `faxmesh.mesh.MeshSender`, receives through `faxmesh.mesh.MeshReceiver` and queues with `faxmesh.print_fax.queue_message`. Those modules are unchanged. `JournalReassembler` extends `faxmesh.framing.Reassembler` and writes each accepted part to disk.
2. D16 is decided: all state is files under `/var/lib/faxmesh`, each written under a `.part` name, synced and renamed. The README section Gateway daemon lists the folders and what a restart does with each.
3. D17 is decided: the daemon does not reconnect inside the process. It exits with status 1 when the library reports `meshtastic.connection.lost` or the connection cannot be opened, and the unit has `Restart=always` with `RestartSec=10`.
4. D18 is decided: the services run as the users `asterisk` and `faxmesh`, and the shared spool directories belong to `asterisk:faxspool` with mode 2770. No spool directory has a permission bit for other users.
5. D19 is decided: the Asterisk unit keeps `CAP_FOWNER` and no other capability. See item 9.
6. D20 is decided: `setup/gateway.sh` installs the units and does not enable them, because the node address in `/etc/faxmesh/gateway.env` has to be set first.

What the installed software does:

7. `asterisk -f -n` under systemd writes its console log channel to standard output, and the journal stores it. `setup/gateway.sh` writes `/etc/asterisk/logger.conf` with one console line. No log file is written.
8. Asterisk 22.12.0 started and handled fax calls as a non-root user under `ProtectSystem=strict`, `PrivateDevices`, `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK` and the other settings of the unit, with `RuntimeDirectory`, `StateDirectory` and `LogsDirectory` set to `asterisk`. It logs `Unable to open specified master config file '/etc/asterisk/asterisk.conf', using built-in defaults`, which is expected, because the built-in directories are the ones the unit provides.
9. With an empty capability set Asterisk logged `pbx_spool.c:353 safe_append: Unable to set utime on <call file>: Operation not permitted` when it started the call for a call file owned by the user `faxmesh`. The call was still placed and the fax was sent. With `CAP_FOWNER` the line did not appear, and the test fails if it does. What `pbx_spool` does with a retry when it cannot set the time was not tested.
10. The Meshtastic library 2.7.11 publishes `meshtastic.connection.lost` when the TCP connection closes. In the test the relay is ended, both daemons log "the connection to the node ended" and exit, and systemd starts them again.
11. `tests/mesh_link/relay.py` drops frames for a gateway that is not connected. The test therefore restarts gateway B's daemon only while gateway A's daemon is stopped. Whether a real node keeps received packets for a client that connects later was not tested.
12. A unit with `NetworkNamespacePath=/run/netns/faxmesh-test` joins a namespace made with `ip netns add`. That is how the four services, the nodes, the relay and the simulated machine share one namespace with only a loopback interface.

The code:

13. The daemon sends one packet per pass of its main loop and handles received messages between two packets. `MeshSender` blocks until the acknowledgement, so one process cannot start two sends within the 3 second interval. That closes O12.
14. Idempotent sending rests on three things. The job file holds the packets and the message ID before the first send. The count of acknowledged packets is written after each acknowledgement. The receiving daemon drops a repeated part, also after its own restart, because it reads `pending/`, `inbox/` and `done/` from disk.
15. The check for "already queued" after a restart compares the time recorded in the inbox entry with the modification times of the sender's TIFFs in `fax-out`, with one second of tolerance. A TIFF for another message from the same sender written within that second would also match.
16. `setup/asterisk.sh` now creates a spool directory only when it is missing. Before, a second run reset the modes that `setup/gateway.sh` had set.
17. The unit tests in `tests/test_gateway.py` are 30 tests on `unittest`. On the host, with Python 3.14 and no third-party package, 28 run and the 2 that need Pillow are skipped. In the VM and in CI pytest collects all 30.

Not covered: a failed send on a live node and the retry delays (unit tests only), a send that fails 8 times (unit tests only), a daemon killed with SIGKILL or a power loss, a restart of gateway B's daemon while packets are on the air, a message that times out with parts missing on a live node, a plain message from a Meshtastic app, the hourly cap, two faxes queued at once, a node at another address than this machine, enabling the units at boot, a real radio, and a real fax machine and ATA.

Open items after step 5:

- O9 and O12 are closed.
- O2 is unchanged and now matters more: the "already queued" check in item 15 reads `fax-out`, so a purge must keep TIFFs for at least as long as a daemon restart takes.
- O3 is unchanged. O5 now also covers the step 5 edits to `docs/design.md`.
- O14. A daemon killed between the two renames inside `faxmesh.print_fax` loses that message (README, Known limits). Closing it needs a call file name that the daemon can predict, which is a change to `faxmesh.print_fax`. Owner: TechLuddite, to decide. Closed on 2026-11-27, see "O14: the message loss window in print_fax" below.
- O15. Confirm on a real node that packets received while no client is connected are handed over when the daemon connects (item 11). Owner: first prototype build.
- O16. Review `CAP_FOWNER` on the Asterisk unit (item 9). The alternative is call files owned by the user `asterisk`, which needs a helper with more privilege than either service has now. Owner: TechLuddite. Decided by TechLuddite on 2026-11-27: `CAP_FOWNER` stays on the Asterisk unit. What `pbx_spool` does with a retry without the capability stays untested.
- O17. Nothing purges `fax/failed`, `unprinted/` or `fax-out`, and nothing tells the sender that a fax failed. Owner: TechLuddite, to schedule.
- O18. The sender's fax machine gets no report when the far gateway prints nothing. Design step 7, the delivery receipt, is still open. Owner: TechLuddite.

## O14: the message loss window in print_fax, 2026-11-27

Written by an AI agent, not human reviewed. TechLuddite approved the change on 2026-11-27.

1. O14 is closed for a daemon that is killed. The inbox entry holds a job name, `<sender>-<message ID>-<eight random hex digits>`, written when the message is stored. `faxmesh.print_fax.queue_fax` takes it as `job` and names its files after it.
2. The steps are: render to `<spool>/tmp/<job>.tif`, write `<spool>/tmp/<job>.call.part` and rename it to `<spool>/tmp/<job>.call`, rename the TIFF to `<spool>/fax-out/<job>.tif`, rename the call file to `<spool>/outgoing/<job>.call`. The daemon then creates the `done` record and deletes the inbox entry.
3. After a restart the daemon calls `queue_fax` again with the same job. No TIFF in `fax-out` means Asterisk has seen nothing, so the staged files are deleted and the fax is rendered again. A TIFF in `fax-out` with the call file in `tmp` means the last rename is missing, and it is done. A TIFF in `fax-out` without a call file in `tmp` means the call file went into `outgoing`, and nothing is queued. That last case holds whether Asterisk still has the call file or has deleted it after the call.
4. The time comparison of step 5 item 15 is removed, and with it the case where a TIFF for another message from the same sender matched. The random part of the job name keeps a new message apart from the TIFF of an older message with the same sender and message ID.
5. An inbox entry written before this change has no job name. It gets one before its first call to `print_fax`. An entry that the old code had already passed to `print_fax` when the old daemon was killed is queued again by the new code. No gateway runs the old code outside the test VM.
6. Tests: the class `PrintRecovery` in `tests/test_gateway.py`, standard library only, runs the daemon with the real `faxmesh.print_fax` and a stand-in for the renderer. It raises an exception that no code handles at six points: while the TIFF is written, before and after the call file is whole in `tmp`, after the TIFF is in `fax-out`, after the call file is in `outgoing`, and after the `done` record. Each point runs once with the call file left in `outgoing` and once with it taken away as Asterisk does after a call. After one restart and after a second, exactly one call file has entered `outgoing`, it names the one TIFF in `fax-out`, and `tmp` and `inbox/` are empty.
7. Not covered: a kill of the running service with SIGKILL, and a power loss. `print_fax` syncs the TIFF, the call file and the directories after each rename. A power loss after Asterisk has read the call file and before the rename into `outgoing` is on disk can queue the fax a second time.
8. O2 changes: the check reads `<job>.tif` in `fax-out`, so a purge must keep a TIFF for as long as its inbox entry exists.
9. In the `fax-dev` VM `vm/test.sh` reports 196 passed and 25 subtests passed, and `vm/test-fax.sh` passes all five tests with this change. In the step 5 test gateway B's Asterisk service took the call file `<job>.call` from `outgoing`, sent the fax once and deleted the call file. `apt-get` installed no package in that run.

## Host state left in place

- KVM guest `fax-dev` in pool `vms`, on the libvirt `default` NAT network.
- ufw rules on `virbr0`: DHCP (`67/udp` from `68/udp`), DNS to `192.168.122.1`, routed deny to `172.20.20.0/24`, routed allow to `br0`.
- `dnsmasq` 2.93-1 installed. The system `dnsmasq.service` is disabled; libvirt runs its own instance.
- SSH key `~/.ssh/fax-vm_ed25519` and known-hosts file `~/.ssh/known_hosts.fax-vm`, for the VM only.
- Prototype step 4 changed nothing on the host. The libvirt `default` network and the VM were started for the work and stopped after it.
- Prototype step 5 changed nothing on the host. The libvirt `default` network and the VM were started for the work and stopped after it.

## VM state left in place after step 4

- The apt source `/etc/apt/sources.list.d/meshtastic-obs.sources`, the key `/etc/apt/keyrings/meshtastic-obs.gpg` and the preference `/etc/apt/preferences.d/meshtastic-obs`.
- The packages `meshtasticd`, its 60 Debian dependencies, and `gpg` with its dependencies.
- The system user `meshtasticd`, the groups `spi` and `gpio`, and the masked unit `meshtasticd.service`.
- The Python packages of the `mesh` group in the project's `.venv` after a mesh test run. `vm/test.sh` removes them again.

## VM state left in place after step 5

- The system users `asterisk` and `faxmesh` and the group `faxspool`.
- `/var/spool/asterisk/{fax,fax/failed,fax-out,outgoing,tmp}` owned by `asterisk:faxspool` with mode 2770.
- `/var/lib/asterisk`, `/var/log/asterisk` and `/var/lib/faxmesh`, owned by the service users since the first start of the units.
- `/opt/faxmesh` with the code and a Python environment that holds the locked packages of the `mesh` group, `/etc/faxmesh/gateway.env` and `/etc/asterisk/logger.conf`.
- `faxmesh-asterisk.service` and `faxmesh-gateway.service` in `/etc/systemd/system`, stopped and not enabled.
- The test removes its own namespace, its copies of the units, and gateway B's directories.

## Owner decisions for a release without hardware testing, 2026-11-27

Written by an AI agent, not human reviewed.

1. `CAP_FOWNER` stays on `faxmesh-asterisk.service` (O16, and D19 in step 5).
2. The daemon keeps exiting when the connection to the node ends, and systemd starts it again after 10 seconds. There is no reconnect inside the process (D17 in step 5).
3. `docs/untested-on-hardware.md` lists what has not been tested on real hardware. O15 stays open.
