#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
echo_back.py - имитатор "приемника, который отвечает" для теста обратного
ретранслятора шлюза (Reverse Plane ETH2 -> ETH1).

Слушает UDP-порт и возвращает КАЖДУЮ принятую датаграмму обратно отправителю
(адрес и порт берутся из recvfrom). Заменяет receiver.py/VLC на время echo-теста
(правило стенда: на порту один слушатель).

Запуск на ПК (10.50.2.100):
    python server\\echo_back.py            # порт 5006 по умолчанию
    python server\\echo_back.py 5006
Только стандартная библиотека. Порт аргументом можно переопределить.
"""

import socket
import sys

# Устойчивость к пайпам/редиректам (cp1252 консоль Windows): UTF-8 с заменой
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def main() -> int:
    port = 5006
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            print(f"[!] Некорректный порт: {sys.argv[1]!r}")
            return 2

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    sock.bind(("0.0.0.0", port))

    n_in = n_out = n_err = 0
    print(f"[*] echo_back запущен на 0.0.0.0:{port} (UDP)")
    print("[*] Каждая принятая датаграмма отправляется обратно отправителю. Ctrl+C - выход.")
    try:
        while True:
            data, addr = sock.recvfrom(2048)
            n_in += 1
            try:
                sock.sendto(data, addr)
                n_out += 1
            except OSError as e:
                n_err += 1
                print(f"[!] Ошибка sendto {addr}: {e}")
            if n_in % 200 == 0:
                print(f"[ECHO] принято {n_in}, возвращено {n_out}, ошибок {n_err}")
    except KeyboardInterrupt:
        print(f"\n[*] Итог echo_back: принято {n_in}, возвращено {n_out}, ошибок {n_err}")
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
