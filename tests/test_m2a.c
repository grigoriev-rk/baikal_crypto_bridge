/* Веха M2a: юнит-тесты Стрибог-256/512, HMAC-Streebog, KDFTree.
 * Векторы: ТК26 (через эталон ruwireguard-go: hash_test.go, hmac_test.go,
 * kdftree_test.go). Native-запуск на ПК без платы. */
#include <stdio.h>
#include <string.h>
#include "streebog.h"

static int g_fail = 0;

static void hex2bin(const char *hex, uint8_t *out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned v; sscanf(hex + 2 * i, "%2x", &v); out[i] = (uint8_t)v;
    }
}

static int check(const char *name, const uint8_t *got, const char *want_hex, size_t n) {
    uint8_t want[64];
    hex2bin(want_hex, want, n);
    if (memcmp(got, want, n) == 0) { printf("[OK]   %s\n", name); return 0; }
    printf("[FAIL] %s\n  got : ", name);
    for (size_t i = 0; i < n; i++) printf("%02x", got[i]);
    printf("\n  want: %s\n", want_hex);
    g_fail++;
    return 1;
}

/* сообщение 63 байта: "0123456789012...9" повтор (0x30..0x39) */
static const uint8_t MSG63[63] = {
    0x30,0x31,0x32,0x33,0x34,0x35,0x36,0x37,0x38,0x39,0x30,0x31,0x32,0x33,0x34,0x35,
    0x36,0x37,0x38,0x39,0x30,0x31,0x32,0x33,0x34,0x35,0x36,0x37,0x38,0x39,0x30,0x31,
    0x32,0x33,0x34,0x35,0x36,0x37,0x38,0x39,0x30,0x31,0x32,0x33,0x34,0x35,0x36,0x37,
    0x38,0x39,0x30,0x31,0x32,0x33,0x34,0x35,0x36,0x37,0x38,0x39,0x30,0x31,0x32
};

static const uint8_t KEY32[32] = {
    0x00,0x01,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0a,0x0b,0x0c,0x0d,0x0e,0x0f,
    0x10,0x11,0x12,0x13,0x14,0x15,0x16,0x17,0x18,0x19,0x1a,0x1b,0x1c,0x1d,0x1e,0x1f
};
static const uint8_t HMACMSG[16] = {
    0x01,0x26,0xbd,0xb8,0x78,0x00,0xaf,0x21,0x43,0x41,0x45,0x65,0x63,0x78,0x01,0x00
};
static const uint8_t LABEL[4] = { 0x26,0xbd,0xb8,0x78 };
static const uint8_t SEED[8]  = { 0xaf,0x21,0x43,0x41,0x45,0x65,0x63,0x78 };

int main(void) {
    setvbuf(stdout, NULL, _IONBF, 0);
    uint8_t out[64];

    /* 1. Стрибог-512, вектор 63 байта */
    streebog(64, MSG63, sizeof(MSG63), out);
    check("streebog512(63B)",
          out,
          "1b54d01a4af5b9d5cc3d86d68d285462b19abc2475222f35c085122be4ba1ffa"
          "00ad30f8767b3a82384c6574f024c311e2a481332b08ef7f41797891c1646f48", 64);

    /* 2. Стрибог-256, тот же вектор */
    streebog(32, MSG63, sizeof(MSG63), out);
    check("streebog256(63B)",
          out,
          "9d151eefd8590b89daa6ba6cb74af9275dd051026bb149a452fd84e5e57b5500", 32);

    /* 3. HMAC-Streebog256 (ТК26) */
    hmac_streebog(32, KEY32, 32, HMACMSG, sizeof(HMACMSG), out);
    check("hmac-streebog256",
          out,
          "a1aa5f7de402d7b3d323f2991c8d4534013137010a83754fd0af6d7cd4922ed9", 32);

    /* 4. HMAC-Streebog512 (ТК26) */
    hmac_streebog(64, KEY32, 32, HMACMSG, sizeof(HMACMSG), out);
    check("hmac-streebog512",
          out,
          "a59bab22ecae19c65fbde6e5f4e9f5d8549d31f037f9df9b905500e17192"
          "3a773d5f1530f2ed7e964cb2eedc29e9ad2f3afe93b2814f79f5000ffc0366c251e6", 64);

    /* 5. KDFTree, 32 байта (RFC 7836 §4.5 / ТК26) */
    if (kdf_tree_256(KEY32, 32, LABEL, 4, SEED, 8, out, 32) != 0) {
        printf("[FAIL] kdf_tree_256(32) rc\n"); g_fail++;
    } else {
        check("kdftree(32)", out,
              "a1aa5f7de402d7b3d323f2991c8d4534013137010a83754fd0af6d7cd4922ed9", 32);
    }

    /* 6. KDFTree, 64 байта (вектор из методички ТК26) */
    if (kdf_tree_256(KEY32, 32, LABEL, 4, SEED, 8, out, 64) != 0) {
        printf("[FAIL] kdf_tree_256(64) rc\n"); g_fail++;
    } else {
        check("kdftree(64)", out,
              "22b6837845c6bef65ea71672b265831086d3c76aebe6dae91cad51d83f79d16b"
              "074c9330599d7f8d712fca54392f4ddde93751206b3584c8f43f9e6dc51531f9", 64);
    }

    /* 7. Стрибог-512, 64-байтное сообщение (граница блока) */
    uint8_t m64[64];
    for (int i = 0; i < 64; i++) m64[i] = (uint8_t)i;
    streebog(64, m64, 64, out);
    check("streebog512(64B block-aligned)",
          out,
          "2ae581f18ae85e3596c936acbef910f2ed70dcf91ed5d24b39a5af657bf8232a"
          "303d686056c8c00bf30d42e16ce255426fa8a155dcb3eb822d925808f7c7e345", 64);

    if (g_fail == 0) { printf("\nВСЕ ТЕСТЫ M2a ПРОЙДЕНЫ\n"); return 0; }
    printf("\nПРОВАЛЕНО ТЕСТОВ: %d\n", g_fail);
    return 1;
}
