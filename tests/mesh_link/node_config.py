"""Simulation aid: set up, or check, one simulated node for the mesh link test.

    node_config.py set PORT      write the settings below. The node then
                                 restarts, which ends the meshtasticd process.
    node_config.py check PORT    print the settings and exit with status 1
                                 unless every one of them holds.

Settings:
  - MQTT module off, client proxy off, and no channel with MQTT uplink or
    downlink. A new node holds the address of the project's public MQTT
    server with the module off, and the firmware puts that address back when
    it is cleared. The address therefore stays, and the module is turned off
    explicitly. The test also runs in a network namespace with no route out.
  - No mesh transport over the network (UDP), and Bluetooth off.
  - LoRa region US. A node with no region has no public key, and a real
    gateway must have a region. The radio is simulated, so no region
    transmits anything.
"""

import sys
import time

from meshtastic.protobuf import config_pb2
from meshtastic.tcp_interface import TCPInterface

REGION = config_pb2.Config.LoRaConfig.RegionCode.US


def main(argv: list[str]) -> int:
    action, port = argv[0], int(argv[1])
    interface = TCPInterface("127.0.0.1", portNumber=port, timeout=30)
    try:
        node = interface.localNode
        local, module = node.localConfig, node.moduleConfig
        if action == "set":
            node.beginSettingsTransaction()
            module.mqtt.enabled = False
            module.mqtt.proxy_to_client_enabled = False
            node.writeConfig("mqtt")
            local.network.enabled_protocols = 0
            node.writeConfig("network")
            local.bluetooth.enabled = False
            node.writeConfig("bluetooth")
            local.lora.region = REGION
            node.writeConfig("lora")
            node.commitSettingsTransaction()
            time.sleep(1)
            return 0

        checks = {
            "MQTT module off": not module.mqtt.enabled,
            "MQTT client proxy off": not module.mqtt.proxy_to_client_enabled,
            "no channel with MQTT uplink or downlink": not any(
                channel.settings.uplink_enabled or channel.settings.downlink_enabled
                for channel in node.channels or []),
            "no mesh transport over the network": local.network.enabled_protocols == 0,
            "Bluetooth off": not local.bluetooth.enabled,
            "LoRa region set": local.lora.region == REGION,
            "public key present": len(local.security.public_key) == 32,
        }
        number = interface.myInfo.my_node_num
        for name, holds in checks.items():
            print(f"{'ok' if holds else 'NOT OK'}: node !{number:08x} on port {port}: {name}")
        return 0 if all(checks.values()) else 1
    finally:
        interface.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
