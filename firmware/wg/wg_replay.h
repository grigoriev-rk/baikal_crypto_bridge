/* wg_replay.h — скользящее окно anti-replay WireGuard (2048 бит).
 * Норматив: whitepaper (Replay Attack Mitigation) + семантика
 * replay/replay.go wireguard-go: пакет принимается, если его counter
 * не старее окна и не повторяется; большой скачок переустанавливает окно.
 * Freestanding C99. */
#ifndef WG_REPLAY_H
#define WG_REPLAY_H

#include <stdint.h>
#include <stddef.h>

#define WG_REPLAY_WINDOW 2048

typedef struct {
    uint64_t last;                          /* самый новый принятый counter */
    uint8_t  bitmap[WG_REPLAY_WINDOW / 8];  /* бит k = counter (last - k) */
} wg_replay_ctx;

void wg_replay_reset(wg_replay_ctx *r);

/* 1 — пакет новый (принять, окно обновляется), 0 — повтор/устарел (отбросить).
 * Вызывать только ПОСЛЕ успешной проверки тега AEAD (как в эталоне:
 * фильтр обновляется лишь для аутентифицированных пакетов). */
int wg_replay_check(wg_replay_ctx *r, uint64_t counter);

#endif /* WG_REPLAY_H */
