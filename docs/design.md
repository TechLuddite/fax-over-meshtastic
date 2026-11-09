<!-- Copied from Substrata document "Fax over Meshtastic: technical design" (path design/technical-write-up, revision 1) on 2026-11-08. Status there: draft, not human reviewed. -->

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
- Meshtastic node: connected to the Pi by USB serial or over the network, driven by the Meshtastic Python library.
- Gateway daemon: a small Python service that links Asterisk, the OCR step and the Meshtastic library.

The alternative is a USB fax modem on the Pi with HylaFAX, with no ATA. It has fewer parts, but USB fax modems are now hard to find and driver support varies. The ATA and Asterisk route uses parts that are still sold.

## Addressing: dialling a node ID

A Meshtastic node number is a 32-bit unsigned integer. The apps show it as `!` followed by eight hex characters, for example `!a1b2c3d4`. Hex letters can't be dialled on a keypad. Converted to decimal, the same number is at most ten digits (the maximum is 4294967295).

The dial plan works as follows.

1. The sender dials the destination node number in decimal, padded to ten digits.
2. The ATA sends the dialled digits to Asterisk as the SIP destination.
3. Asterisk matches a ten-digit pattern, answers, and runs ReceiveFAX into a TIFF file. It passes the digits to the daemon.
4. The daemon converts the digits to the node ID: `!%08x` of the integer.

A directory card listing each gateway's dial number would be printed beside each machine. Short-code aliases (for example, dial 101 for a named site) can be added in the Asterisk dial plan.

## Outbound path: fax to mesh

1. The fax machine calls the gateway, and Asterisk saves the received pages as a TIFF.
2. The daemon splits the pages and runs Tesseract OCR on each one.
3. The text is cleaned up: whitespace collapsed, non-ASCII characters removed or transliterated.
4. A short header is added with the source node, a message ID and the part number.
5. The text is split into chunks that fit the Meshtastic payload limit. The usable payload is about 200 bytes per packet (likely; confirm against the current firmware constant).
6. Each chunk is sent as a direct message to the destination node, with want_ack set.
7. Optionally, the daemon faxes a one-page delivery receipt back to the sender once all the ACKs arrive.

## Inbound path: mesh to fax

1. The daemon subscribes to received text packets addressed to its node.
2. It reassembles multi-part messages by message ID. Any message that stays incomplete after a timeout is printed with a marker showing the missing parts.
3. It renders the text to a fax-ready TIFF (G3 or G4, 204×196 fine resolution). The page carries a header with the sender's node name, the time and the message ID.
4. The daemon writes an Asterisk call file that dials the ATA extension and runs SendFAX.
5. If the machine is busy or doesn't answer, the daemon retries on a backoff.

This path also accepts plain direct messages from any Meshtastic app user. That gives a "text to paper" service with no fax machine needed at the sending end.

## Risks

- R1, OCR accuracy. Standard fax resolution (204×98) gives poor OCR. The mitigation is to tell senders to use fine mode and typed text in a large, plain font. Handwriting will mostly fail. The original TIFF can be kept locally for audit.
- R2, airtime. LoRa throughput is low, and some regions enforce duty-cycle limits, for example in the EU 868 MHz bands. A full page of text is about ten packets, and on a busy mesh that is a noticeable load. The mitigation is a per-message size cap and a page limit.
- R3, delivery confidence. Meshtastic ACKs confirm delivery per packet, hop by hop. They don't confirm the end-to-end message. The daemon needs its own reassembly and receipt logic.
- R4, privacy. Fax content sits in plain text on both gateways and crosses the mesh. Use direct messages, which newer firmware encrypts with public keys (likely; confirm which firmware version added this). Also purge the gateway files on a schedule.
- R5, local fax reliability over G.711. On a quiet LAN this is usually fine. If it isn't, enable T.38 between the ATA and Asterisk.

## Open questions

- Q1. Does any existing project already do this? Owner: TechLuddite, to search GitHub and the Meshtastic community before building.
- Q2. What is the current maximum text payload in Meshtastic firmware? Owner: whoever writes the chunker, to check the firmware source.
- Q3. Should the dial format be the raw ten-digit decimal number, or short aliases only? Owner: TechLuddite, as a design decision.
- Q4. Which ATA models to standardise on, and whether their dial-plan settings pass ten-digit strings through unchanged. Owner: first prototype build.

## Prototype plan

1. Use one Pi, one ATA, one fax machine and two Meshtastic nodes on a desk.
2. Get Asterisk to receive a fax from the machine into a TIFF.
3. Add the inbound path first, mesh text to printed fax, because it doesn't depend on OCR.
4. Add OCR and the outbound path.
5. Test across real distance with a second gateway.
