# E2E-тест тракта без платы:
# streamgui -> gateway_emu(:5006->5010) -> СШ(:5010->5008) -> webgui-приёмник
import json
import os
import subprocess
import time
import urllib.request

SRV = r'c:\Users\Grigoryev\Documents\baikal_project\server'
res = {}


def get(url, timeout=10):
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read())


def post(url, body=None, timeout=15):
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(url, data=data, method='POST')
    req.add_header('Content-Type', 'application/json')
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


EMU = 'http://127.0.0.1:8086/api/stats'
SG = 'http://127.0.0.1:8085'
RX = 'http://127.0.0.1:8082/api/stats'
GS = 'http://127.0.0.1:8081/api/state'

# 0. процесс уже запущены вызывающей командой; подождём телеметрию
time.sleep(4)

# 1. настройка источника: цель -> эмулятор шлюза (:5006)
post(SG + '/api/config', {'target_ip': '127.0.0.1', 'target_port': 5006,
                          'mode': 'pattern'})
post(SG + '/api/start')
time.sleep(10)

res['phase_v8_14kb'] = {
    'emu': get(EMU), 'gs': get(GS)['gs'], 'rx': get(RX)}
res['phase_v8_14kb']['rx'] = {k: res['phase_v8_14kb']['rx'][k]
                              for k in ('received_total', 'bitrate_kbps',
                                        'metric_mode', 'delivery_pct',
                                        'lost_total')}

# 2. буфер 1 КБ: каждая датаграмма 1316 Б не влезает -> Drop, потери у приёмника
post('http://127.0.0.1:8086/api/config', {'buffer_kb': 1})
time.sleep(8)
rx2 = get(RX)
res['phase_buf1kb'] = {
    'emu': {k: get(EMU)[k] for k in ('rx', 'tx', 'drop', 'buffer_kb')},
    'rx': {k: rx2[k] for k in ('received_total', 'bitrate_kbps',
                               'metric_mode', 'delivery_pct', 'lost_total',
                               'dup_total')}}

# 3. вернуть 14 КБ (v8) — потери должны прекратиться
post('http://127.0.0.1:8086/api/config', {'buffer_kb': 14})
time.sleep(8)
rx3 = get(RX)
emu3 = get(EMU)
res['phase_v8_back'] = {
    'emu': {k: emu3[k] for k in ('rx', 'tx', 'drop', 'buffer_kb')},
    'rx': {k: rx3[k] for k in ('received_total', 'bitrate_kbps',
                               'delivery_pct', 'lost_total')}}

post(SG + '/api/stop')
time.sleep(2)
res['stopped'] = {'running': get(SG + '/api/stats')['running']}

with open(os.path.join(SRV, 'e2e_res.txt'), 'w', encoding='utf-8') as f:
    json.dump(res, f, ensure_ascii=False, indent=1)
print('done')
