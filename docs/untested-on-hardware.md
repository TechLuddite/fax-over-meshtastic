# What has not been tested on real hardware

Written by an AI agent on 2026-11-27, not human reviewed. Each entry was checked against the code, the tests and `docs/simulation-findings.md` in this repository on that date.

## What the tests ran on

Every test so far ran in simulation inside one virtual machine, a Debian 13 KVM guest on amd64.

- The Meshtastic nodes were two `meshtasticd` processes with simulated radios (`--sim`). A relay program, `tests/mesh_link/relay.py`, carried their radio packets from one to the other and dropped none.
- The fax machines were Asterisk instances that send and receive with SendFAX and ReceiveFAX over loopback SIP as G.711 audio.
- The pages were drawn by the test in DejaVu Sans Mono at 32 pixels and faxed in fine mode with no line noise.

Nothing has run on a real radio, a real analogue telephone adapter (ATA), a real fax machine or a Raspberry Pi.

The entries below say "unit tests only" where code was run against fakes with no node and no Asterisk, and "not tested" where nothing ran it.

## Radio and mesh

- U1. Range, link quality, airtime and duty-cycle limits. Not tested. The simulated radio link has no loss and no airtime.
- U2. A lost or repeated radio packet. Not tested. The relay drops none.
- U3. More than one hop. Not tested. The two nodes are neighbours.
- U4. The largest text payload of a public-key direct message (open item O11, design question Q2). Not measured. The simulated nodes sent the packets with a channel hash in their log, which is likely channel encryption.
- U5. A node connected by USB serial. Not tested. The code reaches a node only through the library's TCP interface.
- U6. Whether a real node hands over packets that arrived while no client was connected (open item O15). Not tested. The relay in the tests drops frames for a gateway that is not connected.
- U7. A node at another address than the gateway machine. Not tested. `faxmesh-gateway.service` allows connections to this machine only, and a node elsewhere needs its address added to `IPAddressAllow`.
- U8. The `meshtasticd` package for arm64 and armhf. Not tested. Only the amd64 package was installed.

## Gateway daemon

- U9. A send that fails, the retry delays, and the move to `failed` after 8 failures in a row. Unit tests only. No node, simulated or real, has refused or lost a packet of the daemon. The step 5 test covers the move to `failed` only for a fax whose status is `FAILED`.
- U10. A daemon killed with SIGKILL, and a power loss. Not tested. The step 5 test stops and restarts the daemons through systemd.
- U11. A receiving daemon that restarts while packets are on the air. Not tested. The step 5 test restarts gateway B's daemon only while gateway A's daemon is stopped.
- U12. A message that times out with parts missing. Unit tests only.
- U13. A plain direct message from a Meshtastic app. Unit tests only. No app has sent one.
- U14. The hourly cap on printed messages. Unit tests only. The count is held in memory and starts from zero after a restart.
- U15. Two faxes queued at once, and sending and receiving through one node at the same time. Unit tests only.
- U16. The units enabled at boot. Not tested. `setup/gateway.sh` installs them and does not enable them, and the tests start them by hand.

## Asterisk and the fax call

- U17. A real fax machine: training, line quality, page scanning, standard mode (204 by 98 dpi). Not tested. No standard mode fax has been through the OCR.
- U18. A real ATA: registration, authentication, its contact address, and whether it passes a ten-digit dial string through unchanged (design question Q4, open item O4). Not tested. The addresses in `asterisk/pjsip.conf` are simulation values.
- U19. A busy or unanswered machine and the retry of the call. Not tested, with or without `CAP_FOWNER`. `pbx_spool` rewrites the call file and sets its modification time for a retry. Without `CAP_FOWNER` Asterisk logged `Unable to set utime` for a call file owned by the daemon's user, and what `pbx_spool` then does with a retry is not known (open item O16).
- U20. A fax that fails after the machine answers. Not tested. Asterisk deletes the call file once the call is answered, so that fax is not sent again (open item O3).
- U21. T.38. Not built and not configured.
- U22. OCR of a scanned page, another font or handwriting. Not tested. The one measured result is for clean pages drawn by the test.

## Platform

- U23. Raspberry Pi OS on arm64. `setup/asterisk.sh` has only run on amd64. The pinned Tesseract package versions are the ones Debian 13.7 on amd64 resolved, and the arm64 versions are not checked (open item O8).

## Owner decisions that bear on this list

Decided by TechLuddite on 2026-11-27:

- `CAP_FOWNER` stays on `faxmesh-asterisk.service`. This closes the review in open item O16. The retry behaviour in U19 is still untested.
- The daemon keeps exiting with status 1 when the connection to the node ends, and systemd starts it again after 10 seconds (`Restart=always`, `RestartSec=10`). There is no reconnect inside the process.
