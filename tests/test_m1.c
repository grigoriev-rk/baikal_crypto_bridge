/*
 * test_m1.c — веха M1 Этапа 3: Кузнечик + MGM (см. docs/gost_wireguard_research.md, разд. 11).
 *
 * Тест A: «Кузнечик» — тест-вектор приложения А ГОСТ Р 34.12-2015
 *         (ключ/PT/CT + все 10 раундовых ключей).
 * Тест B: MGM (ГОСТ Р 34.13-2018, Кузнечик) — тест-вектор bi-zone/ruwireguard-go
 *         crypto/mgm/mgm_test.go TestVector (норматив совместимости с Ru-WireGuard).
 * Тест C: mgm_open — восстановление PT и отказ при подмене любого байта CT/тега/AAD.
 * Тест D: производительность на трактовом payload 1316 Б (оценка для Этапа 3).
 *
 * Запуск: make (в папке tests). Компилятор — нативный gcc из baikal_tools (без платы).
 */
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "kuznyechik.h"
#include "mgm.h"

static int g_fail = 0;

static void check(int cond, const char *name)
{
    printf("[%s] %s\n", cond ? "OK  " : "FAIL", name);
    if (!cond) {
        g_fail++;
    }
}

static void hex2bin(const char *hex, uint8_t *out, size_t bytes)
{
    size_t i;
    for (i = 0; i < bytes; i++) {
        unsigned v = 0;
        sscanf(hex + 2 * i, "%2x", &v);
        out[i] = (uint8_t)v;
    }
}

static const char *HEX_KEY =
    "8899aabbccddeeff0011223344556677fedcba98765432100123456789abcdef";
static const char *HEX_PT1 =
    "1122334455667700ffeeddccbbaa9988";
static const char *HEX_CT1 =
    "7f679d90bebc24305a468d42b9d4edcd";
/* Раундовые ключи из приложения А ГОСТ Р 34.12-2015 (= TestRoundKeys эталона). */
static const char *HEX_RK[10] = {
    "8899aabbccddeeff0011223344556677",
    "fedcba98765432100123456789abcdef",
    "db31485315694343228d6aef8cc78c44",
    "3d4553d8e9cfec6815ebadc40a9ffd04",
    "57646468c44a5e28d3e59246f429f1ac",
    "bd079435165c6432b532e82834da581b",
    "51e640757e8745de705727265a0098b1",
    "5a7925017b9fdd3ed72a91a22286f984",
    "bb44e25378c73123a5f32f73cdb6e517",
    "72e9dd7416bcf45b755dbaa88e4a4043"
};

/* MGM-вектор (mgm_test.go TestVector): nonce = первые 16 Б plaintext'а. */
static const char *HEX_MGM_PT =
    "1122334455667700ffeeddccbbaa9988"
    "00112233445566778899aabbcceeff0a"
    "112233445566778899aabbcceeff0a00"
    "2233445566778899aabbcceeff0a0011"
    "aabbcc";                                   /* 67 байт */
static const char *HEX_MGM_CT =
    "a9757b8147956e9055b8a33de89f42fc"
    "8075d2212bf9fd5bd3f7069aadc16b39"
    "497ab15915a6ba85936b5d0ea9f6851c"
    "c60c14d4d3f883d0ab94420695c76deb"
    "2c7552";                                   /* 67 байт */
static const char *HEX_MGM_TAG =
    "cf5d656f40c34f5c46e8bb0e29fcdb4c";         /* 16 байт */
static const char *HEX_MGM_AD =
    "02020202020202020101010101010101"
    "04040404040404040303030303030303"
    "ea0505050505050505";                       /* 41 байт */

#define MGM_PT_LEN 67u
#define MGM_AD_LEN 41u

static void test_kuznyechik(void)
{
    uint8_t key[32], pt[16], ct[16], out[16];
    kuznyechik_ctx ctx;
    int i, ok = 1;

    hex2bin(HEX_KEY, key, 32);
    hex2bin(HEX_PT1, pt, 16);
    hex2bin(HEX_CT1, ct, 16);

    kuznyechik_init(&ctx, key);
    for (i = 0; i < 10; i++) {
        uint8_t rk[16];
        hex2bin(HEX_RK[i], rk, 16);
        if (memcmp(ctx.ks[i], rk, 16) != 0) {
            ok = 0;
        }
    }
    check(ok, "Kuznyechik: раундовые ключи K1..K10 (ГОСТ Р 34.12-2015, прил. А)");

    kuznyechik_encrypt_block(&ctx, out, pt);
    check(memcmp(out, ct, 16) == 0, "Kuznyechik: зашифрование PT->CT");
    kuznyechik_decrypt_block(&ctx, out, ct);
    check(memcmp(out, pt, 16) == 0, "Kuznyechik: расшифрование CT->PT");
}

static void test_mgm_vector(void)
{
    uint8_t key[32], ad[41], pt[67], ct_ref[67], tag_ref[16];
    uint8_t sealed[67 + 16], opened[67];
    mgm_ctx mgm;

    hex2bin(HEX_KEY, key, 32);
    hex2bin(HEX_MGM_AD, ad, MGM_AD_LEN);
    hex2bin(HEX_MGM_PT, pt, MGM_PT_LEN);
    hex2bin(HEX_MGM_CT, ct_ref, MGM_PT_LEN);
    hex2bin(HEX_MGM_TAG, tag_ref, 16);

    mgm_init(&mgm, key);
    mgm_seal(&mgm, sealed, pt /* nonce = PT[0:16] */, pt, MGM_PT_LEN, ad, MGM_AD_LEN);

    check(memcmp(sealed, ct_ref, MGM_PT_LEN) == 0, "MGM: шифртекст (ruwireguard-go TestVector)");
    check(memcmp(sealed + MGM_PT_LEN, tag_ref, 16) == 0, "MGM: тег имитовставки");

    check(mgm_open(&mgm, opened, pt, sealed, MGM_PT_LEN + 16, ad, MGM_AD_LEN) == 0
          && memcmp(opened, pt, MGM_PT_LEN) == 0,
          "MGM: open восстанавливает plaintext");
}

static void test_mgm_tamper(void)
{
    uint8_t key[32], ad[41], pt[67], sealed[67 + 16], opened[67];
    mgm_ctx mgm;
    int i, all_reject = 1;

    hex2bin(HEX_KEY, key, 32);
    hex2bin(HEX_MGM_AD, ad, MGM_AD_LEN);
    hex2bin(HEX_MGM_PT, pt, MGM_PT_LEN);

    mgm_init(&mgm, key);
    mgm_seal(&mgm, sealed, pt, pt, MGM_PT_LEN, ad, MGM_AD_LEN);

    /* Подмена каждого байта CT и тега должна отклоняться. */
    for (i = 0; i < (int)(MGM_PT_LEN + 16); i++) {
        uint8_t bad[67 + 16];
        memcpy(bad, sealed, sizeof(bad));
        bad[i] ^= 0x01;
        if (mgm_open(&mgm, opened, pt, bad, sizeof(bad), ad, MGM_AD_LEN) == 0) {
            all_reject = 0;
        }
    }
    /* Подмена AAD тоже. */
    {
        uint8_t bad_ad[41];
        memcpy(bad_ad, ad, MGM_AD_LEN);
        bad_ad[0] ^= 0x80;
        if (mgm_open(&mgm, opened, pt, sealed, sizeof(sealed), bad_ad, MGM_AD_LEN) == 0) {
            all_reject = 0;
        }
    }
    check(all_reject, "MGM: все подмены (CT/тег/AAD) отклоняются");
}

static void test_perf(void)
{
    /* Трактовый payload: MPEG-TS-датаграмма 1316 Б (см. stream_camera.py). */
    enum { PAYLOAD = 1316, ITER = 2000 };
    uint8_t key[32], nonce[16], ad[12];
    uint8_t in[PAYLOAD], out[PAYLOAD + 16], back[PAYLOAD];
    mgm_ctx mgm;
    clock_t t0, t1;
    double secs, mbit;
    int i, bad = 0;

    hex2bin(HEX_KEY, key, 32);
    memset(nonce, 0xAB, sizeof(nonce));
    memcpy(ad, "\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00", 12);
    for (i = 0; i < PAYLOAD; i++) {
        in[i] = (uint8_t)(i * 7 + 3);
    }

    mgm_init(&mgm, key);
    t0 = clock();
    for (i = 0; i < ITER; i++) {
        nonce[15] = (uint8_t)i;      /* уникальный nonce на пакет (модель) */
        mgm_seal(&mgm, out, nonce, in, PAYLOAD, ad, sizeof(ad));
    }
    t1 = clock();
    secs = (double)(t1 - t0) / CLOCKS_PER_SEC;
    mbit = (double)ITER * PAYLOAD * 8.0 / secs / 1e6;

    /* корректность на последнем пакете */
    if (mgm_open(&mgm, back, nonce, out, PAYLOAD + 16, ad, sizeof(ad)) != 0
        || memcmp(back, in, PAYLOAD) != 0) {
        bad = 1;
    }
    printf("[INFO] MGM seal: %d пакетов x %d Б за %.3f c -> %.1f Мбит/с (1 ядро, -O2)%s\n",
           ITER, PAYLOAD, secs, mbit, bad ? " [ОТКРЫТИЕ НЕ СОШЛОСЬ]" : "");
    if (bad) {
        g_fail++;
    }
}

int main(void)
{
    printf("=== M1: Kuznyechik + MGM (ГОСТ Р 34.12-2015 / 34.13-2018) ===\n");
    test_kuznyechik();
    test_mgm_vector();
    test_mgm_tamper();
    test_perf();
    printf("=== %s (отказов: %d) ===\n", g_fail ? "ЕСТЬ ОТКАЗЫ" : "ВСЕ ТЕСТЫ ПРОЙДЕНЫ", g_fail);
    return g_fail ? 1 : 0;
}
