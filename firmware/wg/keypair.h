/**
 * @file keypair.h
 * @brief Ключевая пара МК (№ 70/71): генерация, разбор, отпечаток.
 *
 * Дизайн (key_management.md разд. 2, уточнено № 71):
 *  - приватный ключ 32 Б (BE-скаляр), публичный 33 Б (ANSI X9.62 compressed);
 *  - хранение — ЕДИНЫЙ рекорд слотов вместе с конфигом:
 *      blob = [kp 65 Б] + [raw pb GatewayConfig],
 *    префикс kp присутствует, если пара готова. Различение с легаси-рекордом
 *    v14 (чистый pb) — по первому байту: compressed pub всегда 0x02|0x03,
 *    GatewayConfig всегда 0x08 (tag поля version, varint);
 *  - почему не отдельные блоки: gw_slots_write стирает ВСЮ область
 *    (гранулярность erase-единицы eFlash не документирована) — запись ключа
 *    в соседний блок стирала бы конфиг и наоборот; единый рекорд пишет
 *    конфиг и ключ атомарно одной записью;
 *  - энтропия инжектируется вызывателем (на плате — джиттер cycle CSR,
 *    временное решение, key_management.md разд. 6; в тестах — детерминир.);
 *  - до первого apply пара живёт только в ОЗУ (пишется вместе с конфигом);
 *    провал слотов не блокирует работу — АРМ увидит смену отпечатка в
 *    ConfigResponse после перезагрузки.
 *
 * Freestanding C99: stdint/stddef only, состояние на стеке вызывающего.
 */
#ifndef GW_KEYPAIR_H
#define GW_KEYPAIR_H

#include <stdint.h>
#include <stddef.h>

#define GWKP_PRV_LEN   32
#define GWKP_PUB_LEN   33     /* 0x02|0x03 + X_be */
#define GWKP_BLOB_LEN  65     /* [33 pub compressed][32 prv BE]; pub первым —
                               * blob[0] всегда 0x02/0x03, что различает
                               * рекорд с легаси (pb начинается с 0x08);
                               * паддинг до слова делает slots.c внутри CRC */

typedef struct {
    uint8_t  prv_be[GWKP_PRV_LEN];
    uint8_t  pub33[GWKP_PUB_LEN];
    uint8_t  have;      /* 1 после успешной загрузки/генерации */
    uint32_t seq;       /* seq рекорда слотов (диагностика) */
} gw_keypair_t;

/* Генерация: entropy32 -> Стрибог256 -> скаляр (BE); pub = g3410.
 * До 4 попыток (весь-нулевой скаляр/отказ pub — практически невозможно).
 * 0 — ok (kp->have = 1), -1 — энтропия/pub не удалась 4 раза. */
int gw_keypair_generate(void (*entropy32)(uint8_t out[32]), gw_keypair_t *kp);

/* Упаковка/разбор блока 65 Б. Разбор проверяет pub(prv) бит-в-бит —
 * защита от порчи любого из полей. 0 — ok, -1 — не сходится. */
void gwkp_pack(const gw_keypair_t *kp, uint8_t blob[GWKP_BLOB_LEN]);
int  gwkp_parse(const uint8_t blob[GWKP_BLOB_LEN], gw_keypair_t *kp);

/* Единый рекорд слотов. build: [kp 65 Б, если kp и kp->have] + [pb];
 * kp == NULL или !have — легаси-рекорд (чистый pb, формат v14).
 * 0 — ok (*out_len = длина), -1 — pb пуст или не влезло в cap. */
int gwkp_record_build(const gw_keypair_t *kp, const uint8_t *pb, size_t pb_len,
                      uint8_t *out, size_t cap, size_t *out_len);

/* Разбор рекорда: kp (может быть NULL — тогда префикс пропускается) и
 * указатель на pb ВНУТРИ blob (валиден до следующего вызова). Рекорд без
 * kp-префикса (первый байт не 0x02/0x03) — легаси: kp не трогается.
 * 0 — ok, -1 — pb отсутствует (пустой/порченый рекорд). */
int gwkp_record_parse(const uint8_t *blob, size_t len, gw_keypair_t *kp,
                      const uint8_t **pb, size_t *pb_len);

/* Отпечаток pub для ConfigResponse: Стрибог256(pub33) -> первые 8 Б. */
void gwkp_fingerprint(const gw_keypair_t *kp, uint8_t out8[8]);

#endif /* GW_KEYPAIR_H */
