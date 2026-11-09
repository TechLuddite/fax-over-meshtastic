# fax-over-meshtastic

A fax gateway at each end of a Meshtastic LoRa mesh. Each gateway is a Raspberry Pi running Asterisk, an analogue telephone adapter (ATA) and a Meshtastic node. A sender dials the destination node number in decimal, padded to ten digits. The sending gateway receives the fax locally, runs OCR, and sends the text store-and-forward over the mesh. The receiving gateway renders the text to a TIFF and faxes it to its local machine. Plain Meshtastic direct messages to a gateway node also print as faxes.

No PSTN line is used. The only calls are between each fax machine and its own gateway.

Status: idea stage. The technical design is a draft and has not been reviewed.

Prototype order:

1. Asterisk receives a fax from the local machine into a TIFF.
2. Inbound path: mesh text to printed fax.
3. OCR and the outbound path: fax to mesh text.
4. A second gateway at real distance.
