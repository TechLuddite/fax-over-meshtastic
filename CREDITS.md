# Credits and source notices

Fax over Meshtastic was started by TechLuddite on 2026-11-08. The code in
`src/`, `setup/`, `systemd/`, `asterisk/`, `tests/` and `vm/` was written for
this project. No third-party code or artwork is copied into this repository.
Everything below is installed at set-up time from its own source and keeps its
own license.

## What the gateway runs on

| Project | Credit | Role here | Version used | License |
| --- | --- | --- | --- | --- |
| [Meshtastic firmware](https://github.com/meshtastic/firmware) (`meshtasticd`) | Meshtastic contributors | The mesh node. The tests run the packaged Linux build with its simulated radio | 2.7.26 beta package for Debian 13 | GPL-3.0 |
| [Meshtastic Python library](https://github.com/meshtastic/python) | Meshtastic contributors | The TCP link from `faxmesh.mesh` to a node. Imported only when the gateway connects | 2.7.11 | GPL-3.0 |
| [Asterisk](https://github.com/asterisk/asterisk) | Mark Spencer, Sangoma Technologies and the Asterisk developer community | The SIP endpoint, the dial plan, the call-file spool, ReceiveFAX and SendFAX | 22.12.0, built from the source release | GPL-2.0 |
| [SpanDSP](https://github.com/freeswitch/spandsp) | Steve Underwood | The software fax machine that Asterisk's fax functions use | 0.0.6, Debian 13 package | LGPL-2.1 |
| [PJSIP (pjproject)](https://github.com/pjsip/pjproject) | PJSIP contributors | The SIP stack bundled into the Asterisk build | 2.17 | GPL-2.0 |
| [Tesseract](https://github.com/tesseract-ocr/tesseract) | Developed at Hewlett-Packard, then at Google. Ray Smith was lead developer until 2017, Stefan Weil since. Maintainer Zdenko Podobny | OCR of each received page | 5.5.0 with English data 4.1.0, Debian 13 packages | Apache-2.0 |
| [Pillow](https://github.com/python-pillow/Pillow) | Jeffrey 'Alex' Clark and contributors. PIL by Fredrik Lundh, Secret Labs AB and contributors | Draws each page and writes the Group 4 TIFF | 13.0.0 | MIT-CMU |
| [DejaVu Fonts](https://github.com/dejavu-fonts/dejavu-fonts) | DejaVu Fonts contributors | DejaVu Sans Mono, the typeface of every rendered page | Debian 13 package `fonts-dejavu-core` | DejaVu Fonts license |
| Debian | Debian contributors | The operating system of the test VM, and the base of Raspberry Pi OS on the planned gateway | 13 | Various |

## What the development set-up runs on

- [uv](https://github.com/astral-sh/uv) by Astral and contributors installs the
  Python packages from `uv.lock` (Apache-2.0 or MIT).
- [pytest](https://github.com/pytest-dev/pytest) 9.2.0 by the pytest-dev
  contributors runs the unit tests (MIT).
- QEMU, KVM and libvirt contributors provide the guest that all third-party
  code runs in.
- [Luddite Scout](https://github.com/TechLuddite/Luddite-Scout) checks each
  pull request in CI.

## Sources consulted

`docs/simulation-findings.md` and `docs/design.md` name the Meshtastic firmware,
protobuf and documentation files, and the Meshtasticator simulator notes, that
the simulation layout and the 200 byte part size were derived from. No code was
copied from them.

## Trademarks

Meshtastic is a registered trademark of Meshtastic LLC. Asterisk is a trademark
of Sangoma Technologies Corporation. This project is not affiliated with or
endorsed by either.

## License

Fax over Meshtastic is released under the MIT license ([LICENSE](LICENSE)).
Before adapting other source, record its author, repository, revision, license and modifications
here, and keep its notice with the copied files.
