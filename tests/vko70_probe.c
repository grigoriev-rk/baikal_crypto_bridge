/* № 70 debug: VKO(GS_prv, remote_pub) на текущих исходниках — сравнение
 * с поведением DLL (ожидание: rc=0, ss != 0 для пира платы). */
#include <stdio.h>
#include <string.h>
#include "gost3410.h"

static int hex2bin(const char *h, unsigned char *o, int n) {
    for (int i = 0; i < n; i++) { unsigned v; if (sscanf(h + 2*i, "%2x", &v) != 1) return -1; o[i] = (unsigned char)v; }
    return 0;
}

int main(void) {
    const char *gs_prv = "4fb4c5e206e2e263696c75f3432f284e222c3bc88fec89d35b6b126fcef50654";
    const char *board  = "02d795b7c67a4e0fa45132dd4a7e9dcc26dfd5b1b312514ac1800abc4149b14a";
    const char *filegw = "027be8e890b12378f17e0080c00d13b040604c5860e8007ca07d0d681163990ad1";
    unsigned char prv[32], pub[33], ss[32];
    unsigned char ownpub[33];

    hex2bin(gs_prv, prv, 32);
    if (g3410_pubkey_from_private(prv, ownpub, &G3410_PARAMSET_A) != 0) { printf("own pub FAIL\n"); return 1; }
    printf("own pub: ");
    for (int i = 0; i < 33; i++) printf("%02x", ownpub[i]);
    printf("  (ожидался 037f098e...)\n");

    hex2bin(board, pub, 33);
    int rc = g3410_shared_secret(prv, pub, NULL, ss, &G3410_PARAMSET_A);
    printf("VKO(GS, BOARD): rc=%d ss=", rc);
    for (int i = 0; i < 8; i++) printf("%02x", ss[i]);
    printf("\n");

    hex2bin(filegw, pub, 33);
    rc = g3410_shared_secret(prv, pub, NULL, ss, &G3410_PARAMSET_A);
    printf("VKO(GS, fileGW): rc=%d ss=", rc);
    for (int i = 0; i < 8; i++) printf("%02x", ss[i]);
    printf("\n");
    return 0;
}