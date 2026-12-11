#include "wg_replay.h"

static void w_zero(uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++) p[i] = 0;
}

static int bit_test(const uint8_t *bm, size_t idx) {
    return (bm[idx >> 3] >> (idx & 7u)) & 1u;
}

static void bit_set(uint8_t *bm, size_t idx) {
    bm[idx >> 3] |= (uint8_t)(1u << (idx & 7u));
}

static void bit_clear(uint8_t *bm, size_t idx) {
    bm[idx >> 3] &= (uint8_t)~(1u << (idx & 7u));
}

/* сдвиг окна: бит i -> бит i+n (младшие n бит очищаются) */
static void shift_right(uint8_t *bm, size_t n) {
    if (n == 0) return;
    if (n >= WG_REPLAY_WINDOW) {
        w_zero(bm, WG_REPLAY_WINDOW / 8);
        return;
    }
    for (size_t i = WG_REPLAY_WINDOW - 1;; i--) {
        if (i >= n && bit_test(bm, i - n)) bit_set(bm, i);
        else bit_clear(bm, i);
        if (i == 0) break;
    }
}

void wg_replay_reset(wg_replay_ctx *r) {
    r->last = 0;
    w_zero(r->bitmap, sizeof(r->bitmap));
}

int wg_replay_check(wg_replay_ctx *r, uint64_t c) {
    if (c > r->last) {
        if (c - r->last >= WG_REPLAY_WINDOW) {
            /* скачок за пределы окна: переустановка */
            w_zero(r->bitmap, sizeof(r->bitmap));
            r->last = c;
            bit_set(r->bitmap, 0);
            return 1;
        }
        shift_right(r->bitmap, (size_t)(c - r->last));
        r->last = c;
        bit_set(r->bitmap, 0);
        return 1;
    }
    /* c <= last: внутри окна? */
    size_t idx = (size_t)(r->last - c);
    if (idx >= WG_REPLAY_WINDOW) return 0;
    if (bit_test(r->bitmap, idx)) return 0;
    bit_set(r->bitmap, idx);
    return 1;
}
