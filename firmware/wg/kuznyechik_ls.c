/*
 * kuznyechik_ls.c — ускоренная реализация «Кузнечика» через LS-таблицы (веха M5).
 *
 * ЗАШИФРОВАНИЕ (полностью табличное): раунд X_{i+1} = L(S(X_i ⊕ K_i)) —
 * S побайтово до L, L линеен ⇒ acc_H/L = ⊕_i FT_H/L[i][x_i ⊕ K_i],
 * FT[pos][v] = L(S(v) @ pos). Эквивалентно бит-циклу (test_m5, 512 блоков).
 *
 * РАСШИФРОВАНИЕ: раунд = S_inv(L_inv(b)) ⊕ K — S_inv стоит ПОСЛЕ линейного
 * смешивания, поэтому в таблицы печётся только линейная часть:
 * Lin[pos][v] = L_inv(v @ pos) (hi/lo), затем побайтовый S_inv + XOR K.
 * (Грабли M5: попытка запечь S_inv в таблицы ломает композицию —
 * S_inv нелинейна; состояние 128 бит — НЕ один uint64_t, shift ≥ 64 — UB.)
 *
 * Память: FT 64 КБ + Lin 64 КБ (KUZ_LS_WITH_DECRYPT). Для MGM/WG-тракта
 * достаточно FT (расшифрование блоков в горячем пути отсутствует).
 * На BE-U1000 размещать в TCM. Таблицы от ключа не зависят —
 * генерируются один раз (идемпотентно).
 */
#include "kuznyechik_ls.h"
#include "kuznyechik.h"

#if defined(KUZ_LS_TCMA)
/* BE-U1000 (№ 70-M3-перф): таблицы в TCMA 0x40010000 — 64 КБ, общие TCM
 * ядер 0/1, доступ по выделенным TCM-портам. FT_H @ +0x0000, FT_L @ +0x8000
 * (ровно 64 КБ). SRAM не расходуется. Обращения через const-указатели —
 * эквивалент массивов (эквивалентность LS == бит-цикл покрыта test_m5
 * на нативной сборке без TCMA). */
static uint64_t volatile (*const KUZ_FT_H)[256] =
    (uint64_t volatile (*)[256])0x40010000u;
static uint64_t volatile (*const KUZ_FT_L)[256] =
    (uint64_t volatile (*)[256])0x40018000u;
#else
uint64_t KUZ_FT_H[16][256];
uint64_t KUZ_FT_L[16][256];
#endif
#ifdef KUZ_LS_WITH_DECRYPT
uint64_t KUZ_LIN_H[16][256];
uint64_t KUZ_LIN_L[16][256];
#endif
static int ls_ready = 0;

static void pack128(const uint8_t s[16], uint64_t *hi, uint64_t *lo)
{
    int j;
    uint64_t h = 0, l = 0;
    for (j = 0; j < 8; j++) {
        h = (h << 8) | s[j];
        l = (l << 8) | s[8 + j];
    }
    *hi = h; *lo = l;
}

void kuznyechik_tables_init(void)
{
    int pos, v, j;
    uint8_t s[16];

    if (ls_ready) return;

    /* FT[pos][v] = L( S(v) в байте pos ). */
    for (pos = 0; pos < 16; pos++) {
        for (v = 0; v < 256; v++) {
            uint64_t hi, lo;
            for (j = 0; j < 16; j++) s[j] = 0;
            s[pos] = kuz_s_byte((uint8_t)v);
            kuz_l_public(s);
            pack128(s, &hi, &lo);
            KUZ_FT_H[pos][v] = hi;
            KUZ_FT_L[pos][v] = lo;
        }
    }
#ifdef KUZ_LS_WITH_DECRYPT
    /* LIN[pos][v] = L_inv( v в байте pos ) — чисто линейные вклады. */
    for (pos = 0; pos < 16; pos++) {
        for (v = 0; v < 256; v++) {
            uint64_t hi, lo;
            for (j = 0; j < 16; j++) s[j] = 0;
            s[pos] = (uint8_t)v;
            kuz_l_inv_public(s);
            pack128(s, &hi, &lo);
            KUZ_LIN_H[pos][v] = hi;
            KUZ_LIN_L[pos][v] = lo;
        }
    }
#endif
    ls_ready = 1;
}

int kuznyechik_tables_ready(void)
{
    return ls_ready;
}

/* 9 раундов (XOR K, S, L) + финальный XOR K10 — таблицами. */
void kuznyechik_encrypt_block_ls(const kuznyechik_ctx *ctx,
                                 uint8_t dst[KUZ_BLOCK_SIZE],
                                 const uint8_t src[KUZ_BLOCK_SIZE])
{
    uint64_t hi, lo;
    uint8_t cur[16];
    int r, i;

    for (i = 0; i < 16; i++) cur[i] = src[i];

    for (r = 0; r < 9; r++) {
        hi = 0; lo = 0;
        for (i = 0; i < 16; i++) {
            unsigned idx = (unsigned)(cur[i] ^ ctx->ks[r][i]);
            hi ^= KUZ_FT_H[i][idx];
            lo ^= KUZ_FT_L[i][idx];
        }
        for (i = 0; i < 8; i++) {
            cur[i]     = (uint8_t)(hi >> (8 * (7 - i)));
            cur[8 + i] = (uint8_t)(lo >> (8 * (7 - i)));
        }
    }
    for (i = 0; i < 16; i++) {
        dst[i] = (uint8_t)(cur[i] ^ ctx->ks[9][i]);
    }
}

#ifdef KUZ_LS_WITH_DECRYPT
/* Раунд = S_inv(L_inv(b)) ⊕ K: LIN-таблицы дают L_inv(b) (16 lookups hi/lo),
 * затем побайтовый S_inv (16 lookups) и XOR ключа. */
void kuznyechik_decrypt_block_ls(const kuznyechik_ctx *ctx,
                                 uint8_t dst[KUZ_BLOCK_SIZE],
                                 const uint8_t src[KUZ_BLOCK_SIZE])
{
    uint64_t hi, lo;
    uint8_t cur[16];
    int r, i;

    for (i = 0; i < 16; i++) {
        cur[i] = (uint8_t)(src[i] ^ ctx->ks[9][i]);
    }
    for (r = 8; r >= 0; r--) {
        hi = 0; lo = 0;
        for (i = 0; i < 16; i++) {
            hi ^= KUZ_LIN_H[i][cur[i]];
            lo ^= KUZ_LIN_L[i][cur[i]];
        }
        for (i = 0; i < 8; i++) {
            cur[i]     = (uint8_t)(hi >> (8 * (7 - i)));
            cur[8 + i] = (uint8_t)(lo >> (8 * (7 - i)));
        }
        for (i = 0; i < 16; i++) {
            cur[i] = (uint8_t)(kuz_s_inv_byte(cur[i]) ^ ctx->ks[r][i]);
        }
    }
    for (i = 0; i < 16; i++) {
        dst[i] = cur[i];
    }
}
#endif /* KUZ_LS_WITH_DECRYPT */
