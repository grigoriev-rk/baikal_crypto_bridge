/* Веха M2b-2: дифференциальные тесты стейт-машины хендшейка
 * Noise IKpsk2-GOST (роль инициатора) против эталона bi-zone/ruwireguard-go.
 * Полный цикл: init → consume response → derive keys, бит-в-бит с эталоном.
 * Native-запуск на ПК без платы. */
#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "wg_handshake.h"
#include "vectors_m2b2.h"

static int fails = 0;

static int hex2bin(const char *h, uint8_t *out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned v;
        if (sscanf(h + 2 * i, "%2x", &v) != 1) return -1;
        out[i] = (uint8_t)v;
    }
    return 0;
}

#define CHECK(name, cond) do { \
        if (cond) printf("[OK]   %s\n", name); \
        else { printf("[FAIL] %s\n", name); fails++; } \
    } while (0)

int main(void) {
    for (int i = 0; i < WGHS_VECTORS; i++) {
        char name[72];
        uint8_t prv_a[32], pub_a[33], pub_b[33], eph_a[32], ts[12];
        uint8_t init_ref[182], resp[125], send_ref[32], recv_ref[32];
        uint8_t idxa_b[4], idxb_b[4];

        hex2bin(WGHS_V[i].prv_a, prv_a, 32);
        hex2bin(WGHS_V[i].pub_a, pub_a, 33);
        hex2bin(WGHS_V[i].pub_b, pub_b, 33);
        hex2bin(WGHS_V[i].eph_a, eph_a, 32);
        hex2bin(WGHS_V[i].ts, ts, 12);
        hex2bin(WGHS_V[i].init, init_ref, 182);
        hex2bin(WGHS_V[i].resp, resp, 125);
        hex2bin(WGHS_V[i].send_key, send_ref, 32);
        hex2bin(WGHS_V[i].recv_key, recv_ref, 32);
        hex2bin(WGHS_V[i].idx_a, idxa_b, 4);
        hex2bin(WGHS_V[i].idx_b, idxb_b, 4);
        uint32_t idx_a = (uint32_t)idxa_b[0] | ((uint32_t)idxa_b[1] << 8) |
                         ((uint32_t)idxa_b[2] << 16) | ((uint32_t)idxa_b[3] << 24);
        uint32_t idx_b = (uint32_t)idxb_b[0] | ((uint32_t)idxb_b[1] << 8) |
                         ((uint32_t)idxb_b[2] << 16) | ((uint32_t)idxb_b[3] << 24);

        wg_hs_ctx ctx;
        snprintf(name, sizeof name, "v%d hs_init (pubkey + precomputed ss)", i);
        int rc = wg_hs_init(&ctx, prv_a, pub_b, NULL);
        CHECK(name, rc == 0 && memcmp(ctx.own_static_pub, pub_a, 33) == 0);

        wg_hs_set_ephemeral(&ctx, eph_a);

        uint8_t msg[182];
        snprintf(name, sizeof name, "v%d create_initiation == эталон (182Б)", i);
        rc = wg_hs_create_initiation(&ctx, idx_a, ts, msg);
        CHECK(name, rc == 0 && memcmp(msg, init_ref, 182) == 0);

        snprintf(name, sizeof name, "v%d consume_response", i);
        CHECK(name, wg_hs_consume_response(&ctx, resp) == 0);

        snprintf(name, sizeof name, "v%d remote_index == idx_b", i);
        CHECK(name, ctx.remote_index == idx_b);

        uint8_t send_k[32], recv_k[32];
        snprintf(name, sizeof name, "v%d derive_keys send", i);
        CHECK(name, wg_hs_derive_keys(&ctx, send_k, recv_k) == 0 &&
                    memcmp(send_k, send_ref, 32) == 0);

        snprintf(name, sizeof name, "v%d derive_keys recv", i);
        CHECK(name, memcmp(recv_k, recv_ref, 32) == 0);

        snprintf(name, sizeof name, "v%d state сброшен в IDLE", i);
        CHECK(name, ctx.state == WG_HS_IDLE);

        /* негатив: подмена одного байта в Eph поля ответа → отказ */
        uint8_t bad[125];
        memcpy(bad, resp, 125);
        bad[20] ^= 0x01;
        wg_hs_ctx ctx2;
        wg_hs_init(&ctx2, prv_a, pub_b, NULL);
        wg_hs_set_ephemeral(&ctx2, eph_a);
        uint8_t msg2[182];
        wg_hs_create_initiation(&ctx2, idx_a, ts, msg2);
        snprintf(name, sizeof name, "v%d негатив: подмена Eph в response", i);
        CHECK(name, wg_hs_consume_response(&ctx2, bad) != 0);

        /* негатив: подмена MAC1 (MAC1 = [61:93) ответа) */
        memcpy(bad, resp, 125);
        bad[70] ^= 0x01;
        wg_hs_init(&ctx2, prv_a, pub_b, NULL);
        wg_hs_set_ephemeral(&ctx2, eph_a);
        wg_hs_create_initiation(&ctx2, idx_a, ts, msg2);
        snprintf(name, sizeof name, "v%d негатив: подмена MAC1", i);
        CHECK(name, wg_hs_consume_response(&ctx2, bad) != 0);
    }

    printf("\n%s\n", fails == 0 ? "ВСЕ ТЕСТЫ M2b-2 ПРОЙДЕНЫ" : "ЕСТЬ ОШИБКИ");
    return fails == 0 ? 0 : 1;
}
