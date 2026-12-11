// wgserver_main.go — минимальный UDP-пир RU-WireGuard (ОТВЕТЧИК) для
// интероп-теста M2c: наш C-клиент (firmware/wg) устанавливает сессию
// и обменивается транспортом типа 4 с эталонными криптопакетами
// bi-zone/ruwireguard-go.
//
// Это не полноценный device/ (нет TUN/cookie/uapi/timers): тестируются
// ровно те уровни, которые реализует наш шлюз — форматы сообщений,
// вывод ключей хендшейка и транспорт counter+MGM (роль TUN у шлюза
// играет приёмный UDP-сокет).
//
// Запуск (из корня клона ruwireguard-go, куда скопирован как wgserver/main.go):
//   go run ./wgserver -l 127.0.0.1:55555 -priv <hex32> -peer <hex33>
package main

import (
	"crypto/hmac"
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"flag"
	"fmt"
	"math/big"
	"net"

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

var zeroNonce [16]byte

func hash256(data ...[]byte) [32]byte {
	h := gost34112012256.New()
	for _, d := range data {
		h.Write(d)
	}
	var out [32]byte
	h.Sum(out[:0])
	return out
}

func mixHash(h *[32]byte, data []byte) { *h = hash256(h[:], data) }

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

func aeadSeal(key, aad, pt []byte) []byte {
	c, err := gosthopper.NewCipher(key)
	if err != nil {
		panic(err)
	}
	a, _ := mgm.NewMGM(c)
	return a.Seal(make([]byte, 0, len(pt)+16), zeroNonce[:], pt, aad)
}

func aeadOpen(key, aad, ct []byte) ([]byte, bool) {
	c, err := gosthopper.NewCipher(key)
	if err != nil {
		panic(err)
	}
	a, _ := mgm.NewMGM(c)
	out, err := a.Open(make([]byte, 0, len(ct)), zeroNonce[:], ct, aad)
	if err != nil {
		return nil, false
	}
	return out, true
}

func mac1KeyOf(pub33 []byte) [32]byte { return hash256([]byte(labelMAC1), pub33) }

func addMAC1(msg []byte, key [32]byte) {
	m := hmac.New(gost34112012256.New, key[:])
	m.Write(msg[:len(msg)-64])
	copy(msg[len(msg)-64:len(msg)-32], m.Sum(nil))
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

var curve = gost3410.CurveIdtc26gost34102012256paramSetA()

/* --- keypair + окно anti-replay (алгоритм как в firmware/wg/wg_replay.c) --- */
type keypair struct {
	send        [32]byte
	recv        [32]byte
	localIdx    uint32
	remoteIdx   uint32
	sendCounter uint64
	last        uint64
	bits        [2048 / 8]byte
	valid       bool
}

func replayCheck(kp *keypair, c uint64) bool {
	test := func(i uint64) bool { return kp.bits[i>>3]>>(i&7)&1 == 1 }
	set := func(i uint64) { kp.bits[i>>3] |= 1 << (i & 7) }
	clear := func(i uint64) { kp.bits[i>>3] &^= 1 << (i & 7) }
	shift := func(n uint64) {
		if n >= 2048 {
			kp.bits = [2048 / 8]byte{}
			return
		}
		for i := int64(2047); i >= 0; i-- {
			if uint64(i) >= n && test(uint64(i)-n) {
				set(uint64(i))
			} else {
				clear(uint64(i))
			}
		}
	}
	if c > kp.last {
		if c-kp.last >= 2048 {
			kp.bits = [2048 / 8]byte{}
			kp.last = c
			set(0)
			return true
		}
		shift(c - kp.last)
		kp.last = c
		set(0)
		return true
	}
	idx := kp.last - c
	if idx >= 2048 {
		return false
	}
	if test(idx) {
		return false
	}
	set(idx)
	return true
}

var kp keypair

func handleInitiation(msg []byte, addr *net.UDPAddr, conn *net.UDPConn,
	prvBw []byte, ownPub []byte, pubA []byte) {
	if len(msg) < 182 {
		return
	}
	/* MAC1 входящего — по СВОЕМУ публичному (cookieChecker.Init) */
	mk := mac1KeyOf(ownPub)
	m := hmac.New(gost34112012256.New, mk[:])
	m.Write(msg[:118])
	if hex.EncodeToString(m.Sum(nil)) != hex.EncodeToString(msg[118:150]) {
		fmt.Println("[srv] MAC1 fail")
		return
	}
	hashB := hash256([]byte(noiseConstruction))
	hashB = hash256(hashB[:], []byte(wgIdentifier))
	chainB := hash256([]byte(noiseConstruction))
	mixHash(&hashB, ownPub)
	ephA := msg[8:41]
	idxA := binary.LittleEndian.Uint32(msg[4:8])
	mixHash(&hashB, ephA)
	mixKey(&chainB, ephA)
	var key [32]byte
	ssB1 := sharedSecret(prvBw, ephA)
	kdf2(&chainB, &key, chainB[:], ssB1)
	opened, ok := aeadOpen(key[:], hashB[:], msg[41:90])
	if !ok || string(opened) != string(pubA) {
		fmt.Println("[srv] static open fail / chuzhoi pir")
		return
	}
	mixHash(&hashB, msg[41:90])
	ssBPre := sharedSecret(prvBw, pubA)
	kdf2(&chainB, &key, chainB[:], ssBPre)
	ts, ok := aeadOpen(key[:], hashB[:], msg[90:118])
	if !ok {
		fmt.Println("[srv] ts open fail")
		return
	}
	mixHash(&hashB, msg[90:118])

	/* response: свежая эфемерная пара */
	prvBe, xBe, yBe, _ := gost3410.GenerateKey(curve, rand.Reader)
	pubBe := gost3410.MarshalCompressed(curve, xBe, yBe)
	mixHash(&hashB, pubBe)
	mixKey(&chainB, pubBe)
	ssB2 := sharedSecret(prvBe, ephA)
	mixKey(&chainB, ssB2)
	ssB3 := sharedSecret(prvBe, pubA)
	mixKey(&chainB, ssB3)
	var tau [32]byte
	var zeroPsk [32]byte
	kdf3(&chainB, &tau, &key, chainB[:], zeroPsk[:]) /* PSK = 32 нулевых байта (как в C/diffgen) */
	mixHash(&hashB, tau[:])
	emptyTag := aeadSeal(key[:], hashB[:], nil)
	mixHash(&hashB, emptyTag)

	idxB := make([]byte, 4)
	rand.Read(idxB)
	resp := make([]byte, 0, 125)
	resp = binary.LittleEndian.AppendUint32(resp, 2)
	resp = binary.LittleEndian.AppendUint32(resp, binary.LittleEndian.Uint32(idxB))
	resp = binary.LittleEndian.AppendUint32(resp, idxA)
	resp = append(resp, pubBe...)
	resp = append(resp, emptyTag...)
	resp = append(resp, make([]byte, 64)...)
	addMAC1(resp, mac1KeyOf(pubA)) /* получатель response — A */

	/* ключи: у ответчика send/recv симметрично инициатору */
	prk := kdf.KDFTree(chainB[:], []byte(kdfLabel2), nil, 64)
	kp = keypair{localIdx: binary.LittleEndian.Uint32(idxB), remoteIdx: idxA, valid: true}
	copy(kp.send[:], prk[32:64])
	copy(kp.recv[:], prk[:32])

	conn.WriteToUDP(resp, addr)
	fmt.Printf("[srv] handshake ok (idxA=%08x idxB=%08x) ts=%x\n", idxA, kp.localIdx, ts)
}

func main() {
	listen := flag.String("l", "127.0.0.1:55555", "listen addr")
	privHex := flag.String("priv", "", "32B hex static private (wire BE)")
	peerHex := flag.String("peer", "", "33B hex compressed peer pub")
	flag.Parse()
	prvBw, _ := hex.DecodeString(*privHex)
	pubA, _ := hex.DecodeString(*peerHex)
	xBs, yBs, err := curve.ScalarBaseMult(prvBw)
	if err != nil {
		panic(err)
	}
	ownPub := gost3410.MarshalCompressed(curve, xBs, yBs)

	addr, _ := net.ResolveUDPAddr("udp", *listen)
	conn, err := net.ListenUDP("udp", addr)
	if err != nil {
		panic(err)
	}
	fmt.Printf("[srv] listening %s ownPub=%x\n", *listen, ownPub)
	buf := make([]byte, 65535)
	for {
		n, from, err := conn.ReadFromUDP(buf)
		if err != nil {
			return
		}
		if n < 4 {
			continue
		}
		t := binary.LittleEndian.Uint32(buf[:4])
		switch t {
		case 1:
			handleInitiation(buf[:n], from, conn, prvBw, ownPub, pubA)
		case 4:
			if !kp.valid || n < 32 {
				continue
			}
			receiver := binary.LittleEndian.Uint32(buf[4:8])
			counter := binary.LittleEndian.Uint64(buf[8:16])
			if receiver != kp.localIdx {
				fmt.Println("[srv] data: chuzhoi receiver")
				continue
			}
			var nonce [16]byte
			binary.LittleEndian.PutUint64(nonce[8:], counter)
			var ad [12]byte
			binary.LittleEndian.PutUint32(ad[0:4], 4)
			binary.LittleEndian.PutUint32(ad[4:8], kp.remoteIdx)
			binary.LittleEndian.PutUint32(ad[8:12], kp.localIdx)
			c, _ := gosthopper.NewCipher(kp.recv[:])
			a, _ := mgm.NewMGM(c)
			pt, err := a.Open(make([]byte, 0, n), nonce[:], buf[16:n], ad[:])
			if err != nil {
				fmt.Println("[srv] data: tag fail")
				continue
			}
			if !replayCheck(&kp, counter) {
				fmt.Println("[srv] data: replay")
				continue
			}
			fmt.Printf("[srv] data recv counter=%d payload=%q\n", counter, string(pt))
			/* эхо тем же содержимым (уже дополнено до 16) */
			hdr := make([]byte, 16)
			binary.LittleEndian.PutUint32(hdr[0:4], 4)
			binary.LittleEndian.PutUint32(hdr[4:8], kp.remoteIdx)
			binary.LittleEndian.PutUint64(hdr[8:16], kp.sendCounter)
			var enonce [16]byte
			binary.LittleEndian.PutUint64(enonce[8:], kp.sendCounter)
			var ead [12]byte
			binary.LittleEndian.PutUint32(ead[0:4], 4)
			binary.LittleEndian.PutUint32(ead[4:8], kp.localIdx)
			binary.LittleEndian.PutUint32(ead[8:12], kp.remoteIdx)
			ce, _ := gosthopper.NewCipher(kp.send[:])
			ae, _ := mgm.NewMGM(ce)
			pkt := append(hdr, ae.Seal(nil, enonce[:], pt, ead[:])...)
			conn.WriteToUDP(pkt, from)
			kp.sendCounter++
		}
	}
}
