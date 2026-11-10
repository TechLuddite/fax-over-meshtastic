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

- D1. How the gateway gets Asterisk. Recommendation: build Asterisk 22 LTS from a pinned, checksum-verified source release in the setup script, so the same script works on the Pi. The alternative is the Debian sid package on Debian 13, which mixes releases. Owner: TechLuddite.
- A1. Run Luddite Scout on `meshtastic/firmware` before installing `meshtasticd`. Owner: the agent at the next session.
- A2. Review the full Scout report for `meshtastic/python` (9 high, 14 medium known-advisory findings in its locked versions, 1 medium workspace-settings finding): `python3 -I -S ~/Projects/Public/Luddite-Scout/bin/scout meshtastic/python`. Owner: TechLuddite.

## Host state left in place

- KVM guest `fax-dev` in pool `vms`, on the libvirt `default` NAT network.
- ufw rules on `virbr0`: DHCP (`67/udp` from `68/udp`), DNS to `192.168.122.1`, routed deny to `172.20.20.0/24`, routed allow to `br0`.
- `dnsmasq` 2.93-1 installed. The system `dnsmasq.service` is disabled; libvirt runs its own instance.
- SSH key `~/.ssh/fax-vm_ed25519` and known-hosts file `~/.ssh/known_hosts.fax-vm`, for the VM only.
