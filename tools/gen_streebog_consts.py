#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Генератор firmware/wg/streebog_consts.c из эталона gogost (bi-zone/ruwireguard-go).

Извлекает константы ГОСТ Р 34.11-2012 «Стрибог» (pi[256], tau[64], C[12][64],
A[64]) из crypto/gost/internal/gost34112012/hash.go и записывает C-файл.

Важно:
  * сгенерированный файл ручной правке не подлежит — правится только этот
    скрипт, затем файл перегенерируется;
  * A-матрица собирается BigEndian (как в init() эталона:
    binary.BigEndian.Uint64) — проверено дифференциальной отладкой;
  * таблицы объявлены const (не static): streebog.c ссылается на них extern.

Запуск: python tools/gen_streebog_consts.py [путь к hash.go]
"""
import os, re, sys, pathlib, datetime

DEFAULT_SRC = (r'%LOCALAPPDATA%\baikal_tools'
               r'\ruwireguard-go\ruwireguard-go-master'
               r'\crypto\gost\internal\gost34112012\hash.go')

src = pathlib.Path(sys.argv[1] if len(sys.argv) > 1
                   else os.path.expandvars(DEFAULT_SRC))
text = src.read_text(encoding='utf-8')

# --- маркеры секций ---
idx_pi = text.find('pi [256]byte')
idx_tau = text.find('tau [64]int')
idx_c = text.find('c [12][BlockSize]byte')
idx_as = text.find('as := [64][]byte{')
assert 0 < idx_pi < idx_tau < idx_c < idx_as, 'section markers not found'

# --- pi[256], tau[64] ---
pi = [int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{2})', text[idx_pi:idx_tau])][:256]
tau = [int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{2})', text[idx_tau:idx_c])][:64]

# --- C[12][64]: 12 блоков по 64 байта ---
csec = text[idx_c:idx_as]
cblocks = re.findall(r'((?:\s*0x[0-9a-fA-F]{2},){63}\s*0x[0-9a-fA-F]{2})', csec)
assert len(cblocks) == 12, f'C blocks: {len(cblocks)}'
C = [[int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{2})', b)] for b in cblocks]

# --- A[64]: 64 группы по 8 байт, сборка uint64 BigEndian (как init() эталона) ---
groups = re.findall(r'\[\]byte\{((?:\s*0x[0-9a-fA-F]{2},){7}\s*0x[0-9a-fA-F]{2})\}', text[idx_as:])
assert len(groups) == 64, f'A groups: {len(groups)}'
A = [int.from_bytes(bytes(int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{2})', g)), 'big')
     for g in groups]

assert len(pi) == 256 and len(tau) == 64 and len(C) == 12 and len(A) == 64

# --- генерация C-файла ---
out = pathlib.Path(__file__).resolve().parent.parent / 'firmware' / 'wg' / 'streebog_consts.c'
L = []
L.append('/* Константы ГОСТ Р 34.11-2012 (Стрибог): pi[256], tau[64], C[12][64], A[64].')
L.append(' * Автогенерировано скриптом tools/gen_streebog_consts.py из эталона')
L.append(' * gogost/gost34112012/hash.go (bi-zone/ruwireguard-go; GPLv3,')
L.append(' * (C) Sergey Matveev; (C) 2020 BI.ZONE LLC).')
L.append(f' * Источник: {src}')
L.append(f' * Дата генерации: {datetime.date.today().isoformat()}.')
L.append(' * РУЧНАЯ ПРАВКА ЗАПРЕЩЕНА: править скрипт и перегенерировать. */')
L.append('')
L.append('#include "streebog.h"')
L.append('')
L.append('const uint8_t SBOG_PI[256] = {')
for i in range(0, 256, 12):
    L.append('    ' + ''.join(f'0x{v:02x},' for v in pi[i:i + 12]))
L.append('};')
L.append('')
L.append('const uint8_t SBOG_TAU[64] = {')
for i in range(0, 64, 12):
    L.append('    ' + ''.join(f'0x{v:02x},' for v in tau[i:i + 12]))
L.append('};')
L.append('')
L.append('const uint8_t SBOG_C[12][64] = {')
for b in C:
    L.append('    {' + ''.join(f'0x{v:02x},' for v in b) + '},')
L.append('};')
L.append('')
L.append('const uint64_t SBOG_A[64] = {')
L.append('    ' + ''.join(f'0x{v:016x}ULL,' for v in A))
L.append('};')
L.append('')

out.write_text('\n'.join(L), encoding='utf-8', newline='\n')

# --- контроль ---
print('OK', out)
print('pi[0:4] =', [hex(x) for x in pi[:4]])          # fc ee dd 11 (ГОСТ)
print('C0[0:4] =', [hex(x) for x in C[0][:4]])        # 7 45 a6 f2
print('A0     =', hex(A[0]))                          # 0x70b4a02ba7fa208e
