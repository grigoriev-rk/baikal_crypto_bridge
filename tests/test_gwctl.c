/*
 * test_gwctl.c — нативный кросс-тест C-реализации gwctl (№ 62).
 * PY->C: векторы vectors_gwctl.h (золотой server/gwctl.py) — вердикты
 * и поля; C->PY: кадры, собранные gwctl_build + JSON-билдером, пишутся
 * в каталог argv[1] и сверяются server/tools_gwctl_cross.py.
 */
#include <stdio.h>
#include <string.h>
#include "gwctl.h"
#include "vectors_gwctl.h"

static int g_fail = 0;

#define CHECK(cond, msg) do { if (!(cond)) { \
    printf("  FAIL: %s (строка %d)\n", msg, __LINE__); g_fail++; } } while (0)

static void dump(const char *path, const uint8_t *d, size_t n)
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

static int run_table(const gwctl_vec_t *t, int n)
{
    int i;
    gwctl_frame_t fr;
    for (i = 0; i < n; i++) {
        int rc = gwctl_parse(t[i].d, t[i].n, &fr);
        int got_valid = (rc != 0);
        if (got_valid != t[i].valid) {
            printf("  FAIL: вектор #%d: битый c=%d py=%d\n",
                   i, got_valid, t[i].valid);
            return -1;
        }
        if (!got_valid && (fr.type != t[i].type ||
                           fr.seq != t[i].seq ||
                           fr.json_len != t[i].json_len)) {
            printf("  FAIL: вектор #%d: поля не совпали\n", i);
            return -1;
        }
    }
    return 0;
}

int main(int argc, char **argv)
{
    /* ---------- [1] PY->C: вердикты + поля целевых векторов ---------- */
    printf("[1] векторы: %u, вердикты/поля == золотому кодеку\n",
           (unsigned)VEC_GWCTL_N);
    if (run_table(VEC_GWCTL, (int)VEC_GWCTL_N)) {
        g_fail++;
    } else {
        printf("    все %u совпали\n", (unsigned)VEC_GWCTL_N);
    }

    /* ---------- [2] фузз-таблица ---------- */
    printf("[2] фузз: %u кадров, вердикты == золотому кодеку\n",
           (unsigned)FUZZ_GWCTL_N);
    if (run_table(FUZZ_GWCTL, (int)FUZZ_GWCTL_N)) {
        g_fail++;
    } else {
        printf("    все %u совпали\n", (unsigned)FUZZ_GWCTL_N);
    }

    /* ---------- [3] пустой кадр: build == python-вектору побайтово ---- */
    printf("[3] build пустого кадра == вектору EMPTY (побайтово)\n");
    {
        uint8_t buf[32];
        int n = gwctl_build(buf, sizeof(buf), GWCTL_T_CMD_STATUS, 99u,
                            NULL, 0);
        CHECK(n > 0 && (size_t)n == VEC_GWCTL[10].n &&
              memcmp(buf, VEC_GWCTL[10].d, (size_t)n) == 0,
              "побайтовое совпадение с EMPTY");
    }

    /* ---------- [4] JSON-билдер: сборка кадров C->PY в файлы ---------- */
    printf("[4] JSON-билдер -> кадры для tools_gwctl_cross.py\n");
    {
        const char *dir = (argc > 1) ? argv[1] : ".";
        char path[512];
        uint8_t json[256], frame[512];
        gwctl_json_t j;
        int jn, fn;

        gwctl_json_begin(&j, json, sizeof(json));
        gwctl_json_add_str(&j, "fw", "gw-emul");
        gwctl_json_add_str(&j, "cfg_crc32", "1a2b3c4d");
        gwctl_json_add_int(&j, "uptime_s", 12);
        gwctl_json_add_int(&j, "dev_mode", 1);
        jn = gwctl_json_end(&j);
        CHECK(jn > 0, "HELLO json");
        fn = gwctl_build(frame, sizeof(frame), GWCTL_T_HELLO, 7u,
                         json, (size_t)jn);
        CHECK(fn > 0, "HELLO build");
        snprintf(path, sizeof(path), "%s\\c_out_gwctl_hello.bin", dir);
        dump(path, frame, (size_t)fn);

        gwctl_json_begin(&j, json, sizeof(json));
        gwctl_json_add_int(&j, "rx", 152);
        gwctl_json_add_int(&j, "tx", 152);
        gwctl_json_add_int(&j, "drop", 0);
        gwctl_json_add_int(&j, "buffer_kb", 14);
        jn = gwctl_json_end(&j);
        CHECK(jn > 0, "TELEMETRY json");
        fn = gwctl_build(frame, sizeof(frame), GWCTL_T_TELEMETRY, 8u,
                         json, (size_t)jn);
        CHECK(fn > 0, "TELEMETRY build");
        snprintf(path, sizeof(path), "%s\\c_out_gwctl_telemetry.bin", dir);
        dump(path, frame, (size_t)fn);

        gwctl_json_begin(&j, json, sizeof(json));
        gwctl_json_add_int(&j, "t", 1690000000);
        jn = gwctl_json_end(&j);
        CHECK(jn > 0, "CMD_PING json");
        fn = gwctl_build(frame, sizeof(frame), GWCTL_T_CMD_PING, 1u,
                         json, (size_t)jn);
        CHECK(fn > 0, "CMD_PING build");
        snprintf(path, sizeof(path), "%s\\c_out_gwctl_cmd_ping.bin", dir);
        dump(path, frame, (size_t)fn);

        gwctl_json_begin(&j, json, sizeof(json));
        gwctl_json_add_int(&j, "echo", 1690000000);
        jn = gwctl_json_end(&j);
        CHECK(jn > 0, "PONG json");
        /* правило № 60: seq ответа = ЭХО seq команды (1) */
        fn = gwctl_build(frame, sizeof(frame), GWCTL_T_PONG, 1u,
                         json, (size_t)jn);
        CHECK(fn > 0, "PONG build");
        snprintf(path, sizeof(path), "%s\\c_out_gwctl_pong.bin", dir);
        dump(path, frame, (size_t)fn);

        gwctl_json_begin(&j, json, sizeof(json));
        gwctl_json_add_int(&j, "rx", 10);
        gwctl_json_add_int(&j, "tx", 5);
        gwctl_json_add_int(&j, "buffer_kb", 8);
        gwctl_json_add_str(&j, "cfg_crc32", "deadbeef");
        jn = gwctl_json_end(&j);
        CHECK(jn > 0, "STATUS json");
        fn = gwctl_build(frame, sizeof(frame), GWCTL_T_STATUS, 2u,
                         json, (size_t)jn);
        CHECK(fn > 0, "STATUS build");
        snprintf(path, sizeof(path), "%s\\c_out_gwctl_status.bin", dir);
        dump(path, frame, (size_t)fn);
    }

    /* ---------- [5] парность: всё собранное парсится назад ------------ */
    printf("[5] собранные кадры парсятся и несут свои type/seq\n");
    /* проверяется и здесь, и золотым кодеком в tools_gwctl_cross.py */
    {
        gwctl_frame_t fr;
        uint8_t buf[64];
        int n = gwctl_build(buf, sizeof(buf), GWCTL_T_CMD_PING, 42u,
                            (const uint8_t *)"{}", 2);
        CHECK(n == (int)(GWCTL_HDR_SIZE + 2), "build length");
        CHECK(gwctl_parse(buf, (size_t)n, &fr) == 0 && fr.type ==
              GWCTL_T_CMD_PING && fr.seq == 42u && fr.json_len == 2,
              "parse-back");

        /* отрицательные сборки */
        CHECK(gwctl_build(buf, sizeof(buf), GWCTL_T_HELLO, 1u, NULL,
                          GWCTL_MAX_JSON + 1u) < 0, "слишком большой json");
        CHECK(gwctl_build(buf, 4, GWCTL_T_HELLO, 1u, NULL, 0) < 0,
              "маленький cap");
    }

    printf("%s\n", g_fail ? "RESULT: FAIL" : "RESULT: PASS");
    return g_fail ? 1 : 0;
}
