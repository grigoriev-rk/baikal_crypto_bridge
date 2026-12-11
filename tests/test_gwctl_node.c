/*
 * test_gwctl_node.c — нативный тест протокольного ядра gwctl на МК
 * (№ 66): периодика, диспетчер команд, правило эха seq (№ 60), политики
 * RECONFIG (зеркало gateway_emu). Выборочные кадры пишутся в argv[1]
 * для кросс-проверки золотым python-кодеком (tools_gwctl_node_cross.py).
 */
#include <stdio.h>
#include <string.h>
#include "gwctl_node.h"
#include "vectors_gwctl.h"

static int g_fail = 0;

#define CHECK(cond, msg) do { if (!(cond)) { \
    printf("  FAIL: %s (строка %d)\n", msg, __LINE__); g_fail++; } } while (0)

static uint32_t f_uptime;
static uint32_t f_rx, f_tx, f_drop, f_used;
static uint32_t f_crc = 0x11223344u;

static void f_counters(uint32_t *rx, uint32_t *tx, uint32_t *dr, uint32_t *us)
{
    *rx = f_rx;
    *tx = f_tx;
    *dr = f_drop;
    *us = f_used;
}

static uint32_t f_cfg_crc(void) { return f_crc; }
static uint32_t f_busy(void) { return 32; }          /* 3.2 % */
static uint32_t f_br(void) { return 1600; }          /* 160.0 Кбит/с */
static uint32_t f_up(void) { return f_uptime; }

static const gwctl_node_cfg_t NODE = {
    "v13-ctrl-staged", 1u, 1u, 14u,
    f_up, f_counters, f_busy, f_br, f_cfg_crc
};

static void dump(const char *path, const uint8_t *d, size_t n)
{
    FILE *f = fopen(path, "wb");
    if (f) {
        fwrite(d, 1, n, f);
        fclose(f);
    }
}

static gwctl_frame_t fr;
static int parse_ok(const uint8_t *d, size_t n)
{
    return gwctl_parse(d, n, &fr) == 0;
}

int main(int argc, char **argv)
{
    uint8_t out[600];

    /* ---------- [1] периодика: расписание 2 с / 5 с ---------- */
    printf("[1] периодика HELLO 2 c / TELEMETRY 5 c\n");
    gwctl_node_init(&NODE, 0u);
    CHECK(gwctl_node_tick(0u, out, sizeof(out)) == 0, "t=0: тишина");
    CHECK(gwctl_node_tick(1999u, out, sizeof(out)) == 0, "t=1999: тишина");
    {
        int n = gwctl_node_tick(2000u, out, sizeof(out));
        CHECK(n > 0 && parse_ok(out, (size_t)n) && fr.type == GWCTL_T_HELLO,
              "t=2000: HELLO");
    }
    {
        /* семантика узла: кадр на первом опросе ПОСЛЕ истечения периода */
        int n = gwctl_node_tick(4999u, out, sizeof(out));
        CHECK(n > 0 && parse_ok(out, (size_t)n) && fr.type == GWCTL_T_HELLO,
              "t=4999: HELLO (период истёк на 3999)");
    }
    {
        int n = gwctl_node_tick(5000u, out, sizeof(out));
        CHECK(n > 0 && parse_ok(out, (size_t)n) &&
              fr.type == GWCTL_T_TELEMETRY, "t=5000: TELEMETRY");
    }
    CHECK(gwctl_node_tick(5100u, out, sizeof(out)) == 0,
          "между периодами тишина");
    {
        int n = gwctl_node_tick(7000u, out, sizeof(out));
        CHECK(n > 0 && parse_ok(out, (size_t)n) && fr.type == GWCTL_T_HELLO,
              "t=7000: следующий HELLO");
    }
    CHECK(strstr((const char *)fr.json, "\"fw\"") != NULL &&
          strstr((const char *)fr.json, "v13-ctrl-staged") != NULL,
          "HELLO: fw");
    if (argc > 1) {
        char p[512];
        snprintf(p, sizeof(p), "%s\\node_hello.bin", argv[1]);
        dump(p, out, fr.json_len + GWCTL_HDR_SIZE);
    }

    /* ---------- [2] PING -> PONG, эхо seq ---------- */
    printf("[2] CMD_PING -> PONG (эхо seq, echo=t)\n");
    {
        uint8_t cmd[64];
        int n = gwctl_build(cmd, sizeof(cmd), GWCTL_T_CMD_PING, 1234u,
                            (const uint8_t *)"{\"t\":777}", 9);
        int rn;
        CHECK(n > 0 && parse_ok(cmd, (size_t)n), "CMD_PING собран");
        f_rx = 10;
        f_tx = 4;
        rn = gwctl_node_on_frame(&fr, out, sizeof(out));
        CHECK(rn > 0 && parse_ok(out, (size_t)rn) && fr.type == GWCTL_T_PONG,
              "ответ PONG");
        CHECK(fr.seq == 1234u, "PONG: seq == эхо 1234 (№ 60)");
        CHECK(strstr((const char *)fr.json, "\"echo\":777") != NULL,
              "PONG: echo=t");
        if (argc > 1) {
            char p[512];
            snprintf(p, sizeof(p), "%s\\node_pong.bin", argv[1]);
            dump(p, out, fr.json_len + GWCTL_HDR_SIZE);
        }
    }

    /* ---------- [3] CMD_STATUS -> STATUS ---------- */
    printf("[3] CMD_STATUS -> STATUS (ключи телеметрии)\n");
    {
        uint8_t cmd[64];
        int n = gwctl_build(cmd, sizeof(cmd), GWCTL_T_CMD_STATUS, 7u,
                            NULL, 0);
        CHECK(n > 0 && parse_ok(cmd, (size_t)n), "CMD_STATUS собран");
        {
            int rn = gwctl_node_on_frame(&fr, out, sizeof(out));
            CHECK(rn > 0 && parse_ok(out, (size_t)rn) &&
                  fr.type == GWCTL_T_STATUS && fr.seq == 7u,
                  "STATUS, seq эхо 7");
            CHECK(strstr((const char *)fr.json, "\"cfg_crc32\":"
                         "\"11223344\"") != NULL &&
                  strstr((const char *)fr.json, "\"buffer_kb\":14") != NULL,
                  "STATUS: crc/buffer");
            if (argc > 1) {
                char p[512];
                snprintf(p, sizeof(p), "%s\\node_status.bin", argv[1]);
                dump(p, out, (size_t)rn);
            }
        }
    }

    /* ---------- [4] CMD_RECONFIG: buffer_kb=8 -> ACK ok ---------- */
    printf("[4] CMD_RECONFIG buffer_kb=8 -> ACK ok, crc обновлён\n");
    {
        uint8_t cmd[128];
        int n = gwctl_build(cmd, sizeof(cmd), GWCTL_T_CMD_RECONFIG, 9u,
                            (const uint8_t *)
                            "{\"patch\":{\"board\":{\"buffer_kb\":8}}}", 39);
        CHECK(n > 0 && parse_ok(cmd, (size_t)n), "CMD_RECONFIG собран");
        {
            int rn = gwctl_node_on_frame(&fr, out, sizeof(out));
            CHECK(rn > 0 && parse_ok(out, (size_t)rn) &&
                  fr.type == GWCTL_T_ACK && fr.seq == 9u, "ACK, seq эхо 9");
            CHECK(strstr((const char *)fr.json, "\"ok\":1") != NULL &&
                  strstr((const char *)fr.json, "\"crc32\":"
                         "\"11223344\"") != NULL,
                  "ACK ok+crc32 (CRC32 от провайдера конфига)");
            CHECK(gwctl_node_buffer_kb() == 8u, "buffer_kb применился");
        }
    }

    /* ---------- [5] запрет возврата в CONFIG ---------- */
    printf("[5] RECONFIG dev_mode -> ACK deny (status 5)\n");
    {
        uint8_t cmd[128];
        int n = gwctl_build(cmd, sizeof(cmd), GWCTL_T_CMD_RECONFIG, 11u,
                            (const uint8_t *)
                            "{\"patch\":{\"board\":{\"dev_mode\":1}}}", 37);
        CHECK(n > 0 && parse_ok(cmd, (size_t)n), "cmd собран");
        {
            int rn = gwctl_node_on_frame(&fr, out, sizeof(out));
            CHECK(rn > 0 && parse_ok(out, (size_t)rn) &&
                  fr.type == GWCTL_T_ACK && fr.seq == 11u,
                  "ACK deny, seq эхо 11");
            CHECK(strstr((const char *)fr.json, "\"ok\":0") != NULL &&
                  strstr((const char *)fr.json, "\"status\":5") != NULL,
                  "deny: ok=0 status=5 (№ 60)");
            if (argc > 1) {
                char p[512];
                snprintf(p, sizeof(p), "%s\\node_ack_deny.bin", argv[1]);
                dump(p, out, (size_t)rn);
            }
        }
    }

    /* ---------- [6] чужой тип -> молчание; кратность адресов ---------- */
    printf("[6] чужой тип молчит; серия команд эхоит свои seq\n");
    {
        uint8_t cmd[64];
        uint32_t seqs[3] = {1000u, 1001u, 1002u};
        int i, n;
        n = gwctl_build(cmd, sizeof(cmd), 0x33u, 5u, NULL, 0);
        CHECK(n > 0 && parse_ok(cmd, (size_t)n) &&
              gwctl_node_on_frame(&fr, out, sizeof(out)) == 0,
              "тип 0x33 -> нет ответа");
        for (i = 0; i < 3; i++) {
            int rn;
            n = gwctl_build(cmd, sizeof(cmd), GWCTL_T_CMD_STATUS, seqs[i],
                            NULL, 0);
            parse_ok(cmd, (size_t)n);
            rn = gwctl_node_on_frame(&fr, out, sizeof(out));
            CHECK(rn > 0 && parse_ok(out, (size_t)rn) && fr.seq == seqs[i],
                  "эхо seq точное (№ 60)");
        }
    }

    printf("%s\n", g_fail ? "RESULT: FAIL" : "RESULT: PASS");
    return g_fail ? 1 : 0;
}
