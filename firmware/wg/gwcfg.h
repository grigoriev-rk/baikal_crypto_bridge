#pragma once
/*
 * gwcfg.h — кодек конфиг-канала платы (Этап 4, № 58).
 *
 * Wire-формат ЗЕРКАЛЕН server/gwcfg_pb.py (проверяется кросс-тестом
 * tests/test_gwcfg.c + server/tools_gwcfg_cross.py): вердикты АРМ и МК
 * обязаны совпадать бит-в-бит.
 *
 * Сообщения protobuf (config_formats.md разд. 2–3):
 *   GatewayConfig   (АРМ → МК): version=1 varint(1), Endpoint source LEN(2),
 *                   eth1/eth2/mask fixed32(3..5), Server LEN(6),
 *                   Flow LEN(7), Mode LEN(8).
 *   ConfigResponse  (МК → АРМ): status varint(1), pub_key LEN(2),
 *                   fingerprint LEN(3), crc fixed32(4), build_id LEN(5).
 *
 * Правила декодирования (= python):
 *   неизвестное поле/чужой wire-тип/усечение/поле 0 -> ошибка ФОРМАТА (2);
 *   версия != 1 (в т.ч. отсутствующая = 0)          -> ВЕРСИЯ (1);
 *   если была испорчена версия И структура          -> ВЕРСИЯ (1) (как python:
 *   GwcfgError(1 if version_bad else 2));
 *   отсутствующий bool = false (proto3; пустой submessage mode не мержить
 *   с текущей конфигурацией — ловлено тестом № 58 фазой [7]).
 *
 * Кадр канала Socket 7 (TCP): [len u32 LE][payload <= 1024][crc32 u32 LE],
 * crc32 = IEEE (zlib.crc32): init/xorout 0xFFFFFFFF, poly 0xEDB88320.
 *
 * Freestanding C99: без libc (кроме stdint/stddef); вся память — на стеке
 * вызывающего; статических буферов НЕТ (RAM платы 90%+, № 53).
 */
#include <stdint.h>
#include <stddef.h>

#define GWCFG_MAX_PAYLOAD 1024u
#define GWCFG_VERSION 1u

/* ConfigResponse.status (словарь config_formats.md) */
#define GWCFG_OK 0u
#define GWCFG_BAD_VERSION 1u
#define GWCFG_BAD_FORMAT 2u
#define GWCFG_WRITE_ERR 3u
#define GWCFG_CLOSED 4u
#define GWCFG_BAD_MAC 5u

/* исходы разбора кадра */
#define GWCFG_FRAME_DONE 1
#define GWCFG_FRAME_MORE 0
#define GWCFG_FRAME_BAD (-1)

typedef struct {
    /* source (без ip, если поле отсутствовало: src_port=0, ip пустая) */
    char src_ip[16];         /* "10.50.1.100" */
    uint32_t src_udp_port;
    uint8_t src_mac[6];
    uint8_t src_mac_len;     /* 0..6 (python принимает любую длину LEN) */
    char eth1_ip[16];
    char eth2_ip[16];
    char mask_ip[16];
    /* server */
    char srv_ip[16];
    uint32_t srv_data_port;
    uint32_t srv_wg_port;
    uint8_t srv_wg_pub_key[33];  /* K_pub_GS: 33 Б (0x02|0x03 + X), № 70 */
    uint8_t srv_key_len;     /* 0..33 (длиннее — лишнее игнорируется) */
    /* flow */
    uint32_t flow_mtu;
    uint32_t flow_pps_limit;
    /* mode: proto3, отсутствующее = false */
    uint8_t passthrough_enabled;
    uint8_t dev_mode;
    uint32_t version;
} gwcfg_cfg_t;

typedef struct {
    uint8_t hdr[4];
    uint8_t pay[GWCFG_MAX_PAYLOAD];
    uint8_t crcb[4];
    uint16_t plen;
    uint16_t got;
    uint8_t stage;           /* 0: hdr, 1: payload, 2: crc */
} gwcfg_frame_t;

/* ---------- конфиг ----------

 * Все три функции возвращают 0 при успехе, -1 при ошибке (не влезло в cap /
 * кривой IP-литерал). Текст ошибок не предусмотрен — код возврата только. */
int gwcfg_decode_config(const uint8_t *buf, size_t len, gwcfg_cfg_t *out);
int gwcfg_encode_config(uint8_t *out, size_t cap, const gwcfg_cfg_t *cfg);
int gwcfg_encode_response(uint8_t *out, size_t cap, uint32_t status,
                          const uint8_t *pub_key, size_t pub_len,
                          const uint8_t *fingerprint, uint32_t crc,
                          const char *build_id);

/* ---------- кадр ---------- */

void gwcfg_frame_init(gwcfg_frame_t *f);
/* Скармливает n байт; при завершении кадра *payload и *plen указывают на
 * полезную нагрузку внутри f (валидна до следующего feed). */
int gwcfg_frame_feed(gwcfg_frame_t *f, const uint8_t *d, size_t n,
                     const uint8_t **payload, size_t *plen);

/* Сборка кадра в out (нужно len+8 байт cap); возвращает полную длину или -1. */
int gwcfg_frame_build(uint8_t *out, size_t cap,
                      const uint8_t *payload, size_t len);

/* CRC32 IEEE (= zlib.crc32). */
uint32_t gwcfg_crc32(const uint8_t *d, size_t n);
