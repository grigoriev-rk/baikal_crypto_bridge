#!/usr/bin/env python3
"""
ПО Сервера-приемника (Receiver) — консольный фронтенд.

Прием ретранслированного видеопотока по UDP, замер сетевой статистики,
битрейта и ЧЕСТНОГО процента потерь по sequence number пакетов.

Вся логика вынесена в receiver_core.ReceiverCore (общее ядро с веб-панелью
webgui). Этот скрипт — тонкая обертка для отладки/замеров из консоли;
вывод совпадает с прежней версией.

Запуск:
  python receiver.py                # порт 5006
  python receiver.py 5506           # свой порт
  python receiver.py 5006 dump.ts   # + дамп потока в файл
"""
import sys
import time

from receiver_core import ReceiverCore

STAT_INTERVAL = 2.0   # период вывода строки статистики, с


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5006
    out_path = sys.argv[2] if len(sys.argv) > 2 else None

    rcv = ReceiverCore(port=port, dump_path=out_path)
    rcv.start()
    print(f"[*] Сервер-приемник запущен на 0.0.0.0:{port} (UDP)", flush=True)
    print("[*] Ожидание входящего видеопотока от криптошлюза Baikal BE-U1000...", flush=True)
    print("[*] Потери считаются по sequence number из payload[1:5] (см. stream_camera.py)", flush=True)

    last_stat_time = time.time()
    try:
        while True:
            time.sleep(0.2)
            now = time.time()
            if now - last_stat_time >= STAT_INTERVAL:
                st = rcv.tick_stats()
                loss_text = st["loss_text"] if st["loss_pct"] is not None else \
                    "потеря: н/д (формат seq чужой)"
                print(f"[RECV] Пакетов: {st['interval_packets']:6d} | От: {st['last_source']} | "
                      f"Битрейт: {st['bitrate_kbps']:6.1f} Кбит/с | "
                      f"ВСЕГО: принято {st['received_total']}, {loss_text}", flush=True)
                last_stat_time = now
    except KeyboardInterrupt:
        st = rcv.get_stats()
        if st["seq_guard_active"]:
            total_pkts = st["received_total"] + st["lost_total"]
            loss_pct = (100.0 * st["lost_total"] / total_pkts) if total_pkts > 0 else 0.0
            print(f"\n[ИТОГ] Принято: {st['received_total']} | Потеряно: {st['lost_total']} "
                  f"({loss_pct:.2f}%) | Дублей: {st['dup_total']}")
        else:
            print(f"\n[ИТОГ] Принято: {st['received_total']} | Потери не считались (формат seq чужой)")
    finally:
        rcv.stop()
        if out_path:
            print(f"[*] Дамп потока сохранен: {out_path}. "
                  f"Откройте его в VLC как файл для проверки играбельности.")


if __name__ == "__main__":
    main()