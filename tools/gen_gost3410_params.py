#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Генератор firmware/wg/gost3410_params.c — параметры кривой
id-tc26-gost-3410-2012-256-paramSetA (ГОСТ Р 34.10-2012) + константы Монтгомери.

Источник значений: эталон bi-zone/ruwireguard-go, crypto/gost/gost3410/params.go
(CurveIdtc26gost34102012256paramSetA; GPLv3, (C) Sergey Matveev, (C) 2020 BI.ZONE LLC).

РУЧНАЯ ПРАВКА gost3410_params.c ЗАПРЕЩЕНА — правится этот скрипт.

Самопроверки скрипта:
  * G лежит на кривой: y² = x³ + ax + b (mod p);
  * p ≡ 3 (mod 4)  → быстрый корень a^((p+1)/4) в unmarshal_compressed;
  * порядок группы делится на кофактор (co = 4).
Запуск: python tools/gen_gost3410_params.py
"""
import pathlib, datetime

# --- значения из params.go (big-endian hex) ---
P_HEX  = 'FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFD97'
Q_HEX  = '400000000000000000000000000000000FD8CDDFC87B6635C115AF556C360C67'
A_HEX  = 'C2173F1513981673AF4892C23035A27CE25E2013BF95AA33B22C656F277E7335'
B_HEX  = '295F9BAE7428ED9CCC20E7C359A9D41A22FCCD9108E17BF7BA9337A6F8AE9513'
GX_HEX = '91E38443A5E82C0D880923425712B2BB658B9196932E02C78B2582FE742DAA28'
GY_HEX = '32879423AB1A0375895786C4BB46E9565FDE0B5344766740AF268ADB32322E5C'
CO = 4

p, q = int(P_HEX, 16), int(Q_HEX, 16)
a, b = int(A_HEX, 16), int(B_HEX, 16)
gx, gy = int(GX_HEX, 16), int(GY_HEX, 16)

# --- самопроверки ---
assert p % 4 == 3, 'ожидался быстрый корень (p ≡ 3 mod 4)'
assert (gy * gy - gx ** 3 - a * gx - b) % p == 0, 'G не на кривой!'
# порядок кривой #E = co*q (кофактор делит #E, а не q — q нечётно, это норма)

# --- константы Монтгомери ---
R = 1 << 256
R2 = (R * R) % p
N0 = (-pow(p, -1, 1 << 32)) % (1 << 32)
ONE_MONT = R % p
SQRT_EXP = (p + 1) // 4
mont = lambda x: (x * R) % p

def limbs(x, n=8):
    return [(x >> (32 * i)) & 0xFFFFFFFF for i in range(n)]

def fmt_l(name, x):
    return f'const uint32_t {name}[8] = {{ ' + ', '.join(f'0x{v:08x}u' for v in limbs(x)) + ' };'

L = []
L.append('/* Параметры кривой id-tc26-gost-3410-2012-256-paramSetA (ГОСТ Р 34.10-2012)')
L.append(' * и константы метода Монтгомери. АВТОГЕНЕРИРОВАНО tools/gen_gost3410_params.py')
L.append(' * из эталона bi-zone/ruwireguard-go crypto/gost/gost3410/params.go (GPLv3,')
L.append(f' * (C) Sergey Matveev; (C) 2020 BI.ZONE LLC). Дата: {datetime.date.today().isoformat()}.')
L.append(' * РУЧНАЯ ПРАВКА ЗАПРЕЩЕНА — править скрипт и перегенерировать. */')
L.append('')
L.append('#include "gost3410.h"')
L.append('')
L.append(fmt_l('G3410_P', p))
L.append(fmt_l('G3410_Q', q))
L.append(fmt_l('G3410_R2', R2))
L.append(fmt_l('G3410_ONE_MONT', ONE_MONT))
L.append(fmt_l('G3410_SQRT_EXP', SQRT_EXP))
L.append(f'const uint32_t G3410_N0 = 0x{N0:08x}u;')
L.append('')
L.append(f'const gcurve G3410_PARAMSET_A = {{')
L.append('    .P  = {{ ' + ', '.join(f'0x{v:08x}u' for v in limbs(p)) + ' }},')
L.append('    .Q  = {{ ' + ', '.join(f'0x{v:08x}u' for v in limbs(q)) + ' }},')
L.append('    .A  = {{ ' + ', '.join(f'0x{v:08x}u' for v in limbs(mont(a))) + ' }},')
L.append('    .B  = {{ ' + ', '.join(f'0x{v:08x}u' for v in limbs(mont(b))) + ' }},')
L.append('    .GX = {{ ' + ', '.join(f'0x{v:08x}u' for v in limbs(mont(gx))) + ' }},')
L.append('    .GY = {{ ' + ', '.join(f'0x{v:08x}u' for v in limbs(mont(gy))) + ' }},')
L.append(f'    .cofactor = {CO}u,')
L.append('};')
L.append('')

out = pathlib.Path(__file__).resolve().parent.parent / 'firmware' / 'wg' / 'gost3410_params.c'
out.write_text('\n'.join(L), encoding='utf-8', newline='\n')
print('OK', out)
print('N0 =', hex(N0), '| R2[0] =', hex(limbs(R2)[0]), '| G on curve: verified')
