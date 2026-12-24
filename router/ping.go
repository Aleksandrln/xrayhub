package main

import (
	"context"
	"crypto/tls"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"slices"
	"sync"
	"time"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/common/dialer"
	"github.com/sagernet/sing-tun"
	"github.com/sagernet/sing-tun/gtcpip/header"
	M "github.com/sagernet/sing/common/metadata"
	"github.com/sagernet/sing/service"
)

const (
	pingTimeout = 4 * time.Second // столько ждёт ответа ping в Windows
	pingIdle    = time.Minute     // соединение замера без запросов закрывается
	maxPings    = 64              // одновременных замеров, остальные запросы отбрасываются
	maxNames    = 256             // записей names, после которых удаляются устаревшие
	hopLimit    = 64
)

var pingPorts = map[string]string{"https": "443", "http": "80"} // тест подставляет свои

// pinger — куда sing-tun отдаёт запросы ping. Маршрут — на каждый запрос: напрямую — настоящий ICMP через direct;
// в группу — замер по TCP (groupPing), xray ICMP не передаёт; отказ — «узел недоступен».
type pinger struct {
	r    *router
	busy chan struct{}

	mu      sync.Mutex
	returns []tun.Return
	groups  map[string]*groupPing
	names   map[pingKey]fakeAddr // запросы напрямую по домену: ответ придёт с настоящего адреса, а программа ждёт с FakeIP
}

type pingKey struct {
	addr    netip.Addr
	id, seq uint16
}

type fakeAddr struct {
	addr netip.Addr
	at   time.Time
}

func newPinger(r *router) *pinger {
	return &pinger{r: r, busy: make(chan struct{}, maxPings), groups: map[string]*groupPing{},
		names: map[pingKey]fakeAddr{}}
}

func (p *pinger) AttachReturn(ret tun.Return) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if !slices.Contains(p.returns, ret) {
		p.returns = append(slices.Clone(p.returns), ret)
	}
	return nil
}

func (p *pinger) DetachReturn(ret tun.Return) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.returns = slices.DeleteFunc(slices.Clone(p.returns), func(x tun.Return) bool { return x == ret })
	return nil
}

// WritePackets — запросы из TUN; буферы пакетов sing-tun использует снова сразу после возврата.
func (p *pinger) WritePackets(packets [][]byte) error {
	for _, packet := range packets {
		e, ok := parseEcho(packet)
		if !ok {
			continue
		}
		host, dst := p.r.fakeDomain(e.dst), netip.AddrPortFrom(e.dst, 0)
		if host != "" {
			dst = netip.AddrPort{}
		}
		p.r.mu.Lock()
		v := p.r.decide(nil, host, dst)
		p.r.mu.Unlock()
		if v.Action == actionDirect && host == "" {
			p.writeDirect(packet)
			continue
		}
		select {
		case p.busy <- struct{}{}:
		default:
			continue
		}
		e.packet = slices.Clone(packet)
		go func() {
			defer func() { <-p.busy }()
			p.handle(e, host, v)
		}()
	}
	return nil
}

func (p *pinger) handle(e echoPacket, host string, v verdict) {
	switch v.Action {
	case actionBlock:
		p.deliver(unreachable(e))
	case actionDirect:
		p.directByName(e, host)
	case actionGroup:
		if host == "" {
			host = e.dst.String()
		}
		if p.group(v.Group).answers(host) {
			toReply(e)
			p.deliver(e.packet)
		}
	}
}

func (p *pinger) writeDirect(packet []byte) {
	out, _ := p.r.outbounds().Outbound(directTag)
	port, ok := out.(adapter.FlowOutbound)
	if !ok {
		return
	}
	err := port.AttachReturn(p)
	if err == nil {
		err = port.WritePackets([][]byte{packet})
	}
	if err != nil {
		p.r.logger.Debug("ping: ", err)
	}
}

func (p *pinger) directByName(e echoPacket, host string) {
	ctx, cancel := context.WithTimeout(p.r.ctx, pingTimeout)
	defer cancel()
	// Сервер DNS — как у direct: по правилам DNS домен снова получил бы FakeIP.
	options, err := dialer.NewDNSQueryOptions(ctx, nil, true)
	if err != nil {
		p.r.logger.Warn("ping ", host, ": ", err)
		return
	}
	addrs, _ := service.FromContext[adapter.DNSRouter](p.r.ctx).Lookup(ctx, host, options)
	i := slices.IndexFunc(addrs, func(a netip.Addr) bool { return a.Is4() == e.dst.Is4() })
	if i < 0 {
		return
	}
	now := time.Now()
	p.mu.Lock()
	if len(p.names) >= maxNames {
		for k, f := range p.names {
			if now.Sub(f.at) > pingTimeout {
				delete(p.names, k)
			}
		}
	}
	p.names[pingKey{addrs[i], e.id, e.seq}] = fakeAddr{e.dst, now}
	p.mu.Unlock()
	readdress(e.packet, e.src, addrs[i])
	p.writeDirect(e.packet)
}

func (p *pinger) ReturnHeadroom() int { return 0 }

// ReturnPackets — ответы на ping напрямую.
func (p *pinger) ReturnPackets(packets [][]byte) [][]byte {
	for _, packet := range packets {
		if e, ok := parseEcho(packet); ok {
			key := pingKey{e.src, e.id, e.seq}
			p.mu.Lock()
			fake, named := p.names[key]
			delete(p.names, key)
			p.mu.Unlock()
			if named {
				readdress(packet, fake.addr, e.dst)
			}
		}
		p.deliver(packet)
	}
	return nil
}

func (p *pinger) deliver(packet []byte) {
	p.mu.Lock()
	returns := p.returns
	p.mu.Unlock()
	for _, ret := range returns {
		n := ret.ReturnHeadroom()
		b := make([]byte, n+len(packet))
		copy(b[n:], packet)
		if len(ret.ReturnPackets([][]byte{b})) == 0 {
			return
		}
	}
}

func (p *pinger) group(id string) *groupPing {
	p.mu.Lock()
	defer p.mu.Unlock()
	g := p.groups[id]
	if g == nil {
		g = newGroupPing(p.r, id)
		p.groups[id] = g
	}
	return g
}

// drop закрывает соединения замеров групп: сервер группы сменился или её больше нет.
func (p *pinger) drop(match func(id string) bool) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for id, g := range p.groups {
		if match(id) {
			g.cancel()
			g.http.CloseIdleConnections()
			delete(p.groups, id)
		}
	}
}

// groupPing — замер задержки до адреса через группу: запрос HEAD по открытому соединению занимает столько же, сколько
// занял бы ping с сервера группы плюс путь до сервера. Первый запрос дольше: соединение ещё открывается.
type groupPing struct {
	ctx     context.Context
	cancel  context.CancelFunc
	http    *http.Transport
	schemes sync.Map // хост → схема, ответившая первой
}

func newGroupPing(r *router, id string) *groupPing {
	g := &groupPing{}
	g.ctx, g.cancel = context.WithCancel(r.ctx)
	g.http = &http.Transport{
		DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			out, err := r.exit(verdict{target: target{actionGroup, id}})
			if err != nil {
				return nil, err
			}
			return out.DialContext(ctx, network, M.ParseSocksaddr(addr))
		},
		TLSClientConfig:        &tls.Config{InsecureSkipVerify: true}, // важно только время ответа
		TLSHandshakeTimeout:    pingTimeout,
		IdleConnTimeout:        pingIdle,
		MaxIdleConnsPerHost:    1,
		DisableCompression:     true,
		MaxResponseHeaderBytes: 64 << 10,
	}
	return g
}

// answers ждёт ответа хоста: пока неизвестно, какой порт отвечает, — запросы сразу на оба.
func (g *groupPing) answers(host string) bool {
	ctx, cancel := context.WithTimeout(g.ctx, pingTimeout)
	defer cancel()
	schemes := []string{"https", "http"}
	if s, ok := g.schemes.Load(host); ok {
		schemes = []string{s.(string)}
	}
	results := make(chan string, len(schemes))
	for _, s := range schemes {
		go func() {
			if !g.request(ctx, s, host) {
				s = ""
			}
			results <- s
		}()
	}
	for range schemes {
		if s := <-results; s != "" {
			g.schemes.Store(host, s)
			return true
		}
	}
	g.schemes.Delete(host)
	return false
}

func (g *groupPing) request(ctx context.Context, scheme, host string) bool {
	u := url.URL{Scheme: scheme, Host: net.JoinHostPort(host, pingPorts[scheme]), Path: "/"}
	req, err := http.NewRequestWithContext(ctx, http.MethodHead, u.String(), nil)
	if err != nil {
		return false
	}
	req.Header.Set("User-Agent", "") // пустой не отправляется
	resp, err := g.http.RoundTrip(req)
	if err != nil {
		return false
	}
	resp.Body.Close()
	return true
}

// echoPacket — запрос или ответ ping; packet — пакет IP целиком.
type echoPacket struct {
	packet   []byte
	src, dst netip.Addr
	id, seq  uint16
}

func parseEcho(packet []byte) (echoPacket, bool) {
	switch header.IPVersion(packet) {
	case header.IPv4Version:
		ip := header.IPv4(packet)
		if !ip.IsValid(len(packet)) || ip.TransportProtocol() != header.ICMPv4ProtocolNumber ||
			len(ip.Payload()) < header.ICMPv4MinimumSize {
			return echoPacket{}, false
		}
		icmp := header.ICMPv4(ip.Payload())
		return echoPacket{packet, ip.SourceAddr(), ip.DestinationAddr(), icmp.Ident(), icmp.Sequence()},
			icmp.Type() == header.ICMPv4Echo || icmp.Type() == header.ICMPv4EchoReply
	case header.IPv6Version:
		ip := header.IPv6(packet)
		if !ip.IsValid(len(packet)) || ip.TransportProtocol() != header.ICMPv6ProtocolNumber ||
			len(ip.Payload()) < header.ICMPv6EchoMinimumSize {
			return echoPacket{}, false
		}
		icmp := header.ICMPv6(ip.Payload())
		return echoPacket{packet, ip.SourceAddr(), ip.DestinationAddr(), icmp.Ident(), icmp.Sequence()},
			icmp.Type() == header.ICMPv6EchoRequest || icmp.Type() == header.ICMPv6EchoReply
	}
	return echoPacket{}, false
}

// readdress меняет адреса пакета ICMP и пересчитывает контрольные суммы.
func readdress(packet []byte, src, dst netip.Addr) {
	if header.IPVersion(packet) == header.IPv4Version {
		ip := header.IPv4(packet)
		ip.SetSourceAddr(src)
		ip.SetDestinationAddr(dst)
		ip.SetChecksum(0)
		ip.SetChecksum(^ip.CalculateChecksum())
		icmp := header.ICMPv4(ip.Payload())
		icmp.SetChecksum(header.ICMPv4Checksum(icmp, 0))
		return
	}
	ip := header.IPv6(packet)
	ip.SetSourceAddr(src)
	ip.SetDestinationAddr(dst)
	icmp := header.ICMPv6(ip.Payload())
	icmp.SetChecksum(header.ICMPv6Checksum(header.ICMPv6ChecksumParams{
		Header: icmp, Src: ip.SourceAddressSlice(), Dst: ip.DestinationAddressSlice()}))
}

// toReply превращает запрос в ответ на него.
func toReply(e echoPacket) {
	if e.dst.Is4() {
		header.ICMPv4(header.IPv4(e.packet).Payload()).SetType(header.ICMPv4EchoReply)
	} else {
		header.ICMPv6(header.IPv6(e.packet).Payload()).SetType(header.ICMPv6EchoReply)
	}
	readdress(e.packet, e.dst, e.src)
}

// unreachable — ответ «узел недоступен» от имени адресата, с началом запроса внутри.
func unreachable(e echoPacket) []byte {
	if e.dst.Is4() {
		size := header.IPv4MinimumSize + header.ICMPv4MinimumSize
		inner := e.packet[:min(len(e.packet), header.IPv4MinimumProcessableDatagramSize-size)]
		b := append(make([]byte, size), inner...)
		header.IPv4(b).Encode(&header.IPv4Fields{TotalLength: uint16(len(b)), TTL: hopLimit,
			Protocol: uint8(header.ICMPv4ProtocolNumber)})
		icmp := header.ICMPv4(b[header.IPv4MinimumSize:])
		icmp.SetType(header.ICMPv4DstUnreachable)
		icmp.SetCode(header.ICMPv4HostUnreachable)
		readdress(b, e.dst, e.src)
		return b
	}
	size := header.IPv6MinimumSize + header.ICMPv6ErrorHeaderSize
	inner := e.packet[:min(len(e.packet), header.IPv6MinimumMTU-size)]
	b := append(make([]byte, size), inner...)
	header.IPv6(b).Encode(&header.IPv6Fields{PayloadLength: uint16(len(b) - header.IPv6MinimumSize),
		TransportProtocol: header.ICMPv6ProtocolNumber, HopLimit: hopLimit})
	icmp := header.ICMPv6(b[header.IPv6MinimumSize:])
	icmp.SetType(header.ICMPv6DstUnreachable)
	icmp.SetCode(header.ICMPv6AddressUnreachable)
	readdress(b, e.dst, e.src)
	return b
}
