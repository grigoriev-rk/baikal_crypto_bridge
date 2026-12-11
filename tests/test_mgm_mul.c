/*
 * test_mgm_mul.c — эквивалентность + бенчмарк mul128 MGM (№ 56).
 *
 * Новая реализация wg_mul128 (u64-лимбы) сверяется с эталонной побайтовой
 * wg_mul128_ref (прежний бит-цикл, собирается с -DWG_MUL_REF_KEEP):
 *   [1] краевые векторы (нули, единицы, 0x87, все-единицы, старшие биты);
 *   [2] фuzz 200 000 случайных пар — memcmp бит-в-бит;
 *   [3] тождества x⊗1 == x, коммутативность x⊗y == y⊗x;
 *   [4] бенчмарк: 200 000 умножений каждой версией.
 *
 * Нормативная проверка MGM целиком — test_m1 (векторы bi-zone) и test_m5
 * (MGM-регрессия LS) — обе пересобираются с новым mul.
 */
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

void wg_mul128(uint8_t z[16], const uint8_t x[16], const uint8_t y[16]);
void wg_mul128_ref(uint8_t z[16], const uint8_t x[16], const uint8_t y[16]);

static uint64_t rng_state = 0x9E3779B97F4A7C15ULL;

static uint64_t rng(void)
{
    uint64_t x = rng_state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    rng_state = x;
    return x;
}

static void fill_rnd(uint8_t b[16])
{
    int i;
    for (i = 0; i < 16; i++) {
        b[i] = (uint8_t)(rng() >> 40);
    }
}

static void set_bit128(uint8_t b[16], int bit) /* bit: 0..127, BE */
{
    memset(b, 0, 16);
    b[bit / 8] |= (uint8_t)(0x80u >> (bit % 8));
}

static int cmp_fail(const char *what, int idx,
                    const uint8_t x[16], const uint8_t y[16],
                    const uint8_t got[16], const uint8_t want[16])
{
    int i;
    printf("FAIL %s idx=%d\n  x   =", what, idx);
    for (i = 0; i < 16; i++) printf(" %02x", x[i]);
    printf("\n  y   =");
    for (i = 0; i < 16; i++) printf(" %02x", y[i]);
    printf("\n  got =");
    for (i = 0; i < 16; i++) printf(" %02x", got[i]);
    printf("\n  want=");
    for (i = 0; i < 16; i++) printf(" %02x", want[i]);
    printf("\n");
    return 1;
}

int main(void)
{
    static uint8_t x[16], y[16], z1[16], z2[16];
    int fails = 0, i, k;

    /* [1] краевые векторы */
    {
        static const int bits[8] = {0, 1, 6, 7, 63, 64, 119, 127};
        uint8_t zero[16], ones[16], b87[16];
        const uint8_t *vs[3];
        memset(zero, 0, 16);
        memset(ones, 0xFF, 16);
        memcpy(b87, zero, 16);
        b87[15] = 0x87;
        vs[0] = zero; vs[1] = ones; vs[2] = b87;
        /* все пары позиций старших/младших/редукционных битов */
        for (i = 0; i < 8; i++) {
            for (k = 0; k < 8; k++) {
                uint8_t a[16], b[16];
                set_bit128(a, bits[i]);
                set_bit128(b, bits[k]);
                wg_mul128(z1, a, b);
                wg_mul128_ref(z2, a, b);
                if (memcmp(z1, z2, 16)) {
                    fails += cmp_fail("edge-bits", i * 8 + k, a, b, z1, z2);
                }
            }
        }
        /* пары краевых комбинаций целиком */
        for (i = 0; i < 3; i++) {
            for (k = 0; k < 3; k++) {
                wg_mul128(z1, vs[i], vs[k]);
                wg_mul128_ref(z2, vs[i], vs[k]);
                if (memcmp(z1, z2, 16)) {
                    fails += cmp_fail("edge-combo", i * 3 + k,
                                      vs[i], vs[k], z1, z2);
                }
            }
        }
    }

    /* [2] фuzz 200 000 случайных пар */
    for (i = 0; i < 200000; i++) {
        fill_rnd(x);
        fill_rnd(y);
        wg_mul128(z1, x, y);
        wg_mul128_ref(z2, x, y);
        if (memcmp(z1, z2, 16)) {
            fails += cmp_fail("fuzz", i, x, y, z1, z2);
            if (fails > 3) {
                printf("REZULTAT: FAIL (слишком много расхождений)\n");
                return 1;
            }
        }
    }

    /* [3] тождества: x⊗1 == x (единица = младший бит BE, байт 15); квадрат == ref */
    for (i = 0; i < 20000; i++) {
        fill_rnd(x);
        fill_rnd(y);
        wg_mul128(z1, x, y);
        wg_mul128_ref(z2, y, x);
        if (memcmp(z1, z2, 16)) {
            fails += cmp_fail("commute", i, x, y, z1, z2);
        }
        set_bit128(y, 127);             /* y = 1 (младший бит BE-вектора) */
        wg_mul128(z1, x, y);
        if (memcmp(z1, x, 16)) {
            fails += cmp_fail("identity x*1", i, x, y, z1, x);
        }
        fill_rnd(y);
        wg_mul128(z1, x, x);
        wg_mul128_ref(z2, x, x);
        if (memcmp(z1, z2, 16)) {
            fails += cmp_fail("square", i, x, x, z1, z2);
        }
        if (fails > 3) {
            break;
        }
    }
    for (i = 0; i < 20000; i++) {
        fill_rnd(x);
        fill_rnd(y);
        wg_mul128(z1, x, y);
        wg_mul128(z2, y, x);
        if (memcmp(z1, z2, 16)) {
            fails += cmp_fail("commute2", i, x, y, z1, z2);
            if (fails > 3) {
                break;
            }
        }
    }

    /* [4] бенчмарк: 200 000 умножений каждой версией */
    fill_rnd(x);
    fill_rnd(y);
    {
        clock_t t0, t1;
        double d_new, d_ref;
        volatile uint8_t sink = 0;
        t0 = clock();
        for (i = 0; i < 200000; i++) {
            z1[15] ^= 1;               /* данные не константа */
            wg_mul128(z2, z1, x);
            sink = (uint8_t)(sink ^ z2[0]);
        }
        t1 = clock();
        d_new = (double)(t1 - t0) / CLOCKS_PER_SEC;
        t0 = clock();
        for (i = 0; i < 200000; i++) {
            z1[15] ^= 1;
            wg_mul128_ref(z2, z1, x);
            sink = (uint8_t)(sink ^ z2[0]);
        }
        t1 = clock();
        d_ref = (double)(t1 - t0) / CLOCKS_PER_SEC;
        (void)sink;
        printf("[bench] new: %.3f c / 200k = %.2f мкс/mul | ref: %.3f c = "
               "%.2f мкс/mul | ускорение x%.1f\n",
               d_new, d_new / 200000.0 * 1e6,
               d_ref, d_ref / 200000.0 * 1e6,
               d_ref / (d_new > 0 ? d_new : 1e-9));
    }

    printf(fails == 0
           ? "REZULTAT: PASS — mul128 (u64) эквивалентен побайтовому эталону\n"
           : "REZULTAT: FAIL — расхождений %d\n", fails);
    return fails == 0 ? 0 : 1;
}
