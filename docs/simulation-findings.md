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

## Host state left in place

- KVM guest `fax-dev` in pool `vms`, on the libvirt `default` NAT network.
- ufw rules on `virbr0`: DHCP (`67/udp` from `68/udp`), DNS to `192.168.122.1`, routed deny to `172.20.20.0/24`, routed allow to `br0`.
- `dnsmasq` 2.93-1 installed. The system `dnsmasq.service` is disabled; libvirt runs its own instance.
- SSH key `~/.ssh/fax-vm_ed25519` and known-hosts file `~/.ssh/known_hosts.fax-vm`, for the VM only.
