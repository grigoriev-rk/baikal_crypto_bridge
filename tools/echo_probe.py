#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
echo_probe.py - имитатор "источника, который проверяет обратный канал" для
теста Reverse Plane шлюза (ETH2 -> ETH1).

Отправляет N нумерованных пакетов на шлюз (по умолчанию 10.50.1.10:5006) и
ТЕМ ЖЕ сокетом принимает эхо-ответы (шлюз возвращает их с 10.50.1.10:5006).
Сверяет номера, печатает отправлено/принято/потери/RTT.

Запуск на ноутбуке-источнике (10.50.1.100):
    python server\\echo_probe.py [ip_шлюза] [порт] [число_пакетов] [интервал_мс]
    python server\\echo_probe.py 10.50.1.10 5006 200 5
Только стандартная библиотека.
"""

import socket
import struct
import sys
import time

# Устойчивость к пайпам/редиректам (cp1252 консоль Windows): UTF-8 с заменой
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Заголовок пакета probe: magic 'BKP1' (4 Б) + seq (uint32 BE) + метка времени (uint64 BE)
MAGIC = b"BKP1"
BODY = struct.Struct(">IQ")     # seq + метка времени
HDR_SIZE = 4 + BODY.size        # 16 байт


def build(seq: int, now_us: int, payload_size: int) -> bytes:
    return MAGIC + BODY.pack(seq, now_us) + bytes(payload_size - HDR_SIZE)


def parse(data: bytes):
    if len(data) < HDR_SIZE or data[:4] != MAGIC:
        return None
    seq, t_us = BODY.unpack_from(data, 4)
    return seq, t_us


def main() -> int:
    gw_ip = sys.argv[1] if len(sys.argv) > 1 else "10.50.1.10"
    gw_port = int(sys.argv[2]) if len(sys.argv) > 2 else 5006
    total = int(sys.argv[3]) if len(sys.argv) > 3 else 200
    interval_ms = float(sys.argv[4]) if len(sys.argv) > 4 else 5.0

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    sock.bind(("0.0.0.0", 0))
    sock.settimeout(0.05)

    sent = {}          # seq -> t_send_us
    rtts = []
    echoed = set()
    late = 0
    print(f"[*] echo_probe: {total} пакетов x {1316} Б на {gw_ip}:{gw_port}, "
          f"интервал {interval_ms} мс. Ожидание хвостов до 3 с после отправки.")

    t_start = time.perf_counter()
    next_tx = t_start
    for seq in range(total):
        # Перед отправкой выгребаем уже пришедшие эхо (неблокирующе по таймауту)
        deadline_tx = next_tx
        while True:
            remaining = deadline_tx - time.perf_counter()
            if remaining <= 0:
                break
            sock.settimeout(min(remaining, 0.05))
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            got = parse(data)
            if got is None:
                continue
            gseq, t_us = got
            if gseq in sent and gseq not in echoed:
                echoed.add(gseq)
                rtts.append(time.perf_counter() - t_us / 1e6)
        now_us = time.perf_counter_ns() // 1000
        pkt = build(seq, now_us, 1316)
        sock.sendto(pkt, (gw_ip, gw_port))
        sent[seq] = now_us
        next_tx += interval_ms / 1000.0
        if next_tx < time.perf_counter():
            next_tx = time.perf_counter()  # не догоняем "долг" взрывным темпом

    # Финальное ожидание хвостов эха
    t_end = time.perf_counter() + 3.0
    while time.perf_counter() < t_end:
        sock.settimeout(0.05)
        try:
            data, addr = sock.recvfrom(2048)
        except socket.timeout:
            continue
        got = parse(data)
        if got is None:
            continue
        gseq, t_us = got
        if gseq in sent and gseq not in echoed:
            echoed.add(gseq)
            rtts.append(time.perf_counter() - t_us / 1e6)
            late += 1

    lost = total - len(echoed)
    rtt_ms = (sum(rtts) / len(rtts) * 1000.0) if rtts else float("nan")
    rtt_max = (max(rtts) * 1000.0) if rtts else float("nan")
    print(f"[*] Итог echo_probe: отправлено {total}, эхо получено {len(echoed)}, "
          f"потери {lost} ({100.0 * lost / total:.2f}%), "
          f"RTT ср {rtt_ms:.2f} мс, RTT макс {rtt_max:.2f} мс")
    if lost:
        missing = sorted(set(sent) - echoed)
        preview = missing[:20]
        print(f"[!] Пропавшие seq: {preview}{' ...' if len(missing) > len(preview) else ''}")
    sock.close()
    return 0 if lost == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
