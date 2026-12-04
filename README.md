<h1 align="center">Fax over Meshtastic</h1>

<p align="center">
  A fax gateway at each end of a Meshtastic LoRa mesh. A page goes in at one
  fax machine, crosses the mesh as text, and prints at another.
</p>

<p align="center">
  <img alt="Status: prototype" src="https://img.shields.io/badge/status-prototype-orange">
  <img alt="Tested in simulation only" src="https://img.shields.io/badge/tested-simulation%20only-red">
  <img alt="Meshtastic: meshtasticd 2.7.26" src="https://img.shields.io/badge/Meshtastic-meshtasticd%202.7.26-67ea94?logo=meshtastic&logoColor=white">
  <img alt="Asterisk 22.12.0" src="https://img.shields.io/badge/Asterisk-22.12.0-f68f1e?logo=asterisk&logoColor=white">
  <img alt="Tesseract 5.5.0" src="https://img.shields.io/badge/Tesseract-5.5.0-5a5a5a">
  <img alt="Debian 13" src="https://img.shields.io/badge/Debian-13-a81d33?logo=debian&logoColor=white">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green">
</p>

<p align="center">
  <img alt="Python 3.11 or later" src="https://img.shields.io/badge/Python-3.11%2B-3776ab?logo=python&logoColor=white">
  <img alt="Shell" src="https://img.shields.io/badge/Shell-4eaa25?logo=gnubash&logoColor=white">
  <img alt="systemd units" src="https://img.shields.io/badge/systemd-units-30d475?logo=systemd&logoColor=white">
</p>

<p align="center">
  <a href="#how-it-works">How it works</a> ·
  <a href="#prototype-order">Status</a> ·
  <a href="#built-on">Built on</a> ·
  <a href="#development">Development</a> ·
  <a href="#gateway-daemon">Gateway daemon</a> ·
  <a href="#sandbox">Sandbox</a> ·
  <a href="docs/design.md">Design</a> ·
  <a href="CREDITS.md">Credits</a>
</p>

![The top of a fax page rendered by the receiving gateway: a header with the sender's node name, node ID, ten-digit reply number, time, message ID and page number, then the message text in a monospaced font](docs/media/rendered-fax.webp)

The image is the top of a page drawn by `faxmesh.render` from a demonstration
message on 2026-12-03, as the receiving gateway would send it to its fax
machine. It is the renderer's output file, not a scan of paper from a real
machine.

**Status: prototype, tested in simulation only.** Nothing has run on a real
radio, a real analogue telephone adapter or a real fax machine. Every test so
far ran inside a virtual machine: simulated `meshtasticd` nodes with simulated
radios, and Asterisk instances that stand in for the fax machines.
[docs/untested-on-hardware.md](docs/untested-on-hardware.md) lists what is
untested. The [technical design](docs/design.md) is a draft and has not been
reviewed.

## How it works

Each gateway is a Raspberry Pi running Asterisk, an analogue telephone adapter
(ATA) and a Meshtastic node. A sender dials the destination node number in
decimal, padded to ten digits. The sending gateway receives the fax locally,
runs OCR, and sends the text store-and-forward over the mesh. The receiving
gateway renders the text to a TIFF and faxes it to its local machine. Plain
Meshtastic direct messages to a gateway node also print as faxes.

No PSTN line is used. The only calls are between each fax machine and its own
gateway.

```mermaid
flowchart LR
    FA[Fax machine A] -- "local call through the ATA" --> GA
    subgraph GA [Gateway A]
        direction TB
        A1[Asterisk ReceiveFAX] --> A2[Tesseract OCR] --> A3[FX1 parts of at most 200 bytes]
    end
    GA -- "acknowledged direct messages over LoRa" --> GB
    subgraph GB [Gateway B]
        direction TB
        B1[Reassemble by sender and message ID] --> B2[Render Group 4 TIFF] --> B3[Asterisk SendFAX]
    end
    GB -- "local call through the ATA" --> FB[Fax machine B]
    APP[Meshtastic app] -. "plain direct message" .-> GB
```

A fax image is not sent across the mesh. A compressed page is tens of
kilobytes, which is hundreds of LoRa packets, and a live fax session needs a
steady low-latency link. Text is about 2 KB for a full page.
[docs/design.md](docs/design.md) gives the reasoning, the addressing, both
paths and the risks.

## Prototype order

All dates are simulation results. No step has been tried with a real fax
machine, ATA or radio.

| Step | What it covers | State |
| --- | --- | --- |
| 1 | Asterisk receives a fax from the local machine into a TIFF | Passing in simulation since 2026-11-27 |
| 2 | Inbound path: mesh text to printed fax | Passing in simulation since 2026-11-27, from message text to a fax received by a simulated machine |
| 3 | OCR and the outbound path: fax to mesh text | Passing in simulation since 2026-11-27, from a received fax to packet files in an outbox folder |
| 4 | The mesh link: both paths joined through Meshtastic nodes | Passing in simulation since 2026-11-27. A fax into gateway A comes out as a fax at gateway B, across two `meshtasticd` nodes with simulated radios in one VM. The two directions ran as separate programs |
| 5 | The gateway daemon: one service that holds the node's connection for both directions | Passing in simulation since 2026-11-27. The step 4 path with `faxmesh.gateway` and Asterisk running as systemd services under their own users at both gateways, including a restart of each daemon in the middle of a fax |
| 6 | A second gateway at real distance | Not started |

Each step's test is described under [Development](#development), and
[docs/simulation-findings.md](docs/simulation-findings.md) records what each
step found.

## Built on

The gateway is a small amount of Python between other people's work:

- **Meshtastic contributors**: the mesh itself. The tests run the packaged
  `meshtasticd` firmware with its simulated radio, and the gateway reaches a
  node through the [Meshtastic Python library](https://github.com/meshtastic/python).
- **Mark Spencer, Sangoma and the Asterisk developer community**:
  [Asterisk](https://github.com/asterisk/asterisk), which answers the local
  call and runs ReceiveFAX and SendFAX.
- **Steve Underwood**: [SpanDSP](https://github.com/freeswitch/spandsp), the
  software fax machine behind those two Asterisk functions.
- **Tesseract contributors**: [Tesseract](https://github.com/tesseract-ocr/tesseract),
  the OCR engine that turns a received page into text. It was developed at
  Hewlett-Packard and then at Google, with Ray Smith as lead developer until
  2017 and Stefan Weil since.
- **Jeffrey 'Alex' Clark and Pillow contributors, after Fredrik Lundh's PIL**:
  [Pillow](https://github.com/python-pillow/Pillow), which draws each page and
  writes the Group 4 TIFF.
- **PJSIP, Debian, DejaVu Fonts, uv, pytest, QEMU/KVM and libvirt
  contributors**: the SIP stack inside Asterisk, the operating system and its
  packages, the typeface on every page, the locked Python environment, the
  test runner and the sandbox the tests run in.

[CREDITS.md](CREDITS.md) is the full ledger with versions and licenses. No
third-party code is copied into this repository.

Meshtastic is a registered trademark of Meshtastic LLC. This project is not
affiliated with or endorsed by the Meshtastic project.

## Development

Run the tests with `vm/test.sh` (see Sandbox). The OCR tests run only when `tesseract` is on `PATH`.

Run the prototype step 1 test with `vm/test-fax.sh`. It runs `setup/asterisk.sh` in the VM, then `tests/fax_receive/run.sh`. That test starts Asterisk with the config in `asterisk/`, sends it a two-page fax over loopback SIP as G.711 audio, and checks that a two-page Group 3 or Group 4 TIFF arrives in the spool directory. The first run builds Asterisk and takes several minutes.

`vm/test-fax.sh` then runs the prototype step 2 test, `tests/fax_print/run.sh`. That test starts a gateway Asterisk with the config in `asterisk/` and a second Asterisk on `127.0.0.1:5061` that stands in for the fax machine. It pipes a two-page message into `python -m faxmesh.print_fax`, which renders the TIFF and writes a call file into the gateway's spool. The test checks that the gateway reports a successful SendFAX, that the simulated machine holds a two-page TIFF, and that the call file is gone from the spool.

`vm/test-fax.sh` then runs the prototype step 3 test, `tests/fax_outbound/run.sh`, after installing Tesseract with `setup/ocr.sh`. That test sends the gateway a two-page fax of known text over loopback SIP. It checks that the dial plan writes a marker file beside the received TIFF, then runs `python -m faxmesh.outbound` on the marker. The test passes when the packet files in the outbox are addressed to the dialled node, hold at most 200 bytes each, and reassemble with `faxmesh.framing` to the typed text after `faxmesh.text.clean` on both sides.

`vm/test-fax.sh` then runs the prototype step 4 test, `tests/mesh_link/run.sh`, after installing the packaged `meshtasticd` with `setup/meshtasticd.sh`. That test starts two `meshtasticd` nodes with simulated radios, a relay that carries their radio packets across, two gateway Asterisk instances and a simulated fax machine. Fax machine A faxes two typed pages to gateway A and dials node B. `python -m faxmesh.outbound --node` sends the OCR text through node A, `python -m faxmesh.mesh` on node B reassembles it and queues it with `faxmesh.print_fax`, and gateway B faxes it to machine B. The test passes when node B acknowledged every packet and OCR of the fax at machine B holds every typed line and gateway A's reply number. The whole test runs in a network namespace that holds only a loopback interface, so the nodes can reach neither the VM's network nor any MQTT server.

`vm/test-fax.sh` then runs the prototype step 5 test, `tests/gateway_daemon/run.sh`, after `setup/gateway.sh` has installed the daemon and the two service units. Gateway A is `faxmesh-asterisk.service` and `faxmesh-gateway.service` as installed. Gateway B is a copy of both units with drop-ins that change only paths and ports. The two nodes, the relay and one simulated fax machine are started by the test user. All of it runs in a network namespace that holds only a loopback interface. Fax machine A faxes two typed pages to gateway A and dials node B. The test stops gateway A's daemon after its first acknowledged packet and checks that the fax and its job file are still on disk. It restarts gateway B's daemon, which restores the part it had received. It starts gateway A's daemon again, which sends the remaining packets with the same message ID and then deletes the fax. The test passes when OCR of the fax at machine B holds every typed line and gateway A's reply number, exactly one fax arrived, a fax with status `FAILED` was moved to the `failed` folder with nothing sent, and both daemons exited and were started again by systemd after the relay closed their connections. The test needs sudo in the VM. It clears gateway A's spool and state directory before and after the run.

GitHub CI runs none of the Asterisk or mesh tests. It runs the pytest suite, which covers `faxmesh.print_fax`, `faxmesh.ocr`, `faxmesh.outbound`, `faxmesh.mesh` and `faxmesh.gateway` without Asterisk, without the Meshtastic library and without a node. A stub program stands in for `tesseract` there, and a fake interface stands in for the node.

`tests/test_gateway.py` uses the Python standard library only. It also runs on the host without pytest and without Pillow: `PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_gateway.py'`. Two of its tests run the real `faxmesh.outbound` and `faxmesh.print_fax` with the real renderer and are skipped when Pillow is not installed. Its class `PrintRecovery` runs the real `faxmesh.print_fax` with a stand-in for the renderer. It ends the process, by raising an exception that no code handles, at each step between a whole message in `inbox/` and its `done` record, restarts the daemon twice, and checks that exactly one call file entered `outgoing`.

## Gateway daemon

`python -m faxmesh.gateway --node HOST:PORT` is the one process that talks to the Meshtastic node. It replaces `python -m faxmesh.outbound --node` and `python -m faxmesh.mesh` on a gateway. Every step is recorded in a file under the state directory, `/var/lib/faxmesh`, before it starts.

Fax to mesh:

1. The daemon lists `<spool>/fax` once a second. A marker that is at least 2 seconds old is passed to `faxmesh.outbound.process_fax`, which runs the OCR and splits the text. The packets, the message ID and the destination go into `outbound/<marker name>.json`. Nothing is sent before that file is on disk.
2. One packet is sent at a time with `faxmesh.mesh.MeshSender`. After each acknowledgement the count of sent packets is written to the job file.
3. A send that fails is tried again after 30 seconds, and the delay doubles after each further failure up to 900 seconds. After 8 failures in a row the fax is failed. `--retry-base`, `--retry-cap` and `--max-attempts` change those values.
4. After the last acknowledgement the daemon deletes the TIFF, the marker and the job file, in that order.
5. A fax that cannot be sent is moved with its marker to `<spool>/fax/failed`, beside a `.reason` file with the cause. That covers a fax status other than `SUCCESS`, an OCR error, text that needs more than 20 packets, the gateway's own number as the destination, and a send that failed 8 times in a row. Nothing deletes files from `failed`.
6. Faxes to one destination go out in the order of their markers. A fax that waits for a retry holds back later faxes to the same destination and not those to other destinations.

Mesh to fax:

1. Each accepted `FX1` part is written to `pending/<sender>-<message ID>.json` as it arrives.
2. A whole message is written to `inbox/`. A message whose sender and message ID are already in `inbox/` or `done/` is dropped.
3. The main loop passes each inbox entry to `faxmesh.print_fax.queue_message`, creates `done/<sender>-<message ID>` and deletes the entry. A `done` record is kept for 24 hours. The inbox entry holds a job name: the entry's name, a hyphen and eight random hex digits. `print_fax` names its files after the job. It renders the TIFF to `<spool>/tmp/<job>.tif`, writes the call file to `<spool>/tmp/<job>.call.part` and renames it to `<spool>/tmp/<job>.call`, renames the TIFF to `<spool>/fax-out/<job>.tif`, and renames the call file to `<spool>/outgoing/<job>.call`.
4. An entry that `print_fax` refuses 5 times is moved to `unprinted/`.

After a restart:

- A fax whose job file exists continues at the first packet without a recorded acknowledgement, with the same message ID. The OCR does not run again.
- A packet that was sent but whose acknowledgement was not yet recorded is sent a second time. The receiving daemon drops it, because it is a part it already holds or a part of a message in its `inbox/` or `done/`.
- The parts in `pending/` are fed back into the reassembly, so a message that was half received completes when the remaining parts arrive.
- An inbox entry is passed to `print_fax` again with the job name it holds. `print_fax` reads from the files which step was reached. With no `<job>.tif` in `fax-out`, Asterisk has seen nothing: the staged files in `tmp` are deleted and the fax is rendered again. With `<job>.tif` in `fax-out` and `<job>.call` in `tmp`, the call file is renamed into `outgoing`. With `<job>.tif` in `fax-out` and no `<job>.call` in `tmp`, the call file went into `outgoing` before the restart, and nothing is queued. A daemon that is killed at any of these steps therefore queues the fax once after the restart. This is covered by unit tests that end the process at each step, not by a kill of the running service.
- A job file that cannot be read fails the fax. It is moved to `failed` and is not sent again.

The daemon exits with status 1 when the connection to the node ends or cannot be opened, and systemd starts it again after 10 seconds. Decided by TechLuddite on 2026-11-27: this stays, and the daemon does not reconnect inside the process.

Known limits:

- The check after a restart reads `<job>.tif` in `fax-out`. Deleting that TIFF while its inbox entry still exists makes the daemon queue the message a second time.
- `print_fax` syncs each file and directory after each rename. Whether the order of the renames survives a power loss was not tested. A power loss after Asterisk has read the call file and before the rename into `outgoing` is on disk can queue the fax a second time.
- A plain direct message from a Meshtastic app has no message ID, so a repeat of it cannot be told from a new message.
- The hourly cap on printed messages is counted in memory and starts again from zero after a restart.
- While one packet waits for its acknowledgement, up to 120 seconds, the main loop queues no received message as a fax. Received parts are still stored during that time.
- Nothing deletes TIFFs from `fax-out`, files from `failed` or entries from `unprinted`.

## Services

`setup/gateway.sh` installs two units and does not enable them:

- `faxmesh-asterisk.service` runs `/usr/sbin/asterisk -f -n` as the user `asterisk`.
- `faxmesh-gateway.service` runs `python -m faxmesh.gateway` as the user `faxmesh`, from `/opt/faxmesh`, which belongs to root. Its options come from `FAXMESH_GATEWAY_ARGS` in `/etc/faxmesh/gateway.env`.

Both users are members of the group `faxspool`. The spool directories `fax`, `fax/failed`, `fax-out`, `outgoing` and `tmp` belong to `asterisk:faxspool` with mode 2770, so both services can use them and no other user can. The setgid bit gives each new file the group `faxspool`. Asterisk runs with umask 0027 and the daemon with umask 0007, because Asterisk rewrites a call file when it retries a call.

Both units set `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, the kernel and control group protections, `RestrictAddressFamilies`, `RestrictNamespaces`, `RestrictSUIDSGID`, `RestrictRealtime`, `LockPersonality` and `SystemCallArchitectures=native`. Asterisk may write `/run/asterisk`, `/var/lib/asterisk`, `/var/log/asterisk` and `/var/spool/asterisk`. The daemon may write `/var/lib/faxmesh` and `/var/spool/asterisk`. The daemon has an empty capability set and may open network connections only to this machine (`IPAddressAllow=localhost`). A node at another address needs that address added to the unit.

Asterisk keeps one capability, `CAP_FOWNER`. `pbx_spool` sets the modification time of a call file to the time of the next attempt, and the kernel allows that only to the file's owner or to a process with `CAP_FOWNER`. The daemon owns the call files. Without the capability Asterisk logged `Unable to set utime` for the call file in the step 5 test. Decided by TechLuddite on 2026-11-27: `CAP_FOWNER` stays on the Asterisk unit. A retry of a call has not been tested, with or without the capability.

## Dependencies

No third-party code lives in this repository. Python packages are declared in `pyproject.toml` and pinned with hashes in `uv.lock`. `setup/asterisk.sh` builds Asterisk 22.12.0 from the source release and checks the download against a pinned SHA256 first. It does the same for the pjproject 2.17 tarball that the Asterisk build bundles. SpanDSP and the other build dependencies are Debian 13 packages installed with apt. `setup/ocr.sh` installs Tesseract and its English data from Debian 13 with apt at pinned versions: `tesseract-ocr` and `libtesseract5` 5.5.0-1+b1, `tesseract-ocr-eng` and `tesseract-ocr-osd` 1:4.1.0-2. Those are the versions that Debian 13.7 on amd64 resolved on 2026-11-27. The version for Raspberry Pi OS on arm64 is not checked.

The Meshtastic Python library is in the dependency group `mesh` in `pyproject.toml` and is pinned in `uv.lock` at 2.7.11 with its runtime dependencies. A plain `uv sync --locked` does not install it, so the unit tests and CI run without it. `uv sync --locked --group mesh` installs it. `faxmesh.mesh` imports it only when it connects to a node.

`setup/meshtasticd.sh` installs the packaged `meshtasticd` binary, version `2.7.26.61~obs54e0d8d~beta`, from the `network:Meshtastic:beta` repository for Debian 13 on download.opensuse.org. It is for the VM. The script downloads the repository key and stops unless its fingerprint is `426AA6B0285C2096B70D9FC2528423A469A77D9A`. The apt source accepts only that key, and an apt preference refuses every other package from that host. The script then stops, disables and masks the `meshtasticd` system service, because the tests start their own nodes. No Meshtastic source tree is downloaded or built.

## Layout

| Path | Contents |
| --- | --- |
| `src/faxmesh/addressing.py` | Ten-digit dial string to and from a node number |
| `src/faxmesh/text.py` | ASCII normalisation before transmission |
| `src/faxmesh/framing.py` | Split a message into mesh packets, reassemble with dedup, timeout and caps on stored parts |
| `src/faxmesh/render.py` | Text to a multi-page Group 4 fax TIFF |
| `src/faxmesh/print_fax.py` | Sender node number and message text to a TIFF in `<spool>/fax-out` and an Asterisk call file in `<spool>/outgoing`. `queue_message()` takes the output of the `framing` reassembly. It does not talk to a Meshtastic node. `faxmesh.mesh` and `faxmesh.gateway` call it. With a job name from the caller, a second call for the same job continues from the files of the first and never queues a second call file |
| `src/faxmesh/ocr.py` | Fax TIFF to one text string per page, by running the `tesseract` program once per page. It caps the page count, the page size, the time per page and the output size |
| `src/faxmesh/outbound.py` | Marker file of one received fax to mesh packets. It reads the marker, takes the destination node from the dialled digits, runs the OCR, cleans and splits the text, and passes each packet to a send interface. `OutboxSender` writes each packet to a file in `<spool>/mesh-out`. `python -m faxmesh.outbound <marker>` processes one fax into the outbox. With `--node HOST:PORT` it sends the packets through a Meshtastic node instead |
| `src/faxmesh/gateway.py` | The gateway daemon. See [Gateway daemon](#gateway-daemon) |
| `src/faxmesh/mesh.py` | The link to a Meshtastic node through the Meshtastic Python library's TCP interface. `MeshSender` is the send interface over a node: one acknowledged text direct message per packet. `MeshReceiver` checks each received text packet, reassembles with `framing` and passes whole messages on. `python -m faxmesh.mesh --node HOST:PORT` queues each received message as a fax with `print_fax.queue_message()`. It refuses packets not addressed to its node, and caps payload size, parts per message, unfinished messages and messages per hour |
| `setup/asterisk.sh` | Build and install Asterisk on Debian 13 or Raspberry Pi OS |
| `setup/ocr.sh` | Install Tesseract at pinned Debian package versions |
| `setup/meshtasticd.sh` | Install the packaged `meshtasticd` in the VM from a repository pinned by key fingerprint |
| `setup/gateway.sh` | Create the service users and the group, set the spool permissions, install the daemon into `/opt/faxmesh` and install the two units from `systemd/` |
| `systemd/` | `faxmesh-asterisk.service` and `faxmesh-gateway.service`. See [Services](#services) |
| `asterisk/` | Asterisk config. A call to a ten-digit number is answered and received into `/var/spool/asterisk/fax/<digits>-<call ID>.tif`. When the call ends, the dial plan writes `<digits>-<call ID>.done` beside it with the dialled digits, the fax status, the page count and the TIFF name. A call file in `/var/spool/asterisk/outgoing` calls the fax machine endpoint and sends the TIFF it names with SendFAX |
| `tests/test_*.py` | The pytest suite, run by `vm/test.sh` and by GitHub CI |
| `tests/fax_receive/run.sh` | Prototype step 1 test, run by `vm/test-fax.sh` |
| `tests/fax_print/run.sh` | Prototype step 2 test, run by `vm/test-fax.sh` |
| `tests/fax_outbound/run.sh` | Prototype step 3 test, run by `vm/test-fax.sh` |
| `tests/mesh_link/run.sh` | Prototype step 4 test, run by `vm/test-fax.sh`. `relay.py`, `node_config.py` and `size_probe.py` beside it are simulation aids and are not part of the gateway |
| `tests/gateway_daemon/run.sh` | Prototype step 5 test, run by `vm/test-fax.sh`. It uses the simulation aids in `tests/mesh_link/` |
| `vm/` | Create the KVM guest and run the tests in it. See [Sandbox](#sandbox) |
| `docs/design.md` | Technical design (draft) |
| `docs/simulation-findings.md` | What each prototype step found in simulation, with the open items |
| `docs/untested-on-hardware.md` | What has not been tested on real hardware |
| `docs/media/` | The README image |

## Sandbox

Third-party packages are installed and run only inside a KVM guest, never on the host.

```sh
vm/create.sh /path/to/debian-13-genericcloud-amd64.qcow2   # once; verify the image's SHA512 first
vm/test.sh                                                 # sync the tree into the VM and run pytest
vm/test-fax.sh                                             # install Asterisk, Tesseract, meshtasticd and the gateway services in the VM, run the three fax tests, the mesh link test and the gateway daemon test
```

The VM sits on the libvirt `default` NAT network. Host ufw rules allow it DHCP, DNS and internet access, and deny it the LAN.

## License

MIT, see [LICENSE](LICENSE). The projects this one depends on keep their own
licenses, which [CREDITS.md](CREDITS.md) records. The Meshtastic Python library
that `faxmesh.mesh` imports is GPL-3.0.
