package main

import (
	"context"
	"net/netip"
	"slices"
	"sync"
	"time"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/common/dialer"
	"github.com/sagernet/sing-tun"
	"github.com/sagernet/sing/service"
)

const (
	pingTimeout = 4 * time.Second // столько ждёт ответа ping в Windows
	maxPings    = 64              // одновременных замеров, остальные запросы отбрасываются
	maxNames    = 256             // записей names, после которых удаляются устаревшие
)

// pinger — куда sing-tun отдаёт запросы ping. Маршрут — на каждый запрос: напрямую — настоящий ICMP через direct;
// в группу — замер по TCP (groupPing), xray ICMP не передаёт; отказ — «узел недоступен».
type pinger struct {
	r    *router
	busy chan struct{}

	mu      sync.Mutex
	returns []tun.Return
	groups  map[string]*groupPing
	// names — запросы напрямую по домену: ответ придёт с настоящего адреса, а программа ждёт с FakeIP.
	names map[pingKey]fakeAddr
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
