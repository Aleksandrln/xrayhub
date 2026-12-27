package main

import (
	"context"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"sync"
	"sync/atomic"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/adapter/outbound"
	"github.com/sagernet/sing-box/log"
	"github.com/sagernet/sing-box/option"
	R "github.com/sagernet/sing-box/route/rule"
	"github.com/sagernet/sing-tun"
	"github.com/sagernet/sing/common/buf"
	"github.com/sagernet/sing/common/bufio"
	M "github.com/sagernet/sing/common/metadata"
	N "github.com/sagernet/sing/common/network"
	"github.com/sagernet/sing/service"
)

const (
	routerType = "xrayhub" // тип outbound в конфиге
	directTag  = "direct"  // outbound «напрямую» в конфиге
	groupTag   = "group-"
	hubHost    = "127.0.0.1"
	hubPackets = "xudp" // UDP так, как его ждёт хаб xray
)

// hubGroup — группа XrayHub в хабе xray.
type hubGroup struct {
	Name string `json:"name"` // для лога
	User string `json:"user"` // UUID пользователя хаба
	Rev  int    `json:"rev"`  // другой — у группы сменился сервер: её соединения закрываются
}

// state — всё, что задаёт XrayHub командой apply: всегда целиком.
type state struct {
	HubPort uint16              `json:"hub_port"`
	Groups  map[string]hubGroup `json:"groups"`  // по id
	Protect []string            `json:"protect"` // программы, которые всегда идут напрямую: xray
	Rules   []ruleSpec          `json:"rules"`
	Others  target              `json:"others"`
}

// router — единственный выход sing-box: сам решает, куда идёт соединение (ruleSet.decide), и передаёт его в хаб
// xray, напрямую или отказывает. Новые правила закрывают только соединения, у которых изменилась цель.
type router struct {
	outbound.Adapter
	ctx    context.Context
	core   adapter.Router
	logger log.ContextLogger
	tree   *procTree
	pings  *pinger

	mu       sync.Mutex
	rules    *ruleSet
	hubPort  uint16
	groups   map[string]hubGroup
	conns    map[uint64]*conn
	next     uint64
	up, down atomic.Int64
}

func registerRouter(registry *outbound.Registry, tree *procTree, created func(*router)) {
	outbound.Register[option.StubOptions](registry, routerType, func(ctx context.Context, core adapter.Router,
		logger log.ContextLogger, tag string, _ option.StubOptions) (adapter.Outbound, error) {
		r := &router{
			Adapter: outbound.NewAdapter(routerType, tag, []string{N.NetworkTCP, N.NetworkUDP, N.NetworkICMP},
				[]string{directTag}),
			ctx: ctx, core: core, logger: logger, tree: tree, conns: map[uint64]*conn{},
			rules: &ruleSet{others: target{Action: actionBlock}}, // до первой apply
		}
		r.pings = newPinger(r)
		tree.late = r.eventLate
		created(r)
		return r, nil
	})
}

func (r *router) outbounds() adapter.OutboundManager {
	return service.FromContext[adapter.OutboundManager](r.ctx)
}

func (r *router) connections() adapter.ConnectionManager {
	return service.FromContext[adapter.ConnectionManager](r.ctx)
}

// decide — под mu: куда идёт трафик программы chain[0]. Группы нет в хабе — отказ, а не «напрямую».
func (r *router) decide(chain []string, host string, dst netip.AddrPort) verdict {
	v, _ := r.rules.decide(chain, host, dst)
	if v.Action == actionGroup && r.groups[v.Group].User == "" {
		v.target = target{Action: actionBlock}
	}
	return v
}

func (r *router) exit(v verdict) (adapter.Outbound, error) {
	tag := directTag
	switch v.Action {
	case actionBlock:
		return nil, &R.RejectedError{Cause: R.ErrReset}
	case actionGroup:
		tag = groupTag + v.Group
	}
	if out, ok := r.outbounds().Outbound(tag); ok {
		return out, nil
	}
	return nil, &R.RejectedError{Cause: R.ErrReset} // группу только что убрали
}

// admit — новое соединение: запись, маршрут и строка лога. Возвращённый onClose убирает запись; ошибка — отказ.
func (r *router) admit(ctx context.Context, network string, raw io.Closer, md adapter.InboundContext,
	onClose N.CloseHandlerFunc) (*conn, adapter.Outbound, N.CloseHandlerFunc, error) {
	c, v := r.open(network, md, unbuffered(raw))
	r.logger.InfoContext(ctx, routeLine{r, c, v})
	out, err := r.exit(v)
	return c, out, r.closed(c, onClose), err
}

func (r *router) NewConnection(ctx context.Context, conn net.Conn, md adapter.InboundContext,
	onClose N.CloseHandlerFunc) {
	c, out, onClose, err := r.admit(ctx, N.NetworkTCP, conn, md, onClose)
	if err != nil {
		N.CloseOnHandshakeFailure(conn, onClose, err)
		return
	}
	counted := bufio.NewInt64CounterConn(conn, []*atomic.Int64{&c.up, &r.up}, []*atomic.Int64{&c.down, &r.down})
	r.connections().NewConnection(ctx, out, counted, md, onClose)
}

func (r *router) NewPacketConnection(ctx context.Context, conn N.PacketConn, md adapter.InboundContext,
	onClose N.CloseHandlerFunc) {
	c, out, onClose, err := r.admit(ctx, N.NetworkUDP, conn, md, onClose)
	if err != nil {
		go discard(conn, onClose)
		return
	}
	counted := bufio.NewInt64CounterPacketConn(conn, []*atomic.Int64{&c.up, &r.up}, nil,
		[]*atomic.Int64{&c.down, &r.down}, nil)
	r.connections().NewPacketConnection(ctx, out, counted, md, onClose)
}

// discard — отказ UDP: сеанс держится, пакеты отбрасываются. Отказ сразу заставил бы заводить сеанс (и искать
// программу) на каждый пакет. Отказ снят — apply закрывает сеанс, и тот же сокет программы идёт по новым правилам.
func discard(conn N.PacketConn, onClose N.CloseHandlerFunc) {
	var err error
	for err == nil {
		err = skipPacket(conn)
	}
	conn.Close()
	onClose(err)
}

// skipPacket — waiter отдаёт пакет в его собственном буфере: ждущий сеанс не держит 64 КБ. Пока не прочитаны пакеты,
// взятые для sniff, его нет.
func skipPacket(conn N.PacketConn) error {
	if waiter, ok := bufio.CreatePacketReadWaiter(conn); ok {
		waiter.InitializeReadWaiter(N.ReadWaitOptions{})
		b, _, err := waiter.WaitReadPacket()
		if err == nil {
			b.Release()
		}
		return err
	}
	b := buf.NewPacket()
	defer b.Release()
	_, err := conn.ReadPacket(b)
	return err
}

func (r *router) DialContext(context.Context, string, M.Socksaddr) (net.Conn, error) {
	return nil, os.ErrInvalid
}

func (r *router) ListenPacket(context.Context, M.Socksaddr) (net.PacketConn, error) {
	return nil, os.ErrInvalid
}

// PreMatchFlow — ping: программы у него нет, решают правила адресов и «Все остальные». Bypass, а не Flow: маршрут
// выбирается на каждый запрос (pinger), и адрес FakeIP не требует правила resolve.
func (r *router) PreMatchFlow(network string, _ netip.Addr) adapter.PreMatchAction {
	if network != N.NetworkICMP {
		return adapter.PreMatchContinue
	}
	return adapter.PreMatchBypass
}

func (r *router) PortAddresses() (netip.Addr, netip.Addr) {
	return netip.IPv4Unspecified(), netip.IPv6Unspecified()
}
func (r *router) PortMTU() uint32                          { return 0 }
func (r *router) AttachReturn(returnPath tun.Return) error { return r.pings.AttachReturn(returnPath) }
func (r *router) DetachReturn(returnPath tun.Return) error { return r.pings.DetachReturn(returnPath) }
func (r *router) WritePackets(packets [][]byte) error      { return r.pings.WritePackets(packets) }

// fakeDomain — домен адреса FakeIP; «» — адрес настоящий.
func (r *router) fakeDomain(addr netip.Addr) string {
	fake := service.FromContext[adapter.DNSTransportManager](r.ctx).FakeIP()
	if fake == nil || !fake.Store().Contains(addr) {
		return ""
	}
	domain, _ := fake.Store().Lookup(addr)
	return domain
}

func (r *router) Close() error {
	r.pings.drop(func(string) bool { return true })
	return nil
}

func (r *router) addGroup(id, user string, hubPort uint16) error {
	packets := hubPackets
	return r.outbounds().Create(r.ctx, r.core, r.logger, groupTag+id, "vless", &option.VLESSOutboundOptions{
		ServerOptions:  option.ServerOptions{Server: hubHost, ServerPort: hubPort},
		UUID:           user,
		PacketEncoding: &packets,
	})
}

// apply — новое состояние целиком; ошибка — остаётся прежнее. Новые группы появляются до правил, ушедшие удаляются
// после: трафик не попадает в промежуток. Возвращает число закрытых соединений.
func (r *router) apply(s state) (int, error) {
	rules, err := compileRules(s.Rules, s.Protect, s.Others)
	if err != nil {
		return 0, err
	}
	if len(s.Groups) > 0 && s.HubPort == 0 {
		return 0, fmt.Errorf("группы без порта хаба")
	}
	renewed := map[string]bool{}
	for id, g := range s.Groups {
		old := r.groups[id]
		if old.User != g.User || r.hubPort != s.HubPort {
			if err := r.addGroup(id, g.User, s.HubPort); err != nil {
				return 0, fmt.Errorf("группа %s: %w", id, err)
			}
		} else if old.Rev == g.Rev {
			continue
		}
		renewed[id] = true
	}
	r.mu.Lock()
	old := r.groups
	r.rules, r.hubPort, r.groups = rules, s.HubPort, s.Groups
	stale := r.recheck(renewed)
	r.mu.Unlock()
	closeAll(stale)
	r.pings.drop(func(id string) bool { return renewed[id] || s.Groups[id].User == "" })
	for id := range old {
		if _, ok := s.Groups[id]; !ok {
			if err := r.outbounds().Remove(groupTag + id); err != nil {
				r.logger.Warn("remove group ", id, ": ", err)
			}
		}
	}
	return len(stale), nil
}
