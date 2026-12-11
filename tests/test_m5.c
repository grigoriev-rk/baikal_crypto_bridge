/* Веха M5: LS-таблицы Кузнечика — эквивалентность, MGM-регрессия, бенчмарк. */
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <time.h>

#include "kuznyechik.h"
#include "kuznyechik_ls.h"
#include "mgm.h"

static int fails = 0;
#define BN 100000
static uint8_t buf[BN * 16], out1[BN * 16], out2[BN * 16];
#define CHECK(name, cond) do { \
        if (cond) printf("[OK]   %s\n", name); \
        else { printf("[FAIL] %s\n", name); fails++; } \
    } while (0)

/* Детерминированный ГПСЧ для тестовых данных. */
static uint32_t rng_state = 0x12345678u;
static uint32_t rng(void)
{
    rng_state ^= rng_state << 13; rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

int main(void)
{
    const uint8_t key_m1[32] = {
        0x88,0x99,0xaa,0xbb,0xcc,0xdd,0xee,0xff,0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77,
        0xfe,0xdc,0xba,0x98,0x76,0x54,0x32,0x10,0x01,0x23,0x45,0x67,0x89,0xab,0xcd,0xef
    };
    kuznyechik_ctx ctx;
    int i, ok;
    clock_t t0, t1;
    double sec_bit, sec_ls;
    const int N = BN;

    kuznyechik_init(&ctx, key_m1);
    kuznyechik_tables_init();
    CHECK("таблицы сгенерированы", kuznyechik_tables_ready());
    kuznyechik_tables_init(); /* идемпотентность */
    CHECK("повторный init идемпотентен", kuznyechik_tables_ready());

    /* 1) побайтовая эквивалентность encrypt на 512 случайных блоках */
    ok = 1;
    for (i = 0; i < 512; i++) {
        uint8_t pt[16], a[16], b[16];
        int j;
        for (j = 0; j < 16; j++) pt[j] = (uint8_t)rng();
        kuznyechik_encrypt_block(&ctx, a, pt);
        kuznyechik_encrypt_block_ls(&ctx, b, pt);
        if (memcmp(a, b, 16) != 0) { ok = 0; break; }
    }
    CHECK("encrypt: LS == бит-цикл (512 блоков)", ok);

    /* 2) эквивалентность decrypt */
#ifdef KUZ_LS_WITH_DECRYPT
    ok = 1;
    for (i = 0; i < 512; i++) {
        uint8_t ct[16], a[16], b[16];
        int j;
        for (j = 0; j < 16; j++) ct[j] = (uint8_t)rng();
        kuznyechik_decrypt_block(&ctx, a, ct);
        kuznyechik_decrypt_block_ls(&ctx, b, ct);
        if (memcmp(a, b, 16) != 0) { ok = 0; break; }
    }
    CHECK("decrypt: LS == бит-цикл (512 блоков)", ok);
#endif

    /* 3) LS-расшифрование обращает LS-зашифрование (через бит-цикл) */
#ifdef KUZ_LS_WITH_DECRYPT
    ok = 1;
    for (i = 0; i < 256; i++) {
        uint8_t pt[16], ct[16], back[16];
        int j;
        for (j = 0; j < 16; j++) pt[j] = (uint8_t)rng();
        kuznyechik_encrypt_block_ls(&ctx, ct, pt);
        kuznyechik_decrypt_block_ls(&ctx, back, ct);
        if (memcmp(pt, back, 16) != 0) { ok = 0; break; }
    }
    CHECK("LS roundtrip: encrypt_ls -> decrypt_ls == pt", ok);
#endif

    /* 4) MGM-регрессия (mgm.c использует kuznyechik_encrypt_block — тот же шифр) */
    {
        uint8_t k[32], nonce[16], pt[64], bufseal[64 + 16], dec[64];
        for (i = 0; i < 16; i++) {
            k[i] = (uint8_t)rng();
            nonce[i] = (uint8_t)rng();
            pt[i] = (uint8_t)rng();
        }
        for (; i < 32; i++) k[i] = (uint8_t)rng();
        {
            mgm_ctx m;
            mgm_init(&m, k);
            mgm_seal(&m, bufseal, nonce, pt, 64, nonce, 16); /* ad = nonce */
        }
        {
            mgm_ctx m;
            mgm_init(&m, k);
            CHECK("MGM: open ok (ct||tag)",
                  mgm_open(&m, dec, nonce, bufseal, 64 + 16, nonce, 16) == 0 &&
                  memcmp(dec, pt, 64) == 0);
        }
        bufseal[10] ^= 1; /* подмена шифртекста */
        {
            mgm_ctx m;
            mgm_init(&m, k);
            CHECK("MGM: подмена отклоняется",
                  mgm_open(&m, dec, nonce, bufseal, 64 + 16, nonce, 16) != 0);
        }
    }

    /* 5) бенчмарк: N блоков бит-циклом и таблицами */
    for (i = 0; i < N * 16; i++) buf[i] = (uint8_t)rng();

    t0 = clock();
    for (i = 0; i < N; i++) {
        kuznyechik_encrypt_block(&ctx, out1 + i * 16, buf + i * 16);
    }
    t1 = clock();
    sec_bit = (double)(t1 - t0) / CLOCKS_PER_SEC;

    t0 = clock();
    for (i = 0; i < N; i++) {
        kuznyechik_encrypt_block_ls(&ctx, out2 + i * 16, buf + i * 16);
    }
    t1 = clock();
    sec_ls = (double)(t1 - t0) / CLOCKS_PER_SEC;

    CHECK("бенчмарк: выходы совпадают", memcmp(out1, out2, (size_t)N * 16) == 0);
    printf("[PERF] бит-цикл: %.3f с (%.2f МБ/с) | LS: %.3f с (%.2f МБ/с) | ускорение x%.1f\n",
           sec_bit, (N * 16.0 / 1048576.0) / sec_bit,
           sec_ls,  (N * 16.0 / 1048576.0) / sec_ls,
           sec_bit / sec_ls);

    printf("\n%s\n", fails == 0 ? "ВСЕ ТЕСТЫ M5 ПРОЙДЕНЫ" : "ЕСТЬ ОШИБКИ");
    return fails == 0 ? 0 : 1;
}
