#pragma once
/*
 * gwctl.h — канал управления Шлюз <-> СШ ВНУТРИ WG-туннеля, C-сторона
 * платы (№ 60 протокол, № 62 реализация). Спека: config_formats.md разд. 6.
 *
 * Кадр (payload WG type-4 после расшифровки):
 *   [0xC2][ver=1][type][seq u32 LE][len u16 LE][JSON utf-8]
 *   заголовок 9 Б.
 *
 * ПРАВИЛО КОРРЕЛЯЦИИ (поймано тестом № 60): ответ (PONG/STATUS/ACK) обязан
 * нести в seq ЭХО seq команды, а не собственный счётчик.
 *
 * Типы: 0x01 HELLO, 0x02 TELEMETRY, 0x03 LOG (шлюз -> СШ);
 *       0x10 CMD_PING, 0x11 CMD_STATUS, 0x12 CMD_RECONFIG (СШ -> шлюз);
 *       0x20 PONG, 0x21 STATUS, 0x22 ACK (ответы).
 *
 * ЗЕРКАЛЬНО server/gwctl.py (кросс-тест tests/test_gwctl.c +
 * server/tools_gwctl_cross.py). Freestanding C99, память на стеке.
 */
#include <stdint.h>
#include <stddef.h>

#define GWCTL_MARK 0xC2u
#define GWCTL_VERSION 1u
#define GWCTL_HDR_SIZE 9u
#define GWCTL_MAX_JSON 1400u

#define GWCTL_T_HELLO 0x01u
#define GWCTL_T_TELEMETRY 0x02u
#define GWCTL_T_LOG 0x03u
#define GWCTL_T_CMD_PING 0x10u
#define GWCTL_T_CMD_STATUS 0x11u
#define GWCTL_T_CMD_RECONFIG 0x12u
#define GWCTL_T_PONG 0x20u
#define GWCTL_T_STATUS 0x21u
#define GWCTL_T_ACK 0x22u

typedef struct {
    uint8_t type;
    uint32_t seq;
    const uint8_t *json;        /* указатель внутрь входного буфера */
    size_t json_len;
} gwctl_frame_t;

/* 0 = ok (заполнен out), -1 = битый кадр (None в python-зеркале). */
int gwctl_parse(const uint8_t *d, size_t n, gwctl_frame_t *out);

/* Полный кадр; возвращает длину или -1 (не влез / payload велик). */
int gwctl_build(uint8_t *out, size_t cap, uint8_t type, uint32_t seq,
                const uint8_t *json, size_t json_len);

/* ---------- мини-конструктор JSON (для периодики/ответов платы) ---------- */

typedef struct {
    uint8_t *b;
    size_t cap;
    size_t n;
    int first;
} gwctl_json_t;

int gwctl_json_begin(gwctl_json_t *j, uint8_t *buf, size_t cap);
int gwctl_json_add_int(gwctl_json_t *j, const char *key, int64_t v);
int gwctl_json_add_str(gwctl_json_t *j, const char *key, const char *v);
/* Завершает объект; возвращает итоговую длину JSON или -1. */
int gwctl_json_end(gwctl_json_t *j);
