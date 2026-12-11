/*
 * mgm.c — AEAD MGM (ГОСТ Р 34.13-2018, приложение А), версия для Ru-WireGuard-совместимости.
 * Алгоритм поблочно повторяет bi-zone/ruwireguard-go crypto/mgm (mul: GF(2^128), R=0x87).
 */
#include "mgm.h"

#if defined(KUZ_LS_ENABLE)
#include "kuznyechik_ls.h"   /* LS-таблицы (M5): mgm_e_block() ниже */
#endif

static void wg_xor16(uint8_t dst[16], const uint8_t a[16], const uint8_t b[16])
{
    int i;
    for (i = 0; i < 16; i++) {
        dst[i] = (uint8_t)(a[i] ^ b[i]);
    }
}

static void wg_copy16(uint8_t dst[16], const uint8_t src[16])
{
    int i;
    for (i = 0; i < 16; i++) {
        dst[i] = src[i];
    }
}

/* Инкремент левой половины (байты 0..7, big-endian). */
static void wg_incr_l(uint8_t b[16])
{
    int i;
    for (i = 7; i >= 0; i--) {
        b[i] = (uint8_t)(b[i] + 1);
        if (b[i] != 0) {
            return;
        }
    }
}

/* Инкремент правой половины (байты 8..15, big-endian). */
static void wg_incr_r(uint8_t b[16])
{
    int i;
    for (i = 15; i >= 8; i--) {
        b[i] = (uint8_t)(b[i] + 1);
        if (b[i] != 0) {
            return;
        }
    }
}

/*
 * Умножение x⊗y в GF(2^128), R = 0x87 (полином x^128+x^7+x^2+x+1).
 * x, y — 16-байтовые big-endian векторы. Повторяет big.Int-семантику эталона:
 * биты y обрабатываются от младшего; x сдвигается влево с редукцией по MSB.
 *
 * № 56: реализация на двух u64-лимбах вместо побайтовых сдвигов/скана
 * (главный остаточный bottleneck № 48: ~85 mul128 на датаграмму 1316 Б).
 * Семантика бит-в-бит эквивалентна прежней версии: y-бит младший→старший,
 * x <<= 1, при переносе XOR 0x87 в младший байт. Эквивалентность и бенч-
 * марк — tests/test_mgm_mul.c (200k случайных пар + краевые векторы против
 * побайтовой эталонной версии wg_mul128_ref); нормативно — test_m1 (векторы
 * bi-zone) и test_m5 (MGM-регрессия LS).
 *
 * NB для Core 1 (rv32): uint64_t — мульти-инструкционные операции, выигрыш
 * меньше, чем на x64; дальнейший путь — расширения zk и clmul (Zbc), см.
 * performance.md. Shoup-таблицы неприменимы: в MGM оба операнда меняются
 * каждый блок (H_i = E_K(Z_i), второй операнд — данные).
 */
static uint64_t wg_be64(const uint8_t p[8])
{
    uint64_t v = 0;
    int i;

    for (i = 0; i < 8; i++) {
        v = (v << 8) | p[i];
    }
    return v;
}

static void wg_put_be64(uint8_t p[8], uint64_t v)
{
    int i;

    for (i = 7; i >= 0; i--) {
        p[i] = (uint8_t)v;
        v >>= 8;
    }
}

void wg_mul128(uint8_t z[16], const uint8_t x0[16], const uint8_t y0[16])
{
    uint64_t xh = wg_be64(x0), xl = wg_be64(x0 + 8);
    uint64_t yh = wg_be64(y0), yl = wg_be64(y0 + 8);
    uint64_t zh = 0, zl = 0;
    uint64_t msb;

    while (yh != 0 || yl != 0) {
        if (yl & 1u) {
            zh ^= xh;
            zl ^= xl;
        }
        msb = xh >> 63;
        xh = (xh << 1) | (xl >> 63);
        xl = (xl << 1) ^ ((0u - msb) & 0x87ULL);
        yl = (yl >> 1) | (yh << 63);
        yh >>= 1;
    }
    wg_put_be64(z, zh);
    wg_put_be64(z + 8, zl);
}

#if defined(WG_MUL_REF_KEEP)
/*
 * Эталонная побайтовая версия (бывший бит-цикл) — ТОЛЬКО для эквивалентных
 * тестов (tests/test_mgm_mul.c, сборка с -DWG_MUL_REF_KEEP). В прошивку и
 * DLL не собирается — ноль ROM-цены.
 */
void wg_mul128_ref(uint8_t z[16], const uint8_t x0[16], const uint8_t y0[16])
{
    uint8_t x[16], y[16];
    int i, j;

    wg_copy16(x, x0);
    wg_copy16(y, y0);
    for (i = 0; i < 16; i++) {
        z[i] = 0;
    }

    for (;;) { /* пока y != 0 */
        int nonzero = 0;
        if (y[15] & 1) {
            for (i = 0; i < 16; i++) {
                z[i] ^= x[i];
            }
        }
        {
            uint8_t msb = (uint8_t)(x[0] >> 7);
            for (i = 0; i < 15; i++) {
                x[i] = (uint8_t)((x[i] << 1) | (x[i + 1] >> 7));
            }
            x[15] = (uint8_t)(x[15] << 1);
            if (msb) {
                x[15] ^= 0x87;
            }
        }
        for (i = 15; i >= 0; i--) { /* y >>= 1 */
            uint8_t low = (uint8_t)((i > 0) ? (y[i - 1] & 1) : 0);
            y[i] = (uint8_t)((y[i] >> 1) | (uint8_t)(low << 7));
        }
        for (j = 0; j < 16; j++) {
            if (y[j] != 0) {
                nonzero = 1;
                break;
            }
        }
        if (!nonzero) {
            break;
        }
    }
}
#endif /* WG_MUL_REF_KEEP */

void mgm_init(mgm_ctx *ctx, const uint8_t key[KUZ_KEY_SIZE])
{
    kuznyechik_init(&ctx->cipher, key);
}

/*
 * Блочное шифрование для MGM: LS-таблицы (веха M5, ускорение x50+) при
 * сборке с KUZ_LS_ENABLE и сгенерированных таблицах; иначе бит-цикл.
 * Эквивалентность LS == бит-цикл доказана в tests/test_m5.c (512 случайных
 * блоков + MGM-регрессия + бенчмарк выходов). Для MGM достаточно FT-таблиц
 * (расшифрование блока не используется — гамма CTR-подобная).
 */
static void mgm_e_block(const kuznyechik_ctx *cipher,
                        uint8_t dst[KUZ_BLOCK_SIZE],
                        const uint8_t src[KUZ_BLOCK_SIZE])
{
#if defined(KUZ_LS_ENABLE)
    if (kuznyechik_tables_ready()) {
        kuznyechik_encrypt_block_ls(cipher, dst, src);
        return;
    }
#endif
    kuznyechik_encrypt_block(cipher, dst, src);
}

void mgm_crypt(const mgm_ctx *ctx, uint8_t *out, const uint8_t *in, size_t len,
               uint8_t icn[MGM_NONCE_SIZE])
{
    uint8_t y[16], e[16];
    size_t off = 0;
    int i;

    icn[0] &= 0x7F;                     /* Y_1 = E_K(0 || ICN) */
    mgm_e_block(&ctx->cipher, y, icn);

    while ((len - off) >= MGM_NONCE_SIZE) {
        mgm_e_block(&ctx->cipher, e, y);
        for (i = 0; i < 16; i++) {
            out[off + i] = (uint8_t)(in[off + i] ^ e[i]);
        }
        wg_incr_r(y);
        off += 16;
    }
    if (len > off) {
        mgm_e_block(&ctx->cipher, e, y);
        for (i = 0; i < (int)(len - off); i++) {
            out[off + i] = (uint8_t)(in[off + i] ^ e[i]);
        }
    }
}

void mgm_auth(const mgm_ctx *ctx, uint8_t tag[MGM_TAG_SIZE],
              const uint8_t *ct, size_t ct_len,
              const uint8_t *ad, size_t ad_len,
              uint8_t icn[MGM_NONCE_SIZE])
{
    uint8_t sum[16], buf_p[16], buf_c[16], pad[16], lens[16];
    size_t aoff = 0, coff = 0;
    uint64_t ad_bits = (uint64_t)ad_len * 8u;
    uint64_t ct_bits = (uint64_t)ct_len * 8u;
    int i;

    for (i = 0; i < 16; i++) {
        sum[i] = 0;
    }

    icn[0] |= 0x80;                     /* Z_1 = E_K(1 || ICN) */
    mgm_e_block(&ctx->cipher, buf_p, icn);

    /* Ассоциированные данные (счётчик Z инкрементируется левой половиной). */
    while ((ad_len - aoff) >= MGM_NONCE_SIZE) {
        mgm_e_block(&ctx->cipher, buf_c, buf_p); /* H_i = E_K(Z_i) */
        wg_mul128(pad, buf_c, ad + aoff);
        wg_xor16(sum, sum, pad);
        wg_incr_l(buf_p);
        aoff += 16;
    }
    if (ad_len > aoff) {
        size_t rest = ad_len - aoff;
        for (i = 0; i < 16; i++) {
            pad[i] = 0;
        }
        for (i = 0; i < (int)rest; i++) {
            pad[i] = ad[aoff + i];
        }
        mgm_e_block(&ctx->cipher, buf_c, buf_p);
        wg_mul128(pad, buf_c, pad);
        wg_xor16(sum, sum, pad);
        wg_incr_l(buf_p);
    }

    /* Шифртекст (тот же счётчик Z). */
    while ((ct_len - coff) >= MGM_NONCE_SIZE) {
        mgm_e_block(&ctx->cipher, buf_c, buf_p);
        wg_mul128(pad, buf_c, ct + coff);
        wg_xor16(sum, sum, pad);
        wg_incr_l(buf_p);
        coff += 16;
    }
    if (ct_len > coff) {
        size_t rest = ct_len - coff;
        for (i = 0; i < 16; i++) {
            pad[i] = 0;
        }
        for (i = 0; i < (int)rest; i++) {
            pad[i] = ct[coff + i];
        }
        mgm_e_block(&ctx->cipher, buf_c, buf_p);
        wg_mul128(pad, buf_c, pad);
        wg_xor16(sum, sum, pad);
        wg_incr_l(buf_p);
    }

    /* H_{h+q+1} = E_K(Z); len(A) || len(C) — big-endian u64 × 2. */
    mgm_e_block(&ctx->cipher, buf_p, buf_p);
    for (i = 0; i < 8; i++) {
        lens[i] = (uint8_t)(ad_bits >> (56 - 8 * i));
        lens[8 + i] = (uint8_t)(ct_bits >> (56 - 8 * i));
    }
    wg_mul128(pad, buf_p, lens);
    wg_xor16(sum, sum, pad);
    mgm_e_block(&ctx->cipher, buf_p, sum); /* E_K(sum) */
    wg_copy16(tag, buf_p);
}

void mgm_seal(const mgm_ctx *ctx, uint8_t *dst,
              const uint8_t nonce[MGM_NONCE_SIZE],
              const uint8_t *pt, size_t pt_len,
              const uint8_t *ad, size_t ad_len)
{
    uint8_t icn[16];

    wg_copy16(icn, nonce);
    mgm_crypt(ctx, dst, pt, pt_len, icn);
    mgm_auth(ctx, dst + pt_len, dst, pt_len, ad, ad_len, icn);
}

int mgm_open(const mgm_ctx *ctx, uint8_t *dst,
             const uint8_t nonce[MGM_NONCE_SIZE],
             const uint8_t *ct, size_t ct_len,
             const uint8_t *ad, size_t ad_len)
{
    uint8_t icn[16], expected[MGM_TAG_SIZE];
    size_t body = (ct_len >= MGM_TAG_SIZE) ? (ct_len - MGM_TAG_SIZE) : 0;
    uint8_t diff = 0;
    int i;

    if (ct_len < MGM_TAG_SIZE || (body == 0 && ad_len == 0)) {
        return -1;
    }
    wg_copy16(icn, nonce);
    mgm_auth(ctx, expected, ct, body, ad, ad_len, icn);
    for (i = 0; i < MGM_TAG_SIZE; i++) {
        diff |= (uint8_t)(expected[i] ^ ct[body + i]);
    }
    if (diff != 0) {
        return -1;
    }
    mgm_crypt(ctx, dst, ct, body, icn);
    return 0;
}
