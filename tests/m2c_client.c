/* Веха M2c: живая UDP-сессия — наш C-инициатор против Go-ответчика
 * на эталонных примитивах (tools/wgserver_main.go) на loopback.
 * Запуск: m2c_client.exe <ip> <port> <prv32hex> <peerpub33hex> [count] [eph32hex] */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <stdint.h>
#include <time.h>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <sys/socket.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <sys/time.h>
#endif

#include "wg_handshake.h"
#include "wg_transport.h"

static int hex2bin(const char *h, uint8_t *out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned v;
        if (sscanf(h + 2 * i, "%2x", &v) != 1) return -1;
        out[i] = (uint8_t)v;
    }
    return 0;
}

/* TAI64N: secs = 0x400000000000000a + unix (BE), nano = ns & ~0xFFFFFF (BE).
 * Норматив: tai64n/tai64n.go эталона. */
static void tai64n_now(uint8_t out[12]) {
    struct timespec ts;
#if defined(CLOCK_REALTIME)
    clock_gettime(CLOCK_REALTIME, &ts);
#else
    timespec_get(&ts, TIME_UTC);
#endif
    uint64_t secs = 0x400000000000000aULL + (uint64_t)ts.tv_sec;
    uint32_t nano = (uint32_t)ts.tv_nsec & 0xFF000000u;
    for (int i = 0; i < 8; i++) out[i] = (uint8_t)(secs >> (56 - 8 * i));
    out[8]  = (uint8_t)(nano >> 24);
    out[9]  = (uint8_t)(nano >> 16);
    out[10] = (uint8_t)(nano >> 8);
    out[11] = (uint8_t)nano;
}

#ifdef _WIN32
typedef int socklen_t;
static void sock_init(void) { WSADATA w; WSAStartup(MAKEWORD(2, 2), &w); }
static void sock_done(void) { WSACleanup(); }
static void sock_close(int s) { closesocket(s); }
static double now_ms(clock_t t0, clock_t t1) {
    return (double)(t1 - t0) * 1000.0 / CLOCKS_PER_SEC;
}
#else
static void sock_init(void) {}
static void sock_done(void) {}
static void sock_close(int s) { close(s); }
static double now_ms(struct timespec t0, struct timespec t1) {
    return (t1.tv_sec - t0.tv_sec) * 1000.0 + (t1.tv_nsec - t0.tv_nsec) / 1e6;
}
#endif

int main(int argc, char **argv) {
    if (argc < 5) {
        fprintf(stderr, "usage: %s <ip> <port> <prv32hex> <peerpub33hex> [count] [eph32hex]\n",
                argv[0]);
        return 2;
    }
    const char *ip = argv[1];
    int port = atoi(argv[2]);
    int count = (argc > 5) ? atoi(argv[5]) : 100;
    if (count <= 0 || count > 10000) count = 100;

    uint8_t prv[32], peer[33], eph[32];
    if (hex2bin(argv[3], prv, 32) != 0) { fprintf(stderr, "bad prv\n"); return 2; }
    if (hex2bin(argv[4], peer, 33) != 0) { fprintf(stderr, "bad peer pub\n"); return 2; }
    if (argc > 6) {
        if (hex2bin(argv[6], eph, 32) != 0) { fprintf(stderr, "bad eph\n"); return 2; }
    } else {
        srand((unsigned)time(NULL));
        for (int i = 0; i < 32; i++) eph[i] = (uint8_t)(rand() & 0xFF);
    }

    sock_init();
    int s = (int)socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in srv;
    memset(&srv, 0, sizeof(srv));
    srv.sin_family = AF_INET;
    srv.sin_port = (uint16_t)htons((uint16_t)port);
#ifdef _WIN32
    inet_pton(AF_INET, ip, &srv.sin_addr);
    DWORD tmo = 3000;
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&tmo, sizeof(tmo));
#else
    inet_aton(ip, &srv.sin_addr);
    struct timeval tv = {3, 0};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
#endif

    wg_hs_ctx hs;
    if (wg_hs_init(&hs, prv, peer, NULL) != 0) { fprintf(stderr, "hs_init fail\n"); return 1; }
    wg_hs_set_ephemeral(&hs, eph);

    uint8_t ts[12];
    tai64n_now(ts);
    uint32_t my_idx = 0xC1000001u;
    uint8_t init_msg[182];
    if (wg_hs_create_initiation(&hs, my_idx, ts, init_msg) != 0) {
        fprintf(stderr, "create_initiation fail\n");
        return 1;
    }
    sendto(s, (const char *)init_msg, sizeof(init_msg), 0,
           (struct sockaddr *)&srv, sizeof(srv));

    uint8_t rbuf[1500];
    socklen_t slen = sizeof(srv);
    int rn = recvfrom(s, (char *)rbuf, sizeof(rbuf), 0, (struct sockaddr *)&srv, &slen);
    if (rn != WG_HS_MSG_RESP_SIZE) {
        fprintf(stderr, "no response (rn=%d)\n", rn);
        return 1;
    }
    if (wg_hs_consume_response(&hs, rbuf) != 0) {
        fprintf(stderr, "consume_response FAIL\n");
        return 1;
    }
    uint8_t send_k[32], recv_k[32];
    if (wg_hs_derive_keys(&hs, send_k, recv_k) != 0) {
        fprintf(stderr, "derive_keys fail\n");
        return 1;
    }
    wg_keypair kpa;
    wg_tr_keypair_init(&kpa, send_k, recv_k, my_idx, hs.remote_index);
    printf("[cli] handshake OK (remote_idx=%08x)\n", hs.remote_index);

    int echoed = 0;
    double rtt_sum = 0.0, rtt_max = 0.0;
    for (int i = 0; i < count; i++) {
        char payload[48], expect[48];
        int plen = snprintf(payload, sizeof(payload), "M2C-MSG-%05d-PAYLOAD", i);
        snprintf(expect, sizeof(expect), "M2C-MSG-%05d-PAYLOAD", i);
        uint8_t pkt[200], out[200];
        size_t n = 0, on = 0;
        if (wg_tr_seal(&kpa, (const uint8_t *)payload, (size_t)plen,
                       pkt, sizeof(pkt), &n) != 0) {
            fprintf(stderr, "seal fail\n");
            return 1;
        }
#ifdef _WIN32
        clock_t t0 = clock();
#else
        struct timespec t0, t1;
        clock_gettime(CLOCK_MONOTONIC, &t0);
#endif
        sendto(s, (const char *)pkt, (int)n, 0, (struct sockaddr *)&srv, sizeof(srv));
        rn = recvfrom(s, (char *)rbuf, sizeof(rbuf), 0, (struct sockaddr *)&srv, &slen);
#ifdef _WIN32
        clock_t t1 = clock();
#else
        clock_gettime(CLOCK_MONOTONIC, &t1);
#endif
        if (rn <= 0) {
            fprintf(stderr, "echo %d: timeout\n", i);
            continue;
        }
        double ms = now_ms(t0, t1);
        if (wg_tr_open(&kpa, rbuf, (size_t)rn, out, sizeof(out), &on, NULL) != 0) {
            fprintf(stderr, "echo %d: open FAIL\n", i);
            continue;
        }
        if (on < (size_t)plen || memcmp(out, expect, (size_t)plen) != 0) {
            fprintf(stderr, "echo %d: content mismatch\n", i);
            continue;
        }
        echoed++;
        rtt_sum += ms;
        if (ms > rtt_max) rtt_max = ms;
    }

    printf("[cli] RESULT sent=%d echoed=%d loss=%d rtt_avg=%.2fms rtt_max=%.2fms\n",
           count, echoed, count - echoed,
           echoed ? rtt_sum / echoed : 0.0, rtt_max);
    sock_close(s);
    sock_done();
    return echoed == count ? 0 : 1;
}
