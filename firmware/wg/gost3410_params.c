/* Параметры кривой id-tc26-gost-3410-2012-256-paramSetA (ГОСТ Р 34.10-2012)
 * и константы метода Монтгомери. АВТОГЕНЕРИРОВАНО tools/gen_gost3410_params.py
 * из эталона bi-zone/ruwireguard-go crypto/gost/gost3410/params.go (GPLv3,
 * (C) Sergey Matveev; (C) 2020 BI.ZONE LLC). Дата: 2026-11-17.
 * РУЧНАЯ ПРАВКА ЗАПРЕЩЕНА — править скрипт и перегенерировать. */

#include "gost3410.h"

const uint32_t G3410_P[8] = { 0xfffffd97u, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu };
const uint32_t G3410_Q[8] = { 0x6c360c67u, 0xc115af55u, 0xc87b6635u, 0x0fd8cddfu, 0x00000000u, 0x00000000u, 0x00000000u, 0x40000000u };
const uint32_t G3410_R2[8] = { 0x0005cf11u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u };
const uint32_t G3410_ONE_MONT[8] = { 0x00000269u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u };
const uint32_t G3410_SQRT_EXP[8] = { 0xffffff66u, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0x3fffffffu };
const uint32_t G3410_N0 = 0x75d5add9u;

const gcurve G3410_PARAMSET_A = {
    .P  = {{ 0xfffffd97u, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu }},
    .Q  = {{ 0x6c360c67u, 0xc115af55u, 0xc87b6635u, 0x0fd8cddfu, 0x00000000u, 0x00000000u, 0x00000000u, 0x40000000u }},
    .A  = {{ 0x2fc81048u, 0x6d0078e6u, 0xbfb73698u, 0x94db4f98u, 0x31449efdu, 0x75e9b606u, 0x398e1cd1u, 0xca0709ccu }},
    .B  = {{ 0x5cc63966u, 0xacd1216du, 0x6773c810u, 0x534b728eu, 0x1a5032feu, 0xfb4e95d3u, 0xf6a4aee7u, 0xb76e3775u }},
    .GX = {{ 0x0212685fu, 0x5d68b746u, 0xb9e4b2eeu, 0xbd61e3e8u, 0xdc10c5a7u, 0xde05fae3u, 0xdc922c9cu, 0x9d59c70au }},
    .GY = {{ 0xfaf2df5du, 0x23e4aa4bu, 0x015edae6u, 0x0e294bb0u, 0x5de8612du, 0x03f3d027u, 0x61b25648u, 0xc8c409f7u }},
    .cofactor = 4u,
};
