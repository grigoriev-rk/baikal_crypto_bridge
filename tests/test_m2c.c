/* Веха M2c: транспорт типа 4 (counter+MGM), окно anti-replay и
 * роль ОТВЕТЧИКА хендшейка — дифференциально против эталона
 * bi-zone/ruwireguard-go (векторы vectors_m2b2.h, поле eph_b). */
#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "wg_handshake.h"
#include "wg_transport.h"
#include "vectors_m2b2.h"

static int fails = 0;

#define CHECK(name, cond) do { \
        if (cond) printf("[OK]   %s\n", name); \
        else { printf("[FAIL] %s\n", name); fails++; } \
    } while (0)

static int hex2bin(const char *h, uint8_t *out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned v;
        if (sscanf(h + 2 * i, "%2x", &v) != 1) return -1;
        out[i] = (uint8_t)v;
    }
    return 0;
}

/* ---- 1. Окно anti-replay ---- */
static void test_replay(void) {
    wg_replay_ctx r;
    wg_replay_reset(&r);
    CHECK("rp: счётчики 0,1,2 принимаются",
          wg_replay_check(&r, 0) && wg_replay_check(&r, 1) && wg_replay_check(&r, 2));
    CHECK("rp: повтор 2 отклоняется", !wg_replay_check(&r, 2));
    CHECK("rp: повтор 1 отклоняется", !wg_replay_check(&r, 1));
    CHECK("rp: 2046/2047 принимаются", wg_replay_check(&r, 2046) && wg_replay_check(&r, 2047));
    CHECK("rp: старый 1 внутри окна уже виден", !wg_replay_check(&r, 1));
    CHECK("rp: 2048 принимается (сдвиг)", wg_replay_check(&r, 2048));
    CHECK("rp: 0 стал слишком старым", !wg_replay_check(&r, 0));
    CHECK("rp: скачок 5000 переустанавливает окно", wg_replay_check(&r, 5000));
    CHECK("rp: 4999 (новый, до last) принимается", wg_replay_check(&r, 4999));
    CHECK("rp: повтор 5000 отклоняется", !wg_replay_check(&r, 5000));
    CHECK("rp: далеко-старый 2000 отклоняется", !wg_replay_check(&r, 2000));
}

/* ---- 2. Транспорт типа 4 ---- */
static void test_transport(void) {
    uint8_t send_k[32], recv_k[32];
    for (int i = 0; i < 32; i++) { send_k[i] = (uint8_t)(0x50 + i); recv_k[i] = (uint8_t)(0xA0 + i); }
    wg_keypair a, b;
    wg_tr_keypair_init(&a, send_k, recv_k, 0x11111111u, 0x22222222u);
    /* у приёмника ключи зеркальны: b.recv == a.send, b.send == a.recv */
    wg_tr_keypair_init(&b, recv_k, send_k, 0x22222222u, 0x11111111u);

    const size_t lens[] = {0, 1, 15, 16, 17, 40, 1316};
    int ok_all = 1;
    for (size_t t = 0; t < sizeof(lens) / sizeof(lens[0]) && ok_all; t++) {
        uint8_t pt[1400], pkt[1600], out[1600];
        size_t plen = lens[t], n = 0, on = 0;
        int rs, ro;
        for (size_t i = 0; i < plen; i++) pt[i] = (uint8_t)(i * 7 + t);
        if ((rs = wg_tr_seal(&a, pt, plen, pkt, sizeof(pkt), &n)) != 0) {
            printf("       [dbg] seal fail plen=%zu rc=%d\n", plen, rs);
            ok_all = 0; break;
        }
        if (n != 16 + ((plen + 15) & ~(size_t)15) + 16) {
            printf("       [dbg] size plen=%zu n=%zu\n", plen, n);
            ok_all = 0; break;
        }
        if ((ro = wg_tr_open(&b, pkt, n, out, sizeof(out), &on, NULL)) != 0) {
            printf("       [dbg] open fail plen=%zu rc=%d\n", plen, ro);
            ok_all = 0; break;
        }
        if (memcmp(out, pt, plen) != 0) {
            printf("       [dbg] content plen=%zu\n", plen);
            ok_all = 0; break;
        }
    }
    CHECK("tr: roundtrip razmerov 0..1316", ok_all);

    /* негативы на длине 40 */
    uint8_t pt[40], pkt[200], out[200];
    size_t n = 0, on = 0;
    for (int i = 0; i < 40; i++) pt[i] = (uint8_t)i;
    wg_tr_seal(&a, pt, 40, pkt, sizeof(pkt), &n);
    CHECK("tr: perviy open prinyat",
          wg_tr_open(&b, pkt, n, out, sizeof(out), &on, NULL) == 0);
    CHECK("tr: povtor paketa (tot zhe counter) otklonyaetsya oknom",
          wg_tr_open(&b, pkt, n, out, sizeof(out), &on, NULL) == -5);
    pkt[20] ^= 0x01; /* подмена шифртекста: тег проверяется ДО окна → -6 */
    CHECK("tr: подмена байта отклоняется тегом",
          wg_tr_open(&b, pkt, n, out, sizeof(out), &on, NULL) == -6);
    wg_tr_seal(&a, pt, 40, pkt, sizeof(pkt), &n);
    pkt[0] = 5u; /* чужой тип */
    CHECK("tr: неверный тип отклоняется",
          wg_tr_open(&b, pkt, n, out, sizeof(out), &on, NULL) == -3);
    wg_tr_seal(&a, pt, 40, pkt, sizeof(pkt), &n);
    pkt[5] ^= 0x01; /* чужой receiver index */
    CHECK("tr: неверный получатель отклоняется",
          wg_tr_open(&b, pkt, n, out, sizeof(out), &on, NULL) == -4);
}

/* ---- 3. Роль ответчика (дифтест с эталоном) ---- */
static void test_responder(void) {
    for (int v = 0; v < WGHS_VECTORS; v++) {
        char name[96];
        uint8_t prv_b[32], pub_a[33], eph_b[32], ts_ref[12];
        uint8_t init[182], resp_ref[125], send_a[32], recv_a[32];
        hex2bin(WGHS_V[v].prv_b, prv_b, 32);
        hex2bin(WGHS_V[v].pub_a, pub_a, 33);
        hex2bin(WGHS_V[v].eph_b, eph_b, 32);
        hex2bin(WGHS_V[v].ts, ts_ref, 12);
        hex2bin(WGHS_V[v].init, init, 182);
        hex2bin(WGHS_V[v].resp, resp_ref, 125);
        hex2bin(WGHS_V[v].send_key, send_a, 32);
        hex2bin(WGHS_V[v].recv_key, recv_a, 32);
        uint8_t idx_a_b[4], idx_b_b[4];
        hex2bin(WGHS_V[v].idx_a, idx_a_b, 4);
        hex2bin(WGHS_V[v].idx_b, idx_b_b, 4);
        uint32_t idx_a = (uint32_t)idx_a_b[0] | ((uint32_t)idx_a_b[1] << 8) |
                         ((uint32_t)idx_a_b[2] << 16) | ((uint32_t)idx_a_b[3] << 24);
        uint32_t idx_b = (uint32_t)idx_b_b[0] | ((uint32_t)idx_b_b[1] << 8) |
                         ((uint32_t)idx_b_b[2] << 16) | ((uint32_t)idx_b_b[3] << 24);

        wg_hs_ctx b;
        snprintf(name, sizeof name, "v%d resp: hs_init (B)", v);
        CHECK(name, wg_hs_init(&b, prv_b, pub_a, NULL) == 0);

        uint8_t ts_got[12];
        snprintf(name, sizeof name, "v%d resp: consume_initiation", v);
        CHECK(name, wg_hs_consume_initiation(&b, init, ts_got) == 0);

        snprintf(name, sizeof name, "v%d resp: timestamp == etalon", v);
        CHECK(name, memcmp(ts_got, ts_ref, 12) == 0);

        snprintf(name, sizeof name, "v%d resp: remote_index == idx_a", v);
        CHECK(name, b.remote_index == idx_a);

        wg_hs_set_ephemeral(&b, eph_b);
        uint8_t resp[125];
        snprintf(name, sizeof name, "v%d resp: create_response == etalon (125B)", v);
        CHECK(name, wg_hs_create_response(&b, idx_b, resp) == 0 &&
                    memcmp(resp, resp_ref, 125) == 0);

        uint8_t send_b[32], recv_b[32];
        snprintf(name, sizeof name, "v%d resp: derive send == recv A", v);
        CHECK(name, wg_hs_derive_keys(&b, send_b, recv_b) == 0 &&
                    memcmp(send_b, recv_a, 32) == 0);
        snprintf(name, sizeof name, "v%d resp: derive recv == send A", v);
        CHECK(name, memcmp(recv_b, send_a, 32) == 0);

        /* транспортная пара после хендшейка: B шлёт A, A открывает */
        wg_keypair kb, ka;
        wg_tr_keypair_init(&kb, send_b, recv_b, idx_b, idx_a);
        wg_tr_keypair_init(&ka, send_a, recv_a, idx_a, idx_b);
        const char *msg = "M2C-RESPONDER-ECHO-TEST";
        uint8_t pkt[200], out[200];
        size_t n = 0, on = 0;
        snprintf(name, sizeof name, "v%d resp: transport B->A", v);
        CHECK(name,
              wg_tr_seal(&kb, (const uint8_t *)msg, 24, pkt, sizeof(pkt), &n) == 0 &&
              wg_tr_open(&ka, pkt, n, out, sizeof(out), &on, NULL) == 0 &&
              memcmp(out, msg, 24) == 0);
    }
}

int main(void) {
    printf("=== M2c: replay / transport / responder ===\n");
    test_replay();
    test_transport();
    test_responder();
    printf("\n%s (fails: %d)\n",
           fails == 0 ? "VSE TESTY M2c PROJDENY" : "EST' OSHIBKI", fails);
    return fails == 0 ? 0 : 1;
}
