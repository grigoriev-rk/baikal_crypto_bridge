/*
 * kuznyechik.c — реализация «Кузнечика» (ГОСТ Р 34.12-2015).
 * Семантика сверена с bi-zone/ruwireguard-go: gost3412128 + gosthopper.
 */
#include "kuznyechik.h"

/* Нелинейное преобразование S: таблица подстановок П (приложение А стандарта). */
static const uint8_t KUZ_PI[256] = {
    0xFC, 0xEE, 0xDD, 0x11, 0xCF, 0x6E, 0x31, 0x16,
    0xFB, 0xC4, 0xFA, 0xDA, 0x23, 0xC5, 0x04, 0x4D,
    0xE9, 0x77, 0xF0, 0xDB, 0x93, 0x2E, 0x99, 0xBA,
    0x17, 0x36, 0xF1, 0xBB, 0x14, 0xCD, 0x5F, 0xC1,
    0xF9, 0x18, 0x65, 0x5A, 0xE2, 0x5C, 0xEF, 0x21,
    0x81, 0x1C, 0x3C, 0x42, 0x8B, 0x01, 0x8E, 0x4F,
    0x05, 0x84, 0x02, 0xAE, 0xE3, 0x6A, 0x8F, 0xA0,
    0x06, 0x0B, 0xED, 0x98, 0x7F, 0xD4, 0xD3, 0x1F,
    0xEB, 0x34, 0x2C, 0x51, 0xEA, 0xC8, 0x48, 0xAB,
    0xF2, 0x2A, 0x68, 0xA2, 0xFD, 0x3A, 0xCE, 0xCC,
    0xB5, 0x70, 0x0E, 0x56, 0x08, 0x0C, 0x76, 0x12,
    0xBF, 0x72, 0x13, 0x47, 0x9C, 0xB7, 0x5D, 0x87,
    0x15, 0xA1, 0x96, 0x29, 0x10, 0x7B, 0x9A, 0xC7,
    0xF3, 0x91, 0x78, 0x6F, 0x9D, 0x9E, 0xB2, 0xB1,
    0x32, 0x75, 0x19, 0x3D, 0xFF, 0x35, 0x8A, 0x7E,
    0x6D, 0x54, 0xC6, 0x80, 0xC3, 0xBD, 0x0D, 0x57,
    0xDF, 0xF5, 0x24, 0xA9, 0x3E, 0xA8, 0x43, 0xC9,
    0xD7, 0x79, 0xD6, 0xF6, 0x7C, 0x22, 0xB9, 0x03,
    0xE0, 0x0F, 0xEC, 0xDE, 0x7A, 0x94, 0xB0, 0xBC,
    0xDC, 0xE8, 0x28, 0x50, 0x4E, 0x33, 0x0A, 0x4A,
    0xA7, 0x97, 0x60, 0x73, 0x1E, 0x00, 0x62, 0x44,
    0x1A, 0xB8, 0x38, 0x82, 0x64, 0x9F, 0x26, 0x41,
    0xAD, 0x45, 0x46, 0x92, 0x27, 0x5E, 0x55, 0x2F,
    0x8C, 0xA3, 0xA5, 0x7D, 0x69, 0xD5, 0x95, 0x3B,
    0x07, 0x58, 0xB3, 0x40, 0x86, 0xAC, 0x1D, 0xF7,
    0x30, 0x37, 0x6B, 0xE4, 0x88, 0xD9, 0xE7, 0x89,
    0xE1, 0x1B, 0x83, 0x49, 0x4C, 0x3F, 0xF8, 0xFE,
    0x8D, 0x53, 0xAA, 0x90, 0xCA, 0xD8, 0x85, 0x61,
    0x20, 0x71, 0x67, 0xA4, 0x2D, 0x2B, 0x09, 0x5B,
    0xCB, 0x9B, 0x25, 0xD0, 0xBE, 0xE5, 0x6C, 0x52,
    0x59, 0xA6, 0x74, 0xD2, 0xE6, 0xF4, 0xB4, 0xC0,
    0xD1, 0x66, 0xAF, 0xC2, 0x39, 0x4B, 0x63, 0xB6
};

/* Вектор линейного преобразования L (коэффициенты LFSR). */
static const uint8_t KUZ_LVEC[16] = {
    0x94, 0x20, 0x85, 0x10, 0xC2, 0xC0, 0x01, 0xFB,
    0x01, 0xC0, 0xC2, 0x10, 0x85, 0x20, 0x94, 0x01
};

/* Умножение в GF(2^8), полином x^8 + x^7 + x^6 + x + 1 (редукция 0xC3). */
static uint8_t kuz_gf_mul(uint8_t x, uint8_t y)
{
    uint8_t z = 0;
    while (y != 0) {
        if (y & 1) {
            z ^= x;
        }
        x = (uint8_t)((x & 0x80) ? ((x << 1) ^ 0xC3) : (x << 1));
        y >>= 1;
    }
    return z;
}

/* Обратная таблица П вычисляется на этапе init (без второго статического массива). */
static uint8_t KUZ_PI_INV[256];

static void kuz_s(uint8_t b[16])
{
    int i;
    for (i = 0; i < 16; i++) {
        b[i] = KUZ_PI[b[i]];
    }
}

static void kuz_s_inv(uint8_t b[16])
{
    int i;
    for (i = 0; i < 16; i++) {
        b[i] = KUZ_PI_INV[b[i]];
    }
}

/* R-раунд LFSR: x = b15; i=14..0: сдвиг, x ^= b_i * l_i; b0 = x. */
static void kuz_r(uint8_t b[16])
{
    uint8_t x = b[15];
    int i;
    for (i = 14; i >= 0; i--) {
        b[i + 1] = b[i];
        x ^= kuz_gf_mul(b[i], KUZ_LVEC[i]);
    }
    b[0] = x;
}

/* Обратный R-раунд. */
static void kuz_r_inv(uint8_t b[16])
{
    uint8_t x = b[0];
    int i;
    for (i = 0; i < 15; i++) {
        b[i] = b[i + 1];
        x ^= kuz_gf_mul(b[i], KUZ_LVEC[i]);
    }
    b[15] = x;
}

static void kuz_l(uint8_t b[16])
{
    int j;
    for (j = 0; j < 16; j++) {
        kuz_r(b);
    }
}

static void kuz_l_inv(uint8_t b[16])
{
    int j;
    for (j = 0; j < 16; j++) {
        kuz_r_inv(b);
    }
}

void kuznyechik_init(kuznyechik_ctx *ctx, const uint8_t key[KUZ_KEY_SIZE])
{
    uint8_t x[16], y[16], c[16], z[16];
    int i, k;

    /* Обратная таблица П. */
    for (i = 0; i < 256; i++) {
        KUZ_PI_INV[KUZ_PI[i]] = (uint8_t)i;
    }

    for (i = 0; i < 16; i++) {
        x[i] = key[i];
        y[i] = key[i + 16];
    }
    for (k = 0; k < 16; k++) {
        ctx->ks[0][k] = x[k];
        ctx->ks[1][k] = y[k];
    }

    for (i = 1; i <= 32; i++) {
        /* Константа C_i = L(i) — байт номера в последней позиции. */
        for (k = 0; k < 16; k++) {
            c[k] = 0;
        }
        c[15] = (uint8_t)i;
        kuz_l(c);

        for (k = 0; k < 16; k++) {
            z[k] = KUZ_PI[(uint8_t)(x[k] ^ c[k])];
        }
        kuz_l(z);
        for (k = 0; k < 16; k++) {
            z[k] ^= y[k];
        }
        for (k = 0; k < 16; k++) {
            y[k] = x[k];
            x[k] = z[k];
        }
        if ((i % 8) == 0) {
            int idx = i >> 2; /* пары ключей: (2,3), (4,5), ..., (8,9) */
            for (k = 0; k < 16; k++) {
                ctx->ks[idx][k] = x[k];
                ctx->ks[idx + 1][k] = y[k];
            }
        }
    }
}

void kuznyechik_encrypt_block(const kuznyechik_ctx *ctx,
                              uint8_t dst[KUZ_BLOCK_SIZE],
                              const uint8_t src[KUZ_BLOCK_SIZE])
{
    uint8_t b[16];
    int i, k;

    for (k = 0; k < 16; k++) {
        b[k] = src[k];
    }
    for (i = 0; i < 9; i++) {
        for (k = 0; k < 16; k++) {
            b[k] ^= ctx->ks[i][k];
        }
        kuz_s(b);
        kuz_l(b);
    }
    for (k = 0; k < 16; k++) {
        dst[k] = (uint8_t)(b[k] ^ ctx->ks[9][k]);
    }
}

void kuznyechik_decrypt_block(const kuznyechik_ctx *ctx,
                              uint8_t dst[KUZ_BLOCK_SIZE],
                              const uint8_t src[KUZ_BLOCK_SIZE])
{
    uint8_t b[16];
    int i, k;

    for (k = 0; k < 16; k++) {
        b[k] = (uint8_t)(src[k] ^ ctx->ks[9][k]);
    }
    for (i = 8; i >= 0; i--) {
        kuz_l_inv(b);
        kuz_s_inv(b);
        for (k = 0; k < 16; k++) {
            b[k] ^= ctx->ks[i][k];
        }
    }
    for (k = 0; k < 16; k++) {
        dst[k] = b[k];
    }
}

/* --- Публичные хелперы для LS-таблиц --- */
uint8_t kuz_s_byte(uint8_t v)   { return KUZ_PI[v]; }
uint8_t kuz_s_inv_byte(uint8_t v)
{
    /* Пересборка дешёвая (256 операций) — делаем каждый раз для надёжности. */
    int i;
    for (i = 0; i < 256; i++) {
        KUZ_PI_INV[KUZ_PI[i]] = (uint8_t)i;
    }
    return KUZ_PI_INV[v];
}
void kuz_l_public(uint8_t b[16])      { kuz_l(b); }
void kuz_l_inv_public(uint8_t b[16])  { kuz_l_inv(b); }
