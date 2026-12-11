"""Прямая проверка Socket 7 платы: реальный GatewayConfig-кадр -> ответ."""
import json, os, socket, sys, time, zlib

try:  # cp1252-консоль Windows: кириллица в print не должна ронять пробник
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
import envload
envload.load()
import gwcfg_pb

_wk = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "crypto", "wg_keys.json"), encoding="utf-8"))
GS_PUB = _wk["GS"]["pub"]       # K_pub_GS, 33 Б hex — № 70 (WG-сессия с платы)

HOST = os.environ.get("BAIKAL_CFG_TCP_HOST", "10.50.2.10")
PORT = int(os.environ.get("BAIKAL_CFG_TCP_PORT", "9999"))

cfg = {
    "version": 1,
    "self_eth1_ip": "10.50.1.10",
    "self_eth2_ip": "10.50.2.10",
    "mask": "255.255.255.0",
    "source": {"ip": "10.50.1.100", "port": 5006},
    # № 70: wg_port = UDP WG-слушатель СШ (BAIKAL_GS_PORT, по умолчанию 5010);
    # wg_pub_key = K_pub_GS (33 Б) — плата инициирует хендшейк сама
    "server": {"ip": "10.50.2.100", "port": 5010,
               "wg_port": 5010, "wg_pub_key": GS_PUB},
    "flow": {"channels": []},
    "mode": {"passthrough_enabled": True, "dev_mode": True},
}
req = gwcfg_pb.frame(gwcfg_pb.encode_config(cfg))
print("req frame: %d B" % len(req))

t0 = time.time()
s = socket.create_connection((HOST, PORT), timeout=8)
s.sendall(req)
# плата не закрывает соединение — читаем ровно ОДИН кадр по спеке
# [len u32 LE][pb][crc32 u32 LE] через штатный deframe (CRC проверяется им же)
acc = bytearray()

def read_exact(n):
    while len(acc) < n:
        chunk = s.recv(4096)
        if not chunk:
            raise ConnectionError("EOF после %d Б" % len(acc))
        acc.extend(chunk)
    out = bytes(acc[:n])
    del acc[:n]
    return out

try:
    resp_pb = gwcfg_pb.deframe(read_exact)
except Exception as e:
    s.close()
    print("ОШИБКА приёма: %r" % e)
    print("сырые %d Б: %s" % (len(acc), acc[:64].hex()))
    sys.exit(1)
s.close()
print("resp frame OK: pb=%d B in %.2fs" % (len(resp_pb), time.time() - t0))
resp = gwcfg_pb.decode_response(resp_pb)
print("status=%s crc=%08x build=%s" % (
    resp.get("status"), resp.get("crc", 0), resp.get("build_id", "?")))
if resp.get("pub_key"):
    # decode_response возвращает pub_key/fingerprint как hex-СТРОКИ
    print("pub_key:", resp["pub_key"])
    print("fingerprint:", resp.get("fingerprint", ""))
    # № 70-prep: K_pub_GW платы сохраняется для WG-сессии (сторона СШ)
    kp_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "board_keys.json")
    with open(kp_path, "w", encoding="utf-8") as f:
        json.dump({"pub_key": resp["pub_key"],
                   "fingerprint": resp.get("fingerprint", ""),
                   "build_id": resp.get("build_id", ""),
                   "ts": time.strftime("%Y-%m-%d %H:%M:%S")},
                  f, ensure_ascii=False, indent=2)
    print("сохранено:", kp_path)
# эхо-CRC должно совпасть с crc32 нашего запроса
req_crc = zlib.crc32(req[4:-4]) & 0xFFFFFFFF
ok = resp.get("status") == 0 and resp.get("crc") == req_crc
print("crc_echo %s наш crc32(запроса) %08x -> %s" % (
    "==" if resp.get("crc") == req_crc else "!=", req_crc,
    "OK" if ok else "MISMATCH"))
sys.exit(0 if ok else 2)
