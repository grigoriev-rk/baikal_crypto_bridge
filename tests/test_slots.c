/**
 * @file test_slots.c
 * @brief Native acceptance test for firmware/wg/slots.c on a RAM NOR-mock.
 *
 * Mock semantics = real NOR: erase -> 0xFFFFFFFF, program_word -> AND
 * (bits can only fall), prog_fail forces program_word errors.
 * 7 phases: empty area, single write, cross-slot newest + seq wrap,
 * crc-corruption fallback, program-failure fallback, rejects, fuzz.
 */
#include "../firmware/wg/slots.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

#define AREA_BASE 0xA003F000u
#define SLOT_SIZE 1024u   /* max img = 12+512+3+4 = 531 B, x2 slots = 2 KB
                             of the tail 4 KB eFlash zone (see slots.h) */
#define SLOT_CNT  2u
#define AREA_WORDS (SLOT_SIZE * SLOT_CNT / 4u)

static uint32_t mem[AREA_WORDS];
static int prog_fail;

static int m_read(uint32_t addr, uint32_t *out)
{
    if (addr < AREA_BASE || addr >= AREA_BASE + AREA_WORDS * 4u) return 1;
    *out = mem[(addr - AREA_BASE) / 4u];
    return 0;
}

static int m_program(uint32_t addr, uint32_t val)
{
    if (prog_fail) return 1;
    if (addr < AREA_BASE || addr >= AREA_BASE + AREA_WORDS * 4u) return 1;
    uint32_t *p = &mem[(addr - AREA_BASE) / 4u];
    if ((*p & val) != val) return 1;      /* cannot rise erased bits */
    *p &= val;
    return 0;
}

static int m_erase(uint32_t any_addr)
{
    (void)any_addr;
    memset(mem, 0xFF, sizeof mem);
    return 0;
}

/* [5]: slot0 range always fails to program */
static int fail_slot0_program(uint32_t addr, uint32_t val)
{
    return (addr < AREA_BASE + SLOT_SIZE) ? 1 : m_program(addr, val);
}

static const gw_flash_ops OPS = { m_read, m_program, m_erase };

static uint32_t rnd_state = 0x58585858u;
static uint32_t rnd(void)
{
    rnd_state ^= rnd_state << 13; rnd_state ^= rnd_state >> 17;
    rnd_state ^= rnd_state << 5;  return rnd_state;
}

static int fails;
#define CHECK(cond, msg) do { if (!(cond)) { \
    printf("  [FAIL] %s (line %d)\n", msg, __LINE__); fails++; } } while (0)

/* build a record image by hand — mirrors slots.c v2 layout:
 * header + blob + pad-to-word (INSIDE crc) + crc word */
static uint32_t build_img(uint8_t *img, uint32_t seq, const uint8_t *b, uint16_t len)
{
    uint32_t o = 0;
    uint32_t magic = GW_SLOT_MAGIC;
    for (int i = 0; i < 4; i++) img[o++] = (uint8_t)(magic >> (8 * i));
    for (int i = 0; i < 4; i++) img[o++] = (uint8_t)(seq >> (8 * i));
    img[o++] = (uint8_t)(len & 0xFF); img[o++] = (uint8_t)(len >> 8);
    img[o++] = 0; img[o++] = 0;
    for (uint16_t i = 0; i < len; i++) img[o++] = b[i];
    while (o & 3u) img[o++] = 0;                 /* pad inside crc (v2) */
    uint32_t c = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < o; i++) {
        c ^= img[i];
        for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    c ^= 0xFFFFFFFFu;
    for (int i = 0; i < 4; i++) img[o++] = (uint8_t)(c >> (8 * i));
    return o;   /* already word-aligned */
}

static void prog_img(uint32_t addr, const uint8_t *img, uint32_t n)
{
    for (uint32_t i = 0; i < n; i += 4) {
        uint32_t w = (uint32_t)img[i] | ((uint32_t)img[i+1] << 8) |
                     ((uint32_t)img[i+2] << 16) | ((uint32_t)img[i+3] << 24);
        if (m_program(addr + i, w) != 0) { printf("  [FAIL] prog_img\n"); fails++; }
    }
}

int main(void)
{
    gw_slots_cfg c = { AREA_BASE, SLOT_SIZE, (int)SLOT_CNT, &OPS };
    uint8_t blob[GW_SLOT_MAXLEN], out[GW_SLOT_MAXLEN];
    uint32_t seq, off;
    uint16_t len;

    /* [1] empty area */
    printf("[1] empty area\n");
    CHECK(gw_slots_pick(&c, &off, &seq, out, &len) == 1, "pick on empty must fail");

    /* [2] single write -> slot0, readback */
    printf("[2] single write\n");
    for (int i = 0; i < 40; i++) blob[i] = (uint8_t)rnd();
    CHECK(gw_slots_write(&c, 1, blob, 40) == 0, "write seq=1");
    CHECK(gw_slots_pick(&c, &off, &seq, out, &len) == 0, "pick after write");
    CHECK(seq == 1 && len == 40 && off == AREA_BASE, "seq/len/off slot0");
    CHECK(memcmp(out, blob, 40) == 0, "blob roundtrip");

    /* [3] cross-slot newest + wrap */
    printf("[3] cross-slot newest + wrap\n");
    CHECK(gw_slots_write(&c, 5, blob, 40) == 0, "rewrite seq=5");
    {
        uint8_t img[GW_SLOT_HDR + 16 + 4], b2[16];
        for (int i = 0; i < 16; i++) b2[i] = (uint8_t)rnd();
        prog_img(AREA_BASE + SLOT_SIZE, img,
                 build_img(img, 10, b2, 16));
        CHECK(gw_slots_pick(&c, &off, &seq, out, &len) == 0, "pick cross");
        CHECK(seq == 10 && off == AREA_BASE + SLOT_SIZE, "newest is slot1");
        CHECK(len == 16 && memcmp(out, b2, 16) == 0, "blob from slot1 (no clobber)");
    }
    {   /* wrap pair: 0x7FFFFFFF vs 0x80000001 */
        uint8_t img[GW_SLOT_HDR + 12 + 4];   /* 12+9+pad3+crc4 = 28 B */
        memset(&mem[0], 0xFF, SLOT_SIZE);          /* wipe slot0 (bytes!) */
        prog_img(AREA_BASE, img, build_img(img, 0x7FFFFFFFu, blob, 8));
        memset(&mem[SLOT_SIZE / 4], 0xFF, SLOT_SIZE);   /* wipe slot1 */
        prog_img(AREA_BASE + SLOT_SIZE, img, build_img(img, 0x80000001u, blob, 9));
        CHECK(gw_slots_pick(&c, &off, &seq, out, &len) == 0, "pick wrap");
        CHECK(seq == 0x80000001u, "wrap comparison (signed diff)");
        CHECK(len == 9, "wrap blob len");
    }

    /* [4] crc corruption of newest -> fallback to older */
    printf("[4] crc-corrupted newest falls back\n");
    {
        uint8_t img[GW_SLOT_HDR + 16 + 4];
        uint32_t n;
        CHECK(gw_slots_write(&c, 5, blob, 40) == 0, "fresh slot0 seq=5");
        n = build_img(img, 10, blob, 16);
        img[n - 1] ^= 0xFF;                                 /* break stored crc */
        memset(&mem[SLOT_SIZE / 4], 0xFF, SLOT_SIZE);       /* wipe slot1 */
        prog_img(AREA_BASE + SLOT_SIZE, img, n);
        CHECK(gw_slots_pick(&c, &off, &seq, out, &len) == 0, "fallback pick");
        CHECK(seq == 5 && off == AREA_BASE, "older slot wins");
        CHECK(len == 40, "fallback blob len");
    }

    /* [5] program failure on slot0 -> fallback to slot1 */
    printf("[5] program-failure fallback\n");
    {
        static gw_flash_ops ops2;
        ops2 = OPS;
        ops2.program_word = fail_slot0_program;
        gw_slots_cfg c2 = { AREA_BASE, SLOT_SIZE, (int)SLOT_CNT, &ops2 };
        CHECK(gw_slots_write(&c2, 7, blob, 12) == 0, "write via slot1");
        CHECK(gw_slots_pick(&c2, &off, &seq, out, &len) == 0, "pick via slot1");
        CHECK(seq == 7 && off == AREA_BASE + SLOT_SIZE, "slot1 addressable");
    }

    /* [6] rejects */
    printf("[6] rejects\n");
    CHECK(gw_slots_write(&c, 1, blob, 0) == 1, "len=0 rejected");
    CHECK(gw_slots_write(&c, 1, blob, (uint16_t)(GW_SLOT_MAXLEN + 1)) == 1,
          "len>MAX rejected");

    /* [7] fuzz: 2000 write/pick cycles, corruption every 7th */
    printf("[7] fuzz 2000 cycles\n");
    int corrupted = 0;
    for (int it = 0; it < 2000; it++) {
        uint16_t L = (uint16_t)(1 + rnd() % GW_SLOT_MAXLEN);
        uint32_t S = rnd();
        for (uint16_t i = 0; i < L; i++) blob[i] = (uint8_t)rnd();
        if (gw_slots_write(&c, S, blob, L) != 0) {
            printf("  [FAIL] fuzz write at %d\n", it); fails++; break;
        }
        int smashed_slot = -1;
        if (it % 7 == 0) {                    /* one tracked smash per cycle */
            smashed_slot = (int)(rnd() % 2);
            uint32_t widx = (rnd() % (SLOT_SIZE / 4)) +
                            (uint32_t)smashed_slot * (SLOT_SIZE / 4);
            mem[widx] &= ~(1u << (rnd() % 32));
            corrupted++;
        }
        {
            /* Model: write() erases the area and programs slot0 with the
             * NEW record (slot1 stays erased; the program-failure fallback
             * is covered by phase [5]). The tracked smash lands AFTER the
             * write: slot0 -> crc must fail (pick rc=1, allowed); slot1
             * (erased area) -> pick must return the new record intact. */
            int rc = gw_slots_pick(&c, &off, &seq, out, &len);
            if (rc != 0 && smashed_slot != 0) {
                printf("  [FAIL] fuzz pick at %d (smashed=%d)\n",
                       it, smashed_slot); fails++; break;
            }
            if (rc == 0 && smashed_slot == 0) {
                /* verify it returned the NEW record, not stale garbage */
                if (seq != S || len != L || memcmp(out, blob, L) != 0) {
                    printf("  [FAIL] fuzz stale-at-280-like at %d "
                           "(seq=%u exp=%u)\n", it, seq, S);
                    fails++; break;
                }
            }
            if (rc == 0 && (seq != S || len != L || memcmp(out, blob, L) != 0)) {
                printf("  [FAIL] fuzz mismatch at %d (seq=%u len=%u)\n",
                       it, seq, len);
                fails++; break;
            }
        }
    }
    printf("  fuzz ok (corruptions injected: %d)\n", corrupted);


    printf(fails ? "RESULT: FAIL (%d)\n" : "RESULT: PASS (7 phases)\n", fails);
    return fails != 0;
}
