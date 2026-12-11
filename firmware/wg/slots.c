/**
 * @file slots.c
 * @brief Persistent slots over a pluggable flash backend (see slots.h).
 *
 * Own IEEE CRC32 (poly 0xEDB88320, init/final 0xFFFFFFFF) — не используем
 * общий crc32, чтобы модуль остался самодостаточным для нативного теста.
 * Все стирания бьют по base области; каждая запись проверяется обратным
 * чтением; при неудаче — повтор в следующий слот без повторного стирания
 * (гранулярность erase-единицы неизвестна, область покрывается одним вызовом).
 */
#include "slots.h"

static uint32_t sl_crc32(const uint8_t *p, uint32_t n)
{
    uint32_t c = 0xFFFFFFFFUL;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++)
            c = (c >> 1) ^ (0xEDB88320UL & (0UL - (c & 1UL)));
    }
    return c ^ 0xFFFFFFFFUL;
}

/* incremental update: carry the raw register value between calls */
static uint32_t sl_crc32_update(uint32_t raw, const uint8_t *p, uint32_t n)
{
    uint32_t c = raw;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++)
            c = (c >> 1) ^ (0xEDB88320UL & (0UL - (c & 1UL)));
    }
    return c;
}

static uint32_t sl_slot_addr(const gw_slots_cfg *c, int idx)
{
    return c->base + (uint32_t)idx * c->slot_size;
}

/* word access wrappers: caller guarantees word alignment */
static int sl_rd(const gw_slots_cfg *c, uint32_t addr, uint32_t *out)
{
    return c->ops->read_word(addr, out);
}

static int sl_wr(const gw_slots_cfg *c, uint32_t addr, uint32_t val)
{
    return c->ops->program_word(addr, val);
}

static uint32_t sl_le32(const uint8_t *b)
{
    return (uint32_t)b[0] | ((uint32_t)b[1] << 8) |
           ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

/* Validate one slot; on success return 0 and fill seq/blob/len (opt). */
static int sl_validate(const gw_slots_cfg *c, int idx, uint32_t *seq,
                       uint8_t *blob, uint16_t *len)
{
    uint32_t a = sl_slot_addr(c, idx);
    uint8_t h[GW_SLOT_HDR];
    uint32_t w;

    for (int i = 0; i < GW_SLOT_HDR / 4; i++) {
        if (sl_rd(c, a + 4u * i, &w)) return 1;
        for (int b = 0; b < 4; b++) h[4 * i + b] = (uint8_t)(w >> (8 * b));
    }
    if (sl_le32(h) != GW_SLOT_MAGIC) return 1;

    uint16_t rl = (uint16_t)((uint16_t)h[8] | ((uint16_t)h[9] << 8));
    if (rl == 0 || rl > GW_SLOT_MAXLEN) return 1;

    /* v2: pad-to-word is INSIDE the crc; crc word is always word-aligned */
    uint32_t body = ((GW_SLOT_HDR + (uint32_t)rl + 3u) / 4u) * 4u;
    uint32_t total = body + 4u;
    if (total > c->slot_size) return 1;

    uint32_t raw = 0xFFFFFFFFUL;
    raw = sl_crc32_update(raw, h, GW_SLOT_HDR);
    uint32_t off = GW_SLOT_HDR;
    while (off < body) {
        if (sl_rd(c, a + off, &w)) return 1;
        uint32_t chunk = body - off;
        if (chunk > 4) chunk = 4;
        for (uint32_t b = 0; b < chunk; b++)
            raw = sl_crc32_update(raw, &((const uint8_t *)&w)[b], 1);
        off += 4u;
    }
    raw ^= 0xFFFFFFFFUL;
    if (sl_rd(c, a + body, &w)) return 1;
    if (w != raw) return 1;   /* stored crc is a little-endian word */

    if (seq) {
        *seq = (uint32_t)h[4] | ((uint32_t)h[5] << 8) |
               ((uint32_t)h[6] << 16) | ((uint32_t)h[7] << 24);
    }
    if (blob) {
        off = GW_SLOT_HDR;
        uint32_t end = GW_SLOT_HDR + (uint32_t)rl;
        while (off < end) {
            if (sl_rd(c, a + off, &w)) return 1;
            uint32_t chunk = end - off;
            if (chunk > 4) chunk = 4;
            for (uint32_t b = 0; b < chunk; b++)
                blob[off - GW_SLOT_HDR + b] = ((uint8_t *)&w)[b];
            off += 4u;
        }
    }
    if (len) *len = rl;
    return 0;
}

int gw_slots_pick(const gw_slots_cfg *c, uint32_t *out_off,
                  uint32_t *out_seq, uint8_t *out_blob, uint16_t *out_len)
{
    int found = -1;
    uint32_t best = 0;

    /* pass 1: locate the newest valid slot — no payload copied yet,
     * so a losing slot can never clobber the caller's buffer */
    for (int i = 0; i < c->slot_cnt; i++) {
        uint32_t s;
        if (sl_validate(c, i, &s, NULL, NULL)) continue;
        if (found < 0 || (int32_t)(s - best) > 0) { found = i; best = s; }
    }
    if (found < 0) return 1;

    /* pass 2: re-validate the winner and copy its payload */
    if (sl_validate(c, found, NULL, out_blob, out_len)) return 1;
    if (out_off) *out_off = sl_slot_addr(c, found);
    if (out_seq) *out_seq = best;
    return 0;
}

int gw_slots_write(const gw_slots_cfg *c, uint32_t seq,
                   const uint8_t *blob, uint16_t len)
{
    if (!blob || len == 0 || len > GW_SLOT_MAXLEN) return 1;

    /* v2 image: header + blob + pad-to-word (inside crc) + crc word */
    uint8_t img[GW_SLOT_HDR + GW_SLOT_MAXLEN + 3u + 4u];
    uint32_t o = 0;
    uint32_t m = GW_SLOT_MAGIC;

    for (int i = 0; i < 4; i++) img[o++] = (uint8_t)(m >> (8 * i));
    for (int i = 0; i < 4; i++) img[o++] = (uint8_t)(seq >> (8 * i));
    img[o++] = (uint8_t)(len & 0xFF);
    img[o++] = (uint8_t)(len >> 8);
    img[o++] = 0; img[o++] = 0; /* flags */
    for (uint16_t i = 0; i < len; i++) img[o++] = blob[i];
    while (o & 3UL) img[o++] = 0;   /* pad: inside crc (v2) */
    {
        uint32_t crc = sl_crc32(img, o);
        for (int i = 0; i < 4; i++) img[o++] = (uint8_t)(crc >> (8 * i));
    }

    if (c->ops->erase_sector(c->base)) return 1;

    for (int attempt = 0; attempt < (c->slot_cnt > 1 ? 2 : 1); attempt++) {
        uint32_t a = sl_slot_addr(c, attempt);
        int ok = 1;
        for (uint32_t i = 0; i < o && ok; i += 4) {
            if (sl_wr(c, a + i, sl_le32(&img[i]))) ok = 0;
        }
        for (uint32_t i = 0; i < o && ok; i += 4) {
            uint32_t r;
            if (sl_rd(c, a + i, &r)) ok = 0;
            else if (r != sl_le32(&img[i])) ok = 0;
        }
        if (ok) return 0;
    }
    return 1;
}

