/* Векторы для test_m2b1.c — АВТОГЕНЕРИРОВАНО из эталона bi-zone/ruwireguard-go
 * (CurveIdtc26gost34102012256paramSetA, метод Curve.KEK2012256 как в noise_ecdh.go).
 * РУЧНАЯ ПРАВКА ЗАПРЕЩЕНА — перегенерировать tools/diffgen + конвертер. */

#ifndef VECTORS_M2B1_H
#define VECTORS_M2B1_H

#define G3410_VECTORS 5

typedef struct {
    const char *prv_a;   /* 32B hex, wire = BE-скаляр */
    const char *pub_a;   /* 33B hex, compressed */
    const char *prv_b;
    const char *pub_b;
    const char *ukm8;    /* 8B hex raw */
    const char *kek1;    /* ukm = 1 */
    const char *kek_u;   /* случайный ukm */
} g3410_vector_t;

static const g3410_vector_t G3410_V[G3410_VECTORS] = {
    { /* seed 0 */
        "750b2d4af4bd2ae8eea562f65ff94f6ec8735b0412ffd341c0fc2ffac2fd9401", "0205bf0826c6848fa9a048517190c947b65114ffb3394de9d7df720a2f27367fa7",
        "4ed6750878551451e1ec85e22e8978a1d40f855146390db1e09ea748af0d18fb", "022c2265a2ace4c48acc993ac9017d9824bbe2e2fcf1d9bd66a4940331c81fa6e2",
        "e2d3d0d0de6bf8f9", "c21d355ae8f117f73ac9a7c4e951b34c75772aee8b7574fd439c86d62179e1f2", "21b884246a9caf4647205252ce1bd73b146a8cd3b7b9f2632ca4670fbb3b2dab"
    },
    { /* seed 1 */
        "49c6e2d10704bb7b4d7c03104dc76695721d629a0f5f3f164f65822107fcfd52", "027d22692be810e05f815e75dabe255b376a00805429baafbf8781982f37ff3684",
        "99697f48392907a008d2ac22c4d29466cb397916001ee9d1860d1d68d85a8581", "02e028522bb166c8970ea5c0550e9faf35a98299ddd89bd757f2d568d6c00690d3",
        "eb9d18a44784045d", "4b3f6045323112cc7f0837ca3434d5ff3ed3a76e461227630eb572329416455e", "977e86088d32a2a22c1b8cd99ceec3114ec8c771abb94dc1bde8d189b0c2ae21"
    },
    { /* seed 2 */
        "8be116ca3aa6d8bef36a809728dc67d9db56ed4caac044316f69f9e2cb82822f", "032d8867bc714ec34404b3cff4e24063310ca7a06a6addb810b6c168d32193a4de",
        "b8213e776add09fe634384d0ba8f10666b02a03da270bd65cefe8c20dca06b68", "02200c357091a0cff4bc5d1a5b961d2ca21aa6cbf5faed043099fe3f28a4bd828c",
        "236a37f8283efb27", "642309725d008cc2fe4c9db0f15487f6501d161554f5363b55622eff7e793833", "ce070945f5448d12d8624f099ca64d2dbd68733cce277d0d86206b911c4e3e99"
    },
    { /* seed 3 */
        "eef64b435250fa2140d8fd9229e09e31f58d8967f931a504902864602be7fb85", "0207466db5f1da8b92736b6e398a685c46bdf77c3acc54ea4fca364fe89f1de746",
        "f79c7bb8757d0bdcfbdb5d49c1a3a8bcb1ac1b221c520a8a2bfc0914df5f4b21", "03b9799a3255219ffc55cc19f611e45d67b7061168dcb9693267506a890e24045b",
        "5860b72bbef59336", "5448de315717fd92c96f91cef4b18402ad7e21c3ae8118ac68c442be187062f8", "3b3bc52d9bc9d7ead1d5da7584711366ca9c38d3553802a26d208f34164d53f7"
    },
    { /* seed 4 */
        "41c0802d4fc21fc616d79a1f2e75b68e3ec211fed481ca00af26ce1d9c7d80e2", "03b96978c307480cd2c1d200a8af8f7b09b99540d6d9912ea2e7fc8471b1d03e02",
        "5fc3cd07913f093a6ae13d48da162c2a1974b1f942a5c90a9d6877f4c3a4b389", "022350e656d7e17d801edc865fdcd142c4a0010a2e1b5c74e9e2bed11079f0ff50",
        "97f4378037ad8aa1", "bbdd211d3caa2ae10a0be66a9bce2a9346a4bf4bf21328f7181557cc8b7ac267", "919917df74e8cbd246bc4596e3cf2f2f1f78a7f3f9253a4110a664813cf3e4e2"
    },
};

#endif /* VECTORS_M2B1_H */
