<!-- Copied from Substrata document "Fax over Meshtastic: technical design" (path design/technical-write-up, revision 2) on 2026-11-09. Status there: draft, not human reviewed. Edited here on 2026-11-27 after prototype step 2: inbound path steps 4 and 5, and risk R6. Edited again on 2026-11-27 after prototype step 3: outbound path steps 1, 2, 5 and 6, and risk R1. Edited again on 2026-11-27 after prototype step 4: components, outbound path step 6, inbound path steps 1 and 2, risk R3 and question Q2. Edited again on 2026-11-27 after prototype step 5: components, outbound path step 6, inbound path step 2 and implementation status. None of those edits are in Substrata. -->

# Fax over Meshtastic: technical design

## Summary

A fax gateway sits on each end of a Meshtastic LoRa mesh. Each gateway is a small Linux computer (a Raspberry Pi is enough), an analogue telephone adapter (ATA) and a Meshtastic node. A sender at a fax machine dials a ten-digit number that encodes the destination node ID. The gateway takes the fax, runs OCR to turn it into plain text, and sends the text over the mesh. The receiving gateway renders the text as a page and faxes it to its local machine. A Meshtastic user can also send a plain text message straight to a gateway node, and it arrives on paper.

No PSTN line or phone number is involved anywhere. The only telephone "calls" are local ones between a fax machine and its own gateway.

Prior art: a quick search found no existing fax-over-Meshtastic project. Status: speculative. A search of GitHub and the Meshtastic forums and Discord would confirm it.

## Why not send the fax itself

Normal fax over IP uses T.38, which relays the T.30 fax session in real time. That needs low latency and a steady link of several kilobits per second. A Meshtastic link gives a few hundred bytes per packet, with seconds of latency per hop and duty-cycle limits. A live T.30 handshake would time out.

Sending the page image store-and-forward is also impractical. A compressed G3 page is tens of kilobytes. That means hundreds of packets per page. Text is roughly 2 KB per full page and a short note fits in one or two packets.

The design therefore makes three choices.

1. Terminate the fax call locally at each gateway, so nothing time-sensitive crosses the mesh.
2. Convert pages to text with OCR before transmission.
3. Forward the text store-and-forward and re-render it at the far end.

## Components

Each gateway contains the following.

- Fax machine: any ordinary analogue G3 machine.
- ATA: one FXS port, registered over SIP to the Pi on the local network. A Grandstream HT801 or a similar model is enough. Because the ATA and the Pi share a LAN, G.711 passthrough should be adequate and T.38 is optional.
- Pi running Asterisk: provides the SIP endpoint and the fax functions ReceiveFAX and SendFAX, which use the SpanDSP library.
- Meshtastic node: connected to the Pi by USB serial or over the network, driven by the Meshtastic Python library. Decided on 2026-11-27: the prototype reaches the node through the library's TCP interface. A node serves one TCP client at a time, so on a real gateway one process must hold the connection for both sending and receiving.
- Gateway daemon: a small Python service that links Asterisk, the OCR step and the Meshtastic library. Decided on 2026-11-27: `faxmesh.gateway` is that service. It holds the node's one connection, sends each received fax and queues each received message as a fax. It runs as the user `faxmesh` and Asterisk runs as the user `asterisk`, each from its own systemd unit, and the two share the spool through the group `faxspool`. The README sections Gateway daemon and Services describe the state files, the retries and the unit settings.

The alternative is a USB fax modem on the Pi with HylaFAX, with no ATA. It has fewer parts, but USB fax modems are now hard to find and driver support varies. The ATA and Asterisk route uses parts that are still sold.

## Addressing: dialling a node ID

A Meshtastic node number is a 32-bit unsigned integer. The apps show it as `!` followed by eight hex characters, for example `!a1b2c3d4`. Hex letters can't be dialled on a keypad. Converted to decimal, the same number is at most ten digits (the maximum is 4294967295).

The dial plan works as follows.

1. The sender dials the destination node number in decimal, padded to ten digits.
2. The ATA sends the dialled digits to Asterisk as the SIP destination.
3. Asterisk matches a ten-digit pattern, answers, and runs ReceiveFAX into a TIFF file. It passes the digits to the daemon.
4. The daemon converts the digits to the node ID: `!%08x` of the integer.

The daemon refuses `0000000000` (node 0), `4294967295` (the broadcast address) and anything above the 32-bit range, because a fax is always a direct message.

A directory card listing each gateway's dial number would be printed beside each machine. Short-code aliases (for example, dial 101 for a named site) can be added in the Asterisk dial plan.

## Outbound path: fax to mesh

1. The fax machine calls the gateway, and Asterisk saves the received pages as a TIFF. Decided on 2026-11-27: when the call ends, the dial plan writes a marker file beside the TIFF with the `FILE()` function from `func_env`. The marker holds the dialled digits, the fax status, the page count and the TIFF name. The daemon reads a TIFF only when its marker exists and the status is `SUCCESS`. Asterisk is built without `System()` and AGI, so the dial plan cannot run a program. The manager interface stays unconfigured.
2. The daemon splits the pages and runs Tesseract OCR on each one. Decided on 2026-11-27: OCR is the `tesseract` program from the Debian 13 package, English only, started with an argument list and no shell. `faxmesh.ocr` refuses a fax of more than 10 pages and stops Tesseract after 60 seconds on one page.
3. The text is cleaned up: whitespace collapsed, non-ASCII characters removed or transliterated.
4. Each part gets a header line `FX1 <message ID, 6 hex> <part>/<total>`. The source node is not in the header, because the receiver reads it from the packet's `from` field.
5. The text is split into parts of at most 200 bytes including the header, breaking after a space or newline where one exists. See Q2 for where 200 comes from. A fax whose text needs more than 20 parts (risk R2) is refused whole and nothing is sent. Telling the sender about a refused fax is open.
6. Each part is sent as a direct message to the destination node, with want_ack set. Decided on 2026-11-27: the send is behind a small interface in `faxmesh.outbound`. `OutboxSender` writes each part to a file in an outbox folder. `faxmesh.mesh.MeshSender` sends each part through a node with the Meshtastic Python library as a text direct message with want_ack set, and waits up to 120 seconds for the node to report the acknowledgement before it sends the next part. A failure report or a timeout stops the message, and the parts already sent stay sent. Sends start at least 3 seconds apart, because the node refuses text packets from its client that follow each other within about 2 seconds. Decided on 2026-11-27 for the daemon: the packets of a fax are written to a job file before the first send, and the count of acknowledged packets after each one. A failed send is tried again with the same message ID after 30 seconds, doubling up to 900 seconds, and after 8 failures in a row the fax is moved to the `failed` folder. The TIFF and its marker are deleted only after the last acknowledgement.
7. Optionally, the daemon faxes a one-page delivery receipt back to the sender once all the ACKs arrive.

## Inbound path: mesh to fax

1. The daemon subscribes to received text packets addressed to its node. Decided on 2026-11-27: `faxmesh.mesh.MeshReceiver` takes the library's text packets and drops any packet that is not addressed to its own node number, that comes from node 0, the broadcast address or itself, that is not a text packet, or whose payload is empty or longer than 233 bytes. Broadcast text on a channel is therefore not printed.
2. It reassembles multi-part messages by sender and message ID, and drops duplicate parts, including retransmits that arrive after the message completed. Any message that stays incomplete after a timeout is printed with `[part N of M missing]` in place of each gap. Decided on 2026-11-27: a part whose header claims more than 20 parts is refused. At most 2 unfinished messages per sender and 16 in total are held, and at most 30 whole messages per hour are passed on to be printed. A part with an `FX1` header must be printable ASCII. A plain message is reduced to ASCII first. Decided on 2026-11-27 for the daemon: received parts are stored on disk and restored after a restart, and the sender and message ID of each printed message are kept for 24 hours, so a part that is sent again after a restart at either end does not print a second fax.
3. It renders the text to a fax TIFF: 1-bit, Group 4, 1728 pixels wide, 204×196 dpi (fine mode). Each page header carries the sender's node name and ID, a `REPLY` line with the sender's ten-digit dial number, the time, the message ID and the page number. A header too long for the page wraps onto further lines rather than being cut.
4. The daemon writes an Asterisk call file that dials the fax machine endpoint and runs SendFAX. Decided on 2026-11-27: the trigger is a call file in Asterisk's outgoing spool, read by `pbx_spool`. AMI is not used, so no manager network interface is opened. `faxmesh.print_fax` writes the file elsewhere and renames it into the spool. Decided on 2026-11-27 for the daemon: the TIFF and the call file carry a job name that the daemon stores before the first call, each step is one rename, and after a restart `print_fax` reads from the files which step was reached, so the call file enters the spool once.
5. If the machine is busy or doesn't answer, Asterisk retries from the call file: five retries, 120 seconds apart. That is a fixed interval, not a backoff. Asterisk deletes the call file once the call is answered, so a fax that fails after the answer is not retried. Retrying those is open.

This path also accepts plain direct messages from any Meshtastic app user. That gives a "text to paper" service with no fax machine needed at the sending end. A text packet that doesn't start with a valid `FX1` header is treated as one of these.

## Risks

- R1, OCR accuracy. Standard fax resolution (204×98) gives poor OCR. The mitigation is to tell senders to use fine mode and typed text in a large, plain font. Handwriting will mostly fail. The original TIFF can be kept locally for audit. An observation from 2026-11-08: Tesseract read the hex node ID `!a1b2c3d4` on a rendered page as `!alb2c3d4`, while the decimal dial number read back correctly. Anything a recipient needs to copy or OCR from a page, such as the reply address, should therefore be printed in digits. An observation from 2026-11-27: two typed pages of 441 characters, drawn in a 32 pixel monospaced font and faxed in fine mode over loopback SIP, came back from Tesseract 5.5.0 with every character correct. That is one clean rendered fax, not a scanned page from a real machine.
- R2, airtime. LoRa throughput is low, and some regions enforce duty-cycle limits, for example in the EU 868 MHz bands. A full page of text is about ten packets, and on a busy mesh that is a noticeable load. The mitigation is a per-message cap, set to 20 parts by default (about two pages).
- R3, delivery confidence. Meshtastic ACKs confirm delivery per packet, hop by hop. They don't confirm the end-to-end message. The daemon needs its own reassembly and receipt logic. Observed in simulation on 2026-11-27: for a direct message to a neighbouring node, the library reports a routing reply whose sender is the destination node. `MeshSender` counts that as acknowledged by the destination. A reply from any other node means that a node repeated the packet, and it is counted separately. Neither proves that the far gateway printed the fax.
- R4, privacy. Fax content sits in plain text on both gateways and crosses the mesh. Use direct messages, which newer firmware encrypts with public keys (likely; confirm which firmware version added this). Also purge the gateway files on a schedule.
- R5, local fax reliability over G.711. On a quiet LAN this is usually fine. If it isn't, enable T.38 between the ATA and Asterisk.
- R6, TIFF compatibility with SendFAX. The renderer writes Group 4 TIFFs with Pillow. SpanDSP's SendFAX accepted them without conversion for the two-page files in the prototype step 1 and step 2 tests on 2026-11-27, sent to Asterisk's ReceiveFAX. A real fax machine is not verified.

## Open questions

- Q1. Does any existing project already do this? Owner: TechLuddite, to search GitHub and the Meshtastic community before building.
- Q2. What is the current maximum text payload in Meshtastic firmware? Partly answered on 2026-11-08 from source, not from a radio. The protobufs define `Constants.DATA_PAYLOAD_LEN = 233` in `meshtastic/mesh.proto` (protobufs master at commit `85f3f43`). The firmware's `src/mesh/RadioInterface.h` defines `MAX_LORA_PAYLOAD_LEN 255` and `MESHTASTIC_PKC_OVERHEAD 12`, so public-key direct messages lose 12 more bytes of the radio frame. The chunker uses 200 bytes to leave margin for both. Partly answered again on 2026-11-27 in simulation, with `meshtasticd` 2.7.26 and the Meshtastic Python library 2.7.11: a direct message with a 228 byte text payload was delivered and acknowledged, a 233 byte payload was refused by the sending node with `TOO_LARGE`, and the library refuses 234 bytes before sending. 229 to 232 bytes were not tried. The sending node's log showed those messages on channel hash `0x8`, which is likely channel encryption and not public-key encryption, although each node held the other's public key. The 200 byte parts of the chunker passed. Still open: the exact largest text payload that sends as a PKI direct message on current firmware, measured on hardware. Owner: first prototype build.
- Q3. Should the dial format be the raw ten-digit decimal number, or short aliases only? Owner: TechLuddite, as a design decision.
- Q4. Which ATA models to standardise on, and whether their dial-plan settings pass ten-digit strings through unchanged. Owner: first prototype build.

## Implementation status

As of 2026-11-08, the private repository `TechLuddite/fax-over-meshtastic` holds the parts of the inbound path that need no hardware: dial-string addressing, ASCII clean-up, the `FX1` framing and reassembly, and the TIFF renderer, with 32 passing tests. The Meshtastic library, the Asterisk integration and the OCR step of the outbound path are not written yet.

As of 2026-11-27, prototype steps 1 to 4 in the README pass in simulation. `docs/simulation-findings.md` records each step. The gateway daemon is not written.

Later on 2026-11-27, prototype step 5 in the README passes in simulation: the gateway daemon `faxmesh.gateway` and Asterisk run as systemd services at both gateways. No hardware has been tried.

## Prototype plan

1. Use one Pi, one ATA, one fax machine and two Meshtastic nodes on a desk.
2. Get Asterisk to receive a fax from the machine into a TIFF.
3. Add the inbound path first, mesh text to printed fax, because it doesn't depend on OCR.
4. Add OCR and the outbound path.
5. Test across real distance with a second gateway.

## Provenance of this document

Revision 1 was written by an AI agent and has not been human reviewed. Revision 2 was written by an AI agent on 2026-11-08 from revision 1, the `fax-over-meshtastic` summary in `ideas.backlog`, the Meshtastic protobufs and firmware sources on GitHub, and the code and test results in the repository. Treat the Q2 constants as sourced but dated, since firmware changes them over time. Treat the R1 OCR observation as one test page rendered by this project's renderer, not a measurement of real faxed pages.
