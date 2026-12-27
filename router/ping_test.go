package main

import (
	"bytes"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/sagernet/sing-tun/gtcpip/header"
)

const testHeadroom = 4

// tunReturn — вместо sing-tun: принимает ответы на ping.
type tunReturn chan []byte

func (r tunReturn) ReturnHeadroom() int { return testHeadroom }

func (r tunReturn) ReturnPackets(packets [][]byte) [][]byte {
	for _, p := range packets {
		r <- slices.Clone(p[testHeadroom:])
	}
	return nil
}

func (r tunReturn) wait(timeout time.Duration) []byte {
	select {
	case p := <-r:
		return p
	case <-time.After(timeout):
		return nil
	}
}

func echoRequest(dst string, seq uint16) []byte {
	to, data := netip.MustParseAddr(dst), "ping data"
	var b []byte
	if to.Is4() {
		b = append(make([]byte, header.IPv4MinimumSize+header.ICMPv4MinimumSize), data...)
		header.IPv4(b).Encode(&header.IPv4Fields{TotalLength: uint16(len(b)), TTL: 64,
			Protocol: uint8(header.ICMPv4ProtocolNumber)})
		icmp := header.ICMPv4(b[header.IPv4MinimumSize:])
		icmp.SetType(header.ICMPv4Echo)
		icmp.SetIdent(7)
		icmp.SetSequence(seq)
		readdress(b, netip.IPv4Unspecified(), to)
		return b
	}
	b = append(make([]byte, header.IPv6MinimumSize+header.ICMPv6EchoMinimumSize), data...)
	header.IPv6(b).Encode(&header.IPv6Fields{PayloadLength: uint16(len(b) - header.IPv6MinimumSize),
		TransportProtocol: header.ICMPv6ProtocolNumber, HopLimit: 64})
	icmp := header.ICMPv6(b[header.IPv6MinimumSize:])
	icmp.SetType(header.ICMPv6EchoRequest)
	icmp.SetIdent(7)
	icmp.SetSequence(seq)
	readdress(b, netip.IPv6Unspecified(), to)
	return b
}

func checkSums(t *testing.T, packet []byte) {
	t.Helper()
	again := slices.Clone(packet)
	if header.IPVersion(packet) == header.IPv4Version {
		ip := header.IPv4(again)
		readdress(again, ip.SourceAddr(), ip.DestinationAddr())
	} else {
		ip := header.IPv6(again)
		readdress(again, ip.SourceAddr(), ip.DestinationAddr())
	}
	if !bytes.Equal(again, packet) {
		t.Errorf("контрольные суммы: % x", packet)
	}
}

func TestPingPackets(t *testing.T) {
	for _, dst := range []string{"10.1.2.3", "fd00::1"} {
		request := echoRequest(dst, 3)
		e, ok := parseEcho(slices.Clone(request))
		if !ok || e.dst.String() != dst || e.id != 7 || e.seq != 3 {
			t.Fatalf("%+v %v", e, ok)
		}
		denied := unreachable(e)
		checkSums(t, denied)
		if _, isEcho := parseEcho(denied); isEcho || !bytes.HasSuffix(denied, request) {
			t.Errorf("нет запроса внутри отказа: % x", denied)
		}
		toReply(e)
		checkSums(t, e.packet)
		reply, ok := parseEcho(e.packet)
		if !ok || reply.src.String() != dst || reply.id != 7 || reply.seq != 3 || !bytes.HasSuffix(e.packet, []byte("ping data")) {
			t.Errorf("ответ: %+v", reply)
		}
	}
}

func TestPingThroughGroup(t *testing.T) {
	const delay = 100 * time.Millisecond
	var opened, requests atomic.Int32
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		requests.Add(1)
		time.Sleep(delay)
		w.WriteHeader(http.StatusNotFound) // код ответа не важен
	}))
	server.Config.ConnState = func(_ net.Conn, s http.ConnState) {
		if s == http.StateNew {
			opened.Add(1)
		}
	}
	server.Start()
	defer server.Close()
	ports := pingPorts
	pingPorts = map[string]string{"https": "1", "http": server.URL[len("http://127.0.0.1:"):]} // на порту 1 никого
	defer func() { pingPorts = ports }()

	group, block := target{actionGroup, "g1"}, target{Action: actionBlock}
	st := state{HubPort: startHub(t), Groups: map[string]hubGroup{"g1": {User: user1}}, Others: group,
		Rules: []ruleSpec{{ID: "blocked", CIDRs: []string{"10.0.0.0/8"}, target: block}}}
	s, _ := startSession(t, st)
	back := make(tunReturn, 10)
	s.router.AttachReturn(back)
	seq := uint16(0)
	ping := func(dst string, timeout time.Duration) (echoPacket, bool, time.Duration) {
		seq++
		start := time.Now()
		s.router.WritePackets([][]byte{echoRequest(dst, seq)})
		packet := back.wait(timeout)
		e, ok := parseEcho(packet)
		return e, ok && e.seq == seq && e.src.String() == dst, time.Since(start)
	}

	for range 3 {
		if e, ok, took := ping("127.0.0.1", 3*time.Second); !ok || took < delay {
			t.Fatalf("ping через группу: %+v за %v", e, took)
		}
	}
	if opened.Load() != 1 || requests.Load() != 3 {
		t.Errorf("соединений %d, запросов %d — ждали 1 и 3", opened.Load(), requests.Load())
	}
	st.Groups = map[string]hubGroup{"g1": {User: user1, Rev: 1}}
	s.apply(st)
	if _, ok, _ := ping("127.0.0.1", 3*time.Second); !ok || opened.Load() != 2 {
		t.Errorf("после смены сервера группы: ответ %v, соединений %d — ждали 2", ok, opened.Load())
	}
	if e, ok, _ := ping("127.0.0.2", time.Second); ok {
		t.Errorf("на 127.0.0.2 никого, а ответ пришёл: %+v", e)
	}

	start := time.Now()
	s.router.WritePackets([][]byte{echoRequest("10.1.1.1", 1)})
	denied := back.wait(time.Second)
	if denied == nil || header.ICMPv4(header.IPv4(denied).Payload()).Type() != header.ICMPv4DstUnreachable {
		t.Errorf("блокировка: % x за %v", denied, time.Since(start))
	}
	st.Others = block
	s.apply(st)
	if _, ok, _ := ping("127.0.0.1", time.Second); ok {
		t.Error("«Все остальные» заблокированы, а ping отвечает")
	}
	st.Others = group
	s.apply(st)
	if _, ok, _ := ping("127.0.0.1", 3*time.Second); !ok {
		t.Error("блокировка снята, а тот же ping не отвечает")
	}
}
