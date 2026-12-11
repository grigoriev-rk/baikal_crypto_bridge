#!/usr/bin/env python3
"""
ПО АРМ Инициализации криптошлюза Baikal BE-U1000
Обеспечивает формирование конфигурационного файла, доставку ключей и управление режимами.
"""
import json
import sys
import os

CONFIG_FILE = "gateway_config.json"

def generate_default_config():
    config = {
        "device_id": "BAIKAL-BE-U1000-GW-001",
        "crypto": {
            "mode": "GOST-R-34.12-2015",
            "cipher": "Kuznyechik-CTR",
            "key_source": "INTERNAL_RNG", # или RUTOKEN_ECP_3
            "key_size_bits": 256
        },
        "network": {
            "eth1_camera": {
                "ip": "10.50.1.10",
                "netmask": "255.255.255.0",
                "gateway": "10.50.1.1",
                "listen_port": 5006
            },
            "eth2_server": {
                "ip": "10.50.2.10",
                "netmask": "255.255.255.0",
                "gateway": "10.50.2.1",
                "target_ip": "10.50.2.100",
                "target_port": 5006
            }
        }
    }
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)
    print(f"[+] Сформирован эталонный файл конфигурации: {CONFIG_FILE}")

def main():
    print("==================================================")
    print("  АРМ Инициализации криптошлюза (Байкал BE-U1000)")
    print("==================================================")
    generate_default_config()

if __name__ == "__main__":
    main()
