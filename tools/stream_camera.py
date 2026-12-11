#!/usr/bin/env python3
"""
Имитатор источника видеопотока (IP-видеокамеры)
Генерирует тестовый UDP-видеопоток на заданный IP адрес и порт шлюза.
"""
import ctypes
import socket
import time
import sys

GATEWAY_IP = "10.50.1.10"
GATEWAY_PORT = 5006
PACKET_SIZE = 1316  # Стандартный размер MPEG-TS кадра (7 пакетов по 188 байт)
PACKETS_PER_SEC = 200 # ~2.1 Мбит/с битрейт

def main():
    target_ip = sys.argv[1] if len(sys.argv) > 1 else GATEWAY_IP
    target_port = int(sys.argv[2]) if len(sys.argv) > 2 else GATEWAY_PORT
    rate = int(sys.argv[3]) if len(sys.argv) > 3 else PACKETS_PER_SEC

    # Windows: поднимаем разрешение системного таймера до 1 мс,
    # иначе time.sleep(5 мс) реально спит ~15.6 мс и поток режется до ~64 пак/с
    if sys.platform == 'win32':
        ctypes.windll.winmm.timeBeginPeriod(1)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f"[*] Запуск генерации тестового видеопотока -> {target_ip}:{target_port} (UDP)")
    print(f"[*] Размер пакета: {PACKET_SIZE} байт | Целевая интенсивность: {rate} пак/с (~{rate * PACKET_SIZE * 8 / 1000:.0f} Кбит/с)")

    seq = 0
    interval = 1.0 / rate

    try:
        # Абсолютное расписание: каждый следующий пакет по метке next_tx,
        # дрейф не накапливается даже при неточном sleep
        next_tx = time.perf_counter()
        window_start = next_tx
        window_pkts = 0
        while True:
            # Формируем тестовый MPEG-TS пакет с сигнатурой 0x47
            payload = bytearray([0x47] * PACKET_SIZE)
            payload[1:5] = seq.to_bytes(4, byteorder='big')

            sock.sendto(payload, (target_ip, target_port))
            seq += 1
            window_pkts += 1

            if window_pkts >= 200:
                elapsed = time.perf_counter() - window_start
                fact_rate = window_pkts / elapsed if elapsed > 0 else 0.0
                print(f"[STREAM] Отправлено: {seq} | Фактический темп: {fact_rate:.1f} пак/с")
                window_pkts = 0
                window_start = time.perf_counter()

            next_tx += interval
            now = time.perf_counter()
            if next_tx > now:
                time.sleep(next_tx - now)
            else:
                next_tx = now  # отстали от расписания - паузу пропускаем
    except KeyboardInterrupt:
        print("\n[*] Передача остановлена пользователем.")
    finally:
        sock.close()
        if sys.platform == 'win32':
            ctypes.windll.winmm.timeEndPeriod(1)

if __name__ == "__main__":
    main()
