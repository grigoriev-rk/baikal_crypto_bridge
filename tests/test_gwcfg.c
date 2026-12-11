/*
 * test_gwcfg.c — нативный тест C-кодека конфиг-канала (№ 58).
 *
 * PY→C: векторы из vectors_gwcfg.h (золотой python-кодек gwcfg_pb.py) —
 * значения и статусы; C→PY: энкодер пишет бинарники в каталог argv[1],
 * их побайтово сверяет server/tools_gwcfg_cross.py. Плюс фузз-таблица
 * статусов и внутренний roundtrip.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gwcfg.h"
#include "vectors_gwcfg.h"

static int g_fail = 0;

#define CHECK(cond, msg) do { if (!(cond)) { \
    printf("  FAIL: %s (строка %d)\n", msg, __LINE__); g_fail++; } } while (0)

static void dump_hex(const char *path, const uint8_t *d, size_t n)
{
    FILE *f = fopen(path, "wb");
    if (!f) {
        printf("  FAIL: не открыть %s\n", path);
        g_fail++;
        return;
    }
    fwrite(d, 1, n, f);
    fclose(f);
}

int main(int argc, char **argv)
{
    gwcfg_cfg_t c;
    uint8_t buf[GWCFG_MAX_PAYLOAD + 8];
    int rc, i;

    /* ---------- [1] PY->C: значения полного вектора ---------- */
    printf("[1] decode VEC_CFG_FULL: значения полей\n");
    rc = gwcfg_decode_config(VEC_CFG_FULL, sizeof(VEC_CFG_FULL), &c);
    CHECK(rc == GWCFG_OK, "статус OK");
    CHECK(c.version == 1, "version");
    CHECK(c.src_udp_port == VEC_CFG_FULL_SRC_PORT, "src_udp_port");
    CHECK(c.src_mac_len == 6 &&
          memcmp(c.src_mac, VEC_CFG_FULL_SRC_MAC, 6) == 0, "src_mac");
    CHECK(strcmp(c.src_ip, VEC_CFG_FULL_SRC_IP) == 0, "src_ip");
    CHECK(strcmp(c.eth1_ip, VEC_CFG_FULL_ETH1) == 0, "eth1");
    CHECK(strcmp(c.eth2_ip, VEC_CFG_FULL_ETH2) == 0, "eth2");
    CHECK(strcmp(c.mask_ip, VEC_CFG_FULL_MASK) == 0, "mask");
    CHECK(strcmp(c.srv_ip, VEC_CFG_FULL_SRV_IP) == 0, "srv_ip");
    CHECK(c.srv_data_port == VEC_CFG_FULL_SRV_DATA, "srv_data_port");
    CHECK(c.srv_wg_port == VEC_CFG_FULL_SRV_WG, "srv_wg_port");
    CHECK(c.srv_key_len == 32 && c.srv_wg_pub_key[0] == 0xAB &&
          c.srv_wg_pub_key[31] == 0xAB, "srv_wg_pub_key");
    CHECK(c.flow_mtu == VEC_CFG_FULL_MTU, "mtu");
    CHECK(c.flow_pps_limit == VEC_CFG_FULL_PPS, "pps");
    CHECK(c.passthrough_enabled == VEC_CFG_FULL_PASSTHROUGH &&
          c.dev_mode == VEC_CFG_FULL_DEV, "mode flags");

    /* ---------- [2] PY->C: NOPPS/STRICT/MIN/краевые ---------- */
    printf("[2] decode NOPPS/STRICT/MIN/EDGE\n");
    rc = gwcfg_decode_config(VEC_CFG_NOPPS, sizeof(VEC_CFG_NOPPS), &c);
    CHECK(rc == GWCFG_OK, "NOPPS OK");
    CHECK(c.src_mac_len == 0 && c.srv_key_len == 0, "NOPPS: нет mac/ключа");
    CHECK(c.flow_pps_limit == VEC_CFG_NOPPS_PPS, "NOPPS pps=0");
    CHECK(c.flow_mtu == VEC_CFG_NOPPS_MTU, "NOPPS mtu");
    CHECK(c.passthrough_enabled == VEC_CFG_NOPPS_PASSTHROUGH &&
          c.dev_mode == VEC_CFG_NOPPS_DEV, "NOPPS flags");
    rc = gwcfg_decode_config(VEC_CFG_STRICT, sizeof(VEC_CFG_STRICT), &c);
    CHECK(rc == GWCFG_OK, "STRICT OK");
    CHECK(c.passthrough_enabled == VEC_CFG_STRICT_PASSTHROUGH &&
          c.dev_mode == VEC_CFG_STRICT_DEV,
          "STRICT: пустой mode = false/false (ловушка proto3)");
    rc = gwcfg_decode_config(VEC_CFG_MIN, sizeof(VEC_CFG_MIN), &c);
    CHECK(rc == GWCFG_OK && c.version == 1 &&
          c.passthrough_enabled == 0 && c.dev_mode == 0, "MIN");
    rc = gwcfg_decode_config(VEC_CFG_REPEATED, sizeof(VEC_CFG_REPEATED), &c);
    CHECK(rc == GWCFG_OK &&
          c.src_udp_port == VEC_CFG_REPEATED_SRC_PORT, "REPEATED last wins");
    rc = gwcfg_decode_config(VEC_CFG_EMPTY_MODE,
                             sizeof(VEC_CFG_EMPTY_MODE), &c);
    CHECK(rc == GWCFG_OK && c.dev_mode == 0 &&
          c.passthrough_enabled == 0, "EMPTY_MODE (LEN 0)");

    /* ---------- [3] PY->C: статусы ошибок ---------- */
    printf("[3] статусы ошибок (версия/формат)\n");
    CHECK(gwcfg_decode_config(VEC_CFG_BAD_VERSION,
                              sizeof(VEC_CFG_BAD_VERSION), &c)
          == GWCFG_BAD_VERSION, "версия 2 -> 1");
    CHECK(gwcfg_decode_config(VEC_CFG_TRUNCATED,
                              sizeof(VEC_CFG_TRUNCATED), &c)
          == GWCFG_BAD_FORMAT, "усечение -> 2");
    CHECK(gwcfg_decode_config(VEC_CFG_UNKNOWN_FIELD,
                              sizeof(VEC_CFG_UNKNOWN_FIELD), &c)
          == GWCFG_BAD_FORMAT, "неизвестное поле -> 2");
    CHECK(gwcfg_decode_config(VEC_CFG_WIRETYPE3,
                              sizeof(VEC_CFG_WIRETYPE3), &c)
          == GWCFG_BAD_FORMAT, "wire type 3 -> 2");
    CHECK(gwcfg_decode_config(VEC_CFG_FIELD0, sizeof(VEC_CFG_FIELD0), &c)
          == GWCFG_BAD_FORMAT, "поле 0 -> 2");
    CHECK(gwcfg_decode_config(NULL, 0, &c) == GWCFG_BAD_VERSION,
          "пустой кадр -> 1 (версия отсутствует)");

    /* ---------- [4] фузз-таблица статусов (PY->C) ---------- */
    printf("[4] фузз-таблица: %u кадров, статусы == золотому кодеку\n",
          (unsigned)VEC_FUZZ_N);
    for (i = 0; i < (int)VEC_FUZZ_N; i++) {
        int st = gwcfg_decode_config(VEC_FUZZ[i].d, VEC_FUZZ[i].n, &c);
        if (st != (int)VEC_FUZZ[i].status) {
            printf("  FAIL: фузз #%d: c=%d py=%u\n", i, st,
                   VEC_FUZZ[i].status);
            g_fail++;
            break;
        }
    }
    if (g_fail == 0)
        printf("    все %u совпали\n", (unsigned)VEC_FUZZ_N);

    /* ---------- [5] C->PY: энкодеры пишут файлы для кросс-сверки ---------- */
    printf("[5] encode -> файлы для tools_gwcfg_cross.py\n");
    {
        const char *dir = (argc > 1) ? argv[1] : ".";
        char path[512];
        gwcfg_cfg_t e;
        const uint8_t fp[8] = {1, 2, 3, 4, 5, 6, 7, 8};
        uint8_t pub[32];
        memset(pub, 0xAB, sizeof(pub));

        memset(&e, 0, sizeof(e));
        e.version = 1;
        strcpy(e.src_ip, "10.50.1.100");
        e.src_udp_port = 70000;
        memcpy(e.src_mac, VEC_CFG_FULL_SRC_MAC, 6);
        e.src_mac_len = 6;
        strcpy(e.eth1_ip, "10.50.1.10");
        strcpy(e.eth2_ip, "10.50.2.10");
        strcpy(e.mask_ip, "255.255.0.0");
        strcpy(e.srv_ip, "192.168.7.3");
        e.srv_data_port = 5010;
        e.srv_wg_port = 51820;
        memset(e.srv_wg_pub_key, 0xAB, 32);
        e.srv_key_len = 32;
        e.flow_mtu = 1500;
        e.flow_pps_limit = 300;
        e.passthrough_enabled = 1;
        e.dev_mode = 1;
        rc = gwcfg_encode_config(buf, sizeof(buf), &e);
        CHECK(rc > 0, "encode FULL");
        snprintf(path, sizeof(path), "%s\\c_out_config_full.bin", dir);
        dump_hex(path, buf, (size_t)rc);

        e.src_mac_len = 0;
        e.srv_key_len = 0;
        strcpy(e.src_ip, "172.16.4.9");
        e.src_udp_port = 1;
        strcpy(e.eth1_ip, "172.16.4.1");
        strcpy(e.eth2_ip, "172.16.4.2");
        strcpy(e.mask_ip, "255.255.255.0");
        strcpy(e.srv_ip, "8.8.4.4");
        e.srv_data_port = 65535;
        e.srv_wg_port = 12345;
        e.flow_mtu = 576;
        e.flow_pps_limit = 0;
        e.passthrough_enabled = 0;
        e.dev_mode = 1;
        rc = gwcfg_encode_config(buf, sizeof(buf), &e);
        CHECK(rc > 0, "encode NOPPS");
        snprintf(path, sizeof(path), "%s\\c_out_config_nopps.bin", dir);
        dump_hex(path, buf, (size_t)rc);

        rc = gwcfg_encode_response(buf, sizeof(buf), GWCFG_OK, pub, sizeof(pub),
                                   fp, 0x11223344u, "emu-gwcfg-stage4");
        CHECK(rc > 0, "encode response");
        snprintf(path, sizeof(path), "%s\\c_out_response.bin", dir);
        dump_hex(path, buf, (size_t)rc);
    }

    /* ---------- [6] кадр: build/feed (побайтово и одним куском) ---------- */
    printf("[6] кадр: build + feed побайтово/одним куском/BADCRC\n");
    {
        gwcfg_frame_t fr;
        const uint8_t *pay;
        size_t plen = 0;
        int r = GWCFG_FRAME_MORE;
        rc = gwcfg_frame_build(buf, sizeof(buf), VEC_CFG_FULL,
                               sizeof(VEC_CFG_FULL));
        CHECK(rc == (int)(sizeof(VEC_CFG_FULL) + 8), "build length");
        CHECK(memcmp(buf, VEC_FRAME_OK, (size_t)rc) == 0,
              "build == python frame");

        gwcfg_frame_init(&fr);
        for (i = 0; i < rc; i++) {
            r = gwcfg_frame_feed(&fr, buf + i, 1, &pay, &plen);
            if (i < rc - 1)
                CHECK(r == GWCFG_FRAME_MORE, "feed: промежуточно MORE");
        }
        CHECK(r == GWCFG_FRAME_DONE && plen == VEC_FRAME_PAYLOAD_LEN &&
              memcmp(pay, VEC_CFG_FULL, plen) == 0, "feed побайтово");

        gwcfg_frame_init(&fr);
        r = gwcfg_frame_feed(&fr, buf, (size_t)rc, &pay, &plen);
        CHECK(r == GWCFG_FRAME_DONE && plen == VEC_FRAME_PAYLOAD_LEN,
              "feed одним куском");

        gwcfg_frame_init(&fr);
        r = gwcfg_frame_feed(&fr, VEC_FRAME_BADCRC,
                             sizeof(VEC_FRAME_BADCRC), &pay, &plen);
        CHECK(r == GWCFG_FRAME_BAD, "BADCRC -> BAD");
    }

    /* ---------- [7] внутренний roundtrip 20000 случайных конфигов ---------- */
    printf("[7] внутренний roundtrip: 20000 случайных структур\n");
    {
        uint32_t st = 0x12345678u;
        int round;
        for (round = 0; round < 20000; round++) {
            gwcfg_cfg_t a, b;
            uint8_t tmp[GWCFG_MAX_PAYLOAD + 8];
            int n;
            st = st * 1664525u + 1013904223u;
            memset(&a, 0, sizeof(a));
            a.version = 1;
            a.src_udp_port = st % 70000u;
            a.src_mac_len = (uint8_t)(st % 7u);
            for (i = 0; i < a.src_mac_len; i++)
                a.src_mac[i] = (uint8_t)(st >> i);
            sprintf(a.src_ip, "%u.%u.%u.%u", (st >> 4) % 256u,
                    (st >> 9) % 256u, (st >> 14) % 256u, (st >> 19) % 256u);
            strcpy(a.eth1_ip, "10.50.1.10");
            strcpy(a.eth2_ip, "10.50.2.10");
            strcpy(a.mask_ip, "255.255.0.0");
            strcpy(a.srv_ip, "127.0.0.1");
            a.srv_data_port = st % 65536u;
            a.srv_wg_port = (st >> 8) % 65536u;
            a.srv_key_len = (uint8_t)(st % 34u);   /* № 70: до 33 включительно */
            for (i = 0; i < a.srv_key_len; i++)
                a.srv_wg_pub_key[i] = (uint8_t)(st * (uint32_t)(i + 3));
            a.flow_mtu = st % 2000u;
            a.flow_pps_limit = (st >> 3) % 1000u;
            a.passthrough_enabled = (uint8_t)((st >> 5) & 1u);
            a.dev_mode = (uint8_t)((st >> 6) & 1u);
            n = gwcfg_encode_config(tmp, sizeof(tmp), &a);
            CHECK(n > 0, "roundtrip encode");
            if (n <= 0)
                break;
            CHECK(gwcfg_decode_config(tmp, (size_t)n, &b) == GWCFG_OK,
                  "roundtrip decode");
            CHECK(b.src_udp_port == a.src_udp_port &&
                  b.src_mac_len == a.src_mac_len &&
                  memcmp(b.src_mac, a.src_mac, 6) == 0 &&
                  strcmp(b.src_ip, a.src_ip) == 0 &&
                  b.srv_data_port == a.srv_data_port &&
                  b.srv_wg_port == a.srv_wg_port &&
                  b.srv_key_len == a.srv_key_len &&
                  b.flow_mtu == a.flow_mtu &&
                  b.flow_pps_limit == a.flow_pps_limit &&
                  b.passthrough_enabled == a.passthrough_enabled &&
                  b.dev_mode == a.dev_mode, "roundtrip values");
            if (g_fail)
                break;
        }
        if (g_fail == 0)
            printf("    20000/20000 ok\n");
    }

    printf("%s\n", g_fail ? "RESULT: FAIL" : "RESULT: PASS");
    return g_fail ? 1 : 0;
}

