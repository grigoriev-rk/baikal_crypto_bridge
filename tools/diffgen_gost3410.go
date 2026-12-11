// diffgen_gost3410.go — дифференциальный генератор векторов для tests/test_m2b1.c
// (веха M2b-1, VKO ГОСТ Р 34.10-2012, кривая id-tc26-gost-3410-2012-256-paramSetA).
//
// ПРОИСХОЖДЕНИЕ: использует ЭТАЛОННЫЙ пакет bi-zone/ruwireguard-go (GPLv3).
// Файл-оригинал лежит внутри клона: %LOCALAPPDATA%\baikal_tools\ruwireguard-go\
// ruwireguard-go-master\diffgen3410\main.go — запускать только оттуда:
//   go run ./diffgen3410
// Выход: 5 детерминированных наборов (seed 0..4, math/rand) → конвертер
// (python) превращает в tests/vectors_m2b1.h.
//
// ВАЖНО (семантика эталона):
//   * используется метод КРИВОЙ c.KEK2012256(prv_wire, x, y, ukm) — ровно как
//     в device/noise_ecdh.go; обёртка PrivateKey.KEK* разворачивает байты
//     ключа и для WG-хендшейка НЕ применяется;
//   * u = ukm*co, у paramSetA кофактор co = 4 (второе умножение всегда есть);
//   * NewUKM: значение ukm = raw, прочитанное little-endian;
//   * публичный ключ wire = MarshalCompressed: 0x02|0x03 + X_be (33 байта).
package main

import (
	"bytes"
	"encoding/hex"
	"fmt"
	"math/big"
	mrand "math/rand"

	"github.com/bi-zone/ruwireguard-go/crypto/gost/gost3410"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	c := gost3410.CurveIdtc26gost34102012256paramSetA()
	for seed := int64(0); seed < 5; seed++ {
		rng := mrand.New(mrand.NewSource(seed))
		prvAw, xA, yA, err := gost3410.GenerateKey(c, rng)
		must(err)
		prvBw, xB, yB, err := gost3410.GenerateKey(c, rng)
		must(err)
		pubA := gost3410.MarshalCompressed(c, xA, yA)
		pubB := gost3410.MarshalCompressed(c, xB, yB)

		// ukm = 1 (случай WG-хендшейка; u = 1*co = 4).
		// Ровно как device/noise_ecdh.go: метод КРИВОЙ, wire-байты как BE-скаляр
		kek1, err := c.KEK2012256(prvAw, xB, yB, big.NewInt(1))
		must(err)
		kek2, err := c.KEK2012256(prvBw, xA, yA, big.NewInt(1))
		must(err)
		if !bytes.Equal(kek1, kek2) {
			panic("kek asymmetric")
		}
		// случайный ukm (покрытие ветки ukm != 1)
		ukm8 := make([]byte, 8)
		_, err = rng.Read(ukm8)
		must(err)
		ukm := gost3410.NewUKM(ukm8)
		kekU1, err := c.KEK2012256(prvAw, xB, yB, ukm)
		must(err)
		kekU2, err := c.KEK2012256(prvBw, xA, yA, ukm)
		must(err)
		if !bytes.Equal(kekU1, kekU2) {
			panic("kekU asymmetric")
		}
		// roundtrip unmarshal -> marshal
		xx, yy := gost3410.UnmarshalCompressed(c, pubA)
		if xx == nil {
			panic("unmarshal failed")
		}
		pubAr := gost3410.MarshalCompressed(c, xx, yy)
		if !bytes.Equal(pubAr, pubA) {
			panic("roundtrip failed")
		}

		fmt.Printf("SEED %d\n", seed)
		fmt.Println("prvA " + hex.EncodeToString(prvAw))
		fmt.Println("pubA " + hex.EncodeToString(pubA))
		fmt.Println("prvB " + hex.EncodeToString(prvBw))
		fmt.Println("pubB " + hex.EncodeToString(pubB))
		fmt.Println("ukm  " + hex.EncodeToString(ukm8))
		fmt.Println("kek1 " + hex.EncodeToString(kek1))
		fmt.Println("kekU " + hex.EncodeToString(kekU1))
	}
	fmt.Println("DIFFGEN-OK")
}
