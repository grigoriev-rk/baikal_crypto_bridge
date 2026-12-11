// diffgen_wghs — дифференциальный генератор векторов для tests/test_m2b2.c
// (веха M2b-2, хендшейк Noise IKpsk2-GOST, роль A=инициатор, B=ответчик).
//
// ПРОИСХОЖДЕНИЕ: примитивы — ЭТАЛОННЫЕ пакеты bi-zone/ruwireguard-go
// (gost34112012256, kdf, mgm, gosthopper, gost3410); последовательность шагов
// скопирована дословно из device/noise_protocol.go.
// Запуск из корня клона: go run ./diffgen_wghs
package main

import (
	"crypto/hmac"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"math/big"
	mrand "math/rand"

	"github.com/bi-zone/ruwireguard-go/crypto/gost/gost3410"
	"github.com/bi-zone/ruwireguard-go/crypto/gost/gost34112012256"
	"github.com/bi-zone/ruwireguard-go/crypto/gosthopper"
	"github.com/bi-zone/ruwireguard-go/crypto/kdf"
	"github.com/bi-zone/ruwireguard-go/crypto/mgm"
)

const (
	noiseConstruction = "Noise_IKpsk2_GC256A_GOST_R_341112_256_WITH_KUZNYECHIK_MGM"
	wgIdentifier      = "RU WireGuard v1 2020 zx2c4 Jason@zx2c4.com"
	labelMAC1         = "RU mac1---- 2020"
	kdfLabel2         = "KDF_GOST_R_3411_2012_256_LABEL_2"
	kdfLabel3         = "KDF_GOST_R_3411_2012_256_LABEL_3"
)

var (
	initialChainKey [32]byte
	initialHash     [32]byte
	zeroNonce       [16]byte
	curve           = gost3410.CurveIdtc26gost34102012256paramSetA()
)

func hash256(data ...[]byte) [32]byte {
	h := gost34112012256.New()
	for _, d := range data {
		h.Write(d)
	}
	var out [32]byte
	h.Sum(out[:0])
	return out
}

func init() {
	initialChainKey = hash256([]byte(noiseConstruction))
	initialHash = hash256(initialChainKey[:], []byte(wgIdentifier))
}

func mixHash(h *[32]byte, data []byte) {
	*h = hash256(h[:], data)
}

func mixKey(c *[32]byte, data []byte) {
	prk := kdf.KDFTree(c[:], []byte("KDF_GOST_R_3411_2012_256_LABEL_1"), data, 32)
	copy(c[:], prk)
}

func kdf2(t1, t2 *[32]byte, key, input []byte) {
	prk := kdf.KDFTree(key, []byte(kdfLabel2), input, 64)
	copy(t1[:], prk[:32])
	copy(t2[:], prk[32:64])
}

func kdf3(t1, t2, t3 *[32]byte, key, input []byte) {
	prk := kdf.KDFTree(key, []byte(kdfLabel3), input, 96)
	copy(t1[:], prk[:32])
	copy(t2[:], prk[32:64])
	copy(t3[:], prk[64:96])
}

func aeadSeal(key []byte, aad []byte, pt []byte) []byte {
	c, err := gosthopper.NewCipher(key)
	if err != nil {
		panic(err)
	}
	a, _ := mgm.NewMGM(c)
	out := make([]byte, 0, len(pt)+16)
	return a.Seal(out, zeroNonce[:], pt, aad)
}

func aeadOpen(key, aad, ct []byte) ([]byte, bool) {
	c, err := gosthopper.NewCipher(key)
	if err != nil {
		panic(err)
	}
	a, _ := mgm.NewMGM(c)
	pt := make([]byte, 0, len(ct))
	out, err := a.Open(pt, zeroNonce[:], ct, aad)
	if err != nil {
		return nil, false
	}
	return out, true
}

func mac1KeyOf(pub33 []byte) [32]byte {
	return hash256([]byte(labelMAC1), pub33)
}

func addMAC1(msg []byte, key [32]byte) {
	m := hmac.New(gost34112012256.New, key[:])
	m.Write(msg[:len(msg)-64])
	copy(msg[len(msg)-64:len(msg)-32], m.Sum(nil))
}

// tai64n из фиксированного unix-времени (как tai64n.stamp)
func tai64n(unix int64, nanos uint32) [12]byte {
	var ts [12]byte
	secs := uint64(0x400000000000000a) + uint64(unix)
	binary.BigEndian.PutUint64(ts[:8], secs)
	binary.BigEndian.PutUint32(ts[8:12], nanos&^uint32(0x1000000-1))
	return ts
}

func sharedSecret(prv32 []byte, peerPub33 []byte) []byte {
	x, y := gost3410.UnmarshalCompressed(curve, peerPub33)
	if x == nil {
		panic("unmarshal")
	}
	ss, err := curve.KEK2012256(prv32, x, y, big.NewInt(1))
	if err != nil {
		panic(err)
	}
	return ss
}

func main() {
	for seed := int64(0); seed < 3; seed++ {
		rng := mrand.New(mrand.NewSource(seed))
		prvAw, xAs, yAs, _ := gost3410.GenerateKey(curve, rng)
		prvBw, xBs, yBs, _ := gost3410.GenerateKey(curve, rng)
		pubA := gost3410.MarshalCompressed(curve, xAs, yAs)
		pubB := gost3410.MarshalCompressed(curve, xBs, yBs)
		prvAe, xAe, yAe, _ := gost3410.GenerateKey(curve, rng)
		prvBe, xBe, yBe, _ := gost3410.GenerateKey(curve, rng)
		pubAe := gost3410.MarshalCompressed(curve, xAe, yAe)
		pubBe := gost3410.MarshalCompressed(curve, xBe, yBe)
		idxA := rng.Uint32()
		idxB := rng.Uint32()
		ts := tai64n(1700000000, 123456789)
		var psk [32]byte

		// ===== A: CreateMessageInitiation =====
		hash := initialHash
		chain := initialChainKey
		mixHash(&hash, pubB)
		mixKey(&chain, pubAe)
		mixHash(&hash, pubAe)
		ss1 := sharedSecret(prvAe, pubB)
		var key [32]byte
		kdf2(&chain, &key, chain[:], ss1)
		staticEnc := aeadSeal(key[:], hash[:], pubA)
		mixHash(&hash, staticEnc)
		ssPre := sharedSecret(prvAw, pubB)
		kdf2(&chain, &key, chain[:], ssPre)
		tsEnc := aeadSeal(key[:], hash[:], ts[:])
		mixHash(&hash, tsEnc)
		init := make([]byte, 0, 182)
		init = binary.LittleEndian.AppendUint32(init, 1)
		init = binary.LittleEndian.AppendUint32(init, idxA)
		init = append(init, pubAe...)
		init = append(init, staticEnc...)
		init = append(init, tsEnc...)
		init = append(init, make([]byte, 64)...)
		// MAC1 по публичному ПОЛУЧАТЕЛЯ (peer.go: cookieGenerator.Init(pk=remote)):
		// для initiation получатель — B
		addMAC1(init, mac1KeyOf(pubB))
		// ===== B: ConsumeMessageInitiation + CreateMessageResponse =====
		hashB := initialHash
		mixHash(&hashB, pubB) // B.mixHash(свой публичный)
		mixHash(&hashB, pubAe)
		chainB := initialChainKey
		mixKey(&chainB, pubAe)
		ssB1 := sharedSecret(prvBw, pubAe)
		kdf2(&chainB, &key, chainB[:], ssB1)
		opened, ok := aeadOpen(key[:], hashB[:], staticEnc)
		if !ok || string(opened) != string(pubA) {
			panic("static open fail")
		}
		mixHash(&hashB, staticEnc)
		ssBPre := sharedSecret(prvBw, pubA)
		kdf2(&chainB, &key, chainB[:], ssBPre)
		_, ok = aeadOpen(key[:], hashB[:], tsEnc)
		if !ok {
			panic("ts open fail")
		}
		mixHash(&hashB, tsEnc)
		// response
		mixHash(&hashB, pubBe)
		mixKey(&chainB, pubBe)
		ssB2 := sharedSecret(prvBe, pubAe)
		mixKey(&chainB, ssB2)
		ssB3 := sharedSecret(prvBe, pubA)
		mixKey(&chainB, ssB3)
		var tau [32]byte
		kdf3(&chainB, &tau, &key, chainB[:], psk[:])
		mixHash(&hashB, tau[:])
		emptyTag := aeadSeal(key[:], hashB[:], nil)
		mixHash(&hashB, emptyTag)
		resp := make([]byte, 0, 125)
		resp = binary.LittleEndian.AppendUint32(resp, 2)
		resp = binary.LittleEndian.AppendUint32(resp, idxB)
		resp = binary.LittleEndian.AppendUint32(resp, idxA)
		resp = append(resp, pubBe...)
		resp = append(resp, emptyTag...)
		resp = append(resp, make([]byte, 64)...)
		// получатель response — A: MAC1 по pubA
		addMAC1(resp, mac1KeyOf(pubA))

		// ===== A: ConsumeMessageResponse + DeriveKeys =====
		mixHash(&hash, pubBe)
		mixKey(&chain, pubBe)
		ssA1 := sharedSecret(prvAe, pubBe)
		mixKey(&chain, ssA1)
		ssA2 := sharedSecret(prvAw, pubBe)
		mixKey(&chain, ssA2)
		var tauA [32]byte
		kdf3(&chain, &tauA, &key, chain[:], psk[:])
		mixHash(&hash, tauA[:])
		_, ok = aeadOpen(key[:], hash[:], emptyTag)
		if !ok {
			panic("empty tag fail")
		}
		mixHash(&hash, emptyTag)
		prk := kdf.KDFTree(chain[:], []byte(kdfLabel2), nil, 64)
		var sendKey, recvKey [32]byte
		copy(sendKey[:], prk[:32])
		copy(recvKey[:], prk[32:64])

		// ===== вывод =====
		fmt.Printf("SEED %d\n", seed)
		fmt.Println("idxA " + hex.EncodeToString(binary.LittleEndian.AppendUint32(nil, idxA)))
		fmt.Println("idxB " + hex.EncodeToString(binary.LittleEndian.AppendUint32(nil, idxB)))
		fmt.Println("prvA " + hex.EncodeToString(prvAw))
		fmt.Println("pubA " + hex.EncodeToString(pubA))
		fmt.Println("prvB " + hex.EncodeToString(prvBw))
		fmt.Println("pubB " + hex.EncodeToString(pubB))
		fmt.Println("ephA " + hex.EncodeToString(prvAe))
		fmt.Println("ts   " + hex.EncodeToString(ts[:]))
		fmt.Println("init " + hex.EncodeToString(init))
		fmt.Println("resp " + hex.EncodeToString(resp))
		fmt.Println("send " + hex.EncodeToString(sendKey[:]))
		fmt.Println("recv " + hex.EncodeToString(recvKey[:]))
	}
	fmt.Println("DIFFGEN-OK")
}



