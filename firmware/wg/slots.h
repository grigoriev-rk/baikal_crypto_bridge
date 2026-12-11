/**
 * @file slots.h
 * @brief Persistent key/config slots in eFlash main array (transport-agnostic).
 *
 * Record layout v2 (little-endian, ALL fields word-aligned by construction):
 *   u32 magic ('BSL1'); u32 seq (monotonic); u16 len; u16 flags(0);
 *   u8 blob[len]; u8 pad[0..3] zeros UP TO word boundary;
 *   u32 crc32 over ALL preceding bytes incl. pad (IEEE, poly 0xEDB88320).
 * Total record size is always a multiple of 4, so every word access —
 * including the stored CRC — is aligned (eFlash HAL reads words only).
 *
 * The whole slot area must fit into ONE hardware erase unit. Both slots are
 * placed within the first bytes of the area; erase granularity of the real
 * eFlash is unknown (not documented in SDK), so after every erase ALL slots
 * are considered invalid until reprogrammed. Every operation is recoverable
 * by DFU re-flash (main array only, NVR/OTP never touched).
 *
 * Freestanding C99: stdint/stddef only, all state on caller's stack.
 */
#ifndef GW_SLOTS_H
#define GW_SLOTS_H

#include <stdint.h>
#include <stddef.h>

#define GW_SLOT_MAGIC   0x314C5342UL  /* 'BSL1' little-endian */
#define GW_SLOT_MAXLEN  512
#define GW_SLOT_HDR     12            /* magic + seq + len + flags */

typedef struct {
    /* all return 0 on success, non-zero on failure */
    int (*read_word)(uint32_t addr, uint32_t *out);
    int (*program_word)(uint32_t addr, uint32_t val);
    int (*erase_sector)(uint32_t any_addr_in_erase_unit);
} gw_flash_ops;

typedef struct {
    uint32_t base;              /* slot area base address */
    uint32_t slot_size;         /* per-slot stride, multiple of 4 */
    int      slot_cnt;          /* alternating slots in the area */
    const gw_flash_ops *ops;
} gw_slots_cfg;

/* Find newest valid record: returns 0 and fills outputs on success. */
int gw_slots_pick(const gw_slots_cfg *c, uint32_t *out_off,
                  uint32_t *out_seq, uint8_t *out_blob, uint16_t *out_len);

/* Erase the area and persist a new record. Returns 0 on success
 * (verified by readback), 1 if both slots failed verification. */
int gw_slots_write(const gw_slots_cfg *c, uint32_t seq,
                   const uint8_t *blob, uint16_t len);

#endif /* GW_SLOTS_H */
