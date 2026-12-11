/* Веха M2b-1: дифференциальные тесты gost3410 (VKO ГОСТ Р 34.10-2012,
 * кривая id-tc26-gost-3410-2012-256-paramSetA) против эталона
 * bi-zone/ruwireguard-go (Curve.KEK2012256 как в device/noise_ecdh.go).
 * Native-запуск на ПК без платы. */
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <time.h>

#include "gost3410.h"
#include "vectors_m2b1.h"

static const gcurve *C = &G3410_PARAMSET_A;

static int hex2bin(const char *h, uint8_t *out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned v;
        if (sscanf(h + 2 * i, "%2x", &v) != 1) return -1;
        out[i] = (uint8_t)v;
    }
    return 0;
}

static int fails = 0;

#define CHECK(name, cond) do { \
        if (cond) printf("[OK]   %s\n", name); \
        else { printf("[FAIL] %s\n", name); fails++; } \
    } while (0)

/* хелпер: сравнить hex строки */
static int eq_hex(const char *expect, const uint8_t *got, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned v;
        if (sscanf(expect + 2 * i, "%2x", &v) != 1) return 0;
        if ((uint8_t)v != got[i]) return 0;
    }
    return 1;
}

int main(void) {
    const gcurve *c = C;

    /* sanity: детерминированная пара (d=2) даёт валидный compressed-ключ */
    {
        uint8_t pub33[G3410_PUB_COMPRESSED];
        uint8_t prv[32];
        memset(prv, 0, 32);
        prv[31] = 2;
        int rc = g3410_pubkey_from_private(prv, pub33, c);
        CHECK("sanity: pubkey_from_private(2)", rc == 0 && (pub33[0] == 2 || pub33[0] == 3));
    }

    for (int i = 0; i < G3410_VECTORS; i++) {
        char name[64];
        uint8_t prvA[32], pubA[33], prvB[32], pubB[33], ukm[8], out[32];
        hex2bin(G3410_V[i].prv_a, prvA, 32);
        hex2bin(G3410_V[i].pub_a, pubA, 33);
        hex2bin(G3410_V[i].prv_b, prvB, 32);
        hex2bin(G3410_V[i].pub_b, pubB, 33);
        hex2bin(G3410_V[i].ukm8, ukm, 8);

        /* 1. PublicKey(): ScalarBaseMult + MarshalCompressed */
        uint8_t derived[33];
        snprintf(name, sizeof name, "v%d pubkey_from_private(A)", i);
        CHECK(name, g3410_pubkey_from_private(prvA, derived, c) == 0 &&
                    eq_hex(G3410_V[i].pub_a, derived, 33));

        snprintf(name, sizeof name, "v%d pubkey_from_private(B)", i);
        CHECK(name, g3410_pubkey_from_private(prvB, derived, c) == 0 &&
                    eq_hex(G3410_V[i].pub_b, derived, 33));

        /* 2. SharedSecret ukm=1 (WG-хендшейк) */
        snprintf(name, sizeof name, "v%d shared_secret(A,B) ukm=1", i);
        CHECK(name, g3410_shared_secret(prvA, pubB, NULL, out, c) == 0 &&
                    eq_hex(G3410_V[i].kek1, out, 32));

        /* 3. симметрия: со стороны B */
        snprintf(name, sizeof name, "v%d shared_secret(B,A) ukm=1", i);
        CHECK(name, g3410_shared_secret(prvB, pubA, NULL, out, c) == 0 &&
                    eq_hex(G3410_V[i].kek1, out, 32));

        /* 4. случайный ukm */
        snprintf(name, sizeof name, "v%d shared_secret(A,B) ukm", i);
        CHECK(name, g3410_shared_secret(prvA, pubB, ukm, out, c) == 0 &&
                    eq_hex(G3410_V[i].kek_u, out, 32));

        /* 5. unmarshal -> marshal roundtrip */
        gfe x, y;
        uint8_t round[33];
        snprintf(name, sizeof name, "v%d unmarshal/marshal roundtrip", i);
        CHECK(name, g3410_unmarshal_compressed(pubA, &x, &y, c) == 0);
        {
            uint8_t xb[32], yb[32], parity;
            gfe_to_bytes_be(xb, &x, c);
            gfe_to_bytes_be(yb, &y, c);
            parity = (uint8_t)(0x02u | (yb[31] & 1u));
            round[0] = parity;
            memcpy(round + 1, xb, 32);
            CHECK(name, eq_hex(G3410_V[i].pub_a, round, 33));
        }
    }

    /* негативные случаи */
    {
        uint8_t bad[33], out[32], prv_ok[32];
        hex2bin(G3410_V[0].pub_b, bad, 33);
        hex2bin(G3410_V[0].prv_a, prv_ok, 32);
        bad[0] = 0x04; /* uncompressed — не поддерживается wire-форматом WG */
        CHECK("neg: неверный префикс отклоняется",
              g3410_unmarshal_compressed(bad, &(gfe){0}, &(gfe){0}, c) != 0);
        CHECK("neg: shared_secret отвергает плохую точку",
              g3410_shared_secret(prv_ok, bad, NULL, out, c) != 0);
    }

    /* перф: 5 вызовов shared_secret */
    {
        uint8_t prvA[32], pubB[33], out[32];
        hex2bin(G3410_V[0].prv_a, prvA, 32);
        hex2bin(G3410_V[0].pub_b, pubB, 33);
        clock_t t0 = clock();
        for (int i = 0; i < 5; i++)
            g3410_shared_secret(prvA, pubB, NULL, out, c);
        double ms = 1000.0 * (double)(clock() - t0) / CLOCKS_PER_SEC / 5.0;
        printf("[PERF] shared_secret: %.1f мс/операция (native x86)\n", ms);
    }

    printf("\n%s\n", fails == 0 ? "ВСЕ ТЕСТЫ M2b-1 ПРОЙДЕНЫ" : "ЕСТЬ ОШИБКИ");
    return fails == 0 ? 0 : 1;
}
