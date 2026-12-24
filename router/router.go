package main

import (
	"context"
	"fmt"
	"net"
	"net/netip"
	"os"
	"slices"
	"sync"
	"sync/atomic"
	"time"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/adapter/outbound"
	"github.com/sagernet/sing-box/log"
	"github.com/sagernet/sing-box/option"
	R "github.com/sagernet/sing-box/route/rule"
	"github.com/sagernet/sing-tun"
	"github.com/sagernet/sing/common"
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

// state — всё, что задаёт XrayHub командой apply: всегда целиком.
type state struct {
	HubPort uint16            `json:"hub_port"`
	Groups  map[string]string `json:"groups"`  // id группы → UUID пользователя хаба
	Protect []string          `json:"protect"` // программы, которые всегда идут напрямую: xray
	Rules   []ruleSpec        `json:"rules"`
	Others  target            `json:"others"`
}

// conn — открытое соединение; процесс запоминается при открытии: он и его предки могут завершиться.
type conn struct {
	id       uint64
	network  string
	source   netip.AddrPort
	host     string
	dst      netip.AddrPort
	pid      uint32
	proc     *process // nil — не найден
	path     string   // exe, если proc не найден
	started  time.Time
	verdict  verdict
	up, down atomic.Int64
	close    func()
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
	groups   map[string]string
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
			ctx: ctx, core: core, logger: logger, tree: tree,
			groups: map[string]string{}, conns: map[uint64]*conn{},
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

// decide — под mu. Правил ещё нет или группы нет в хабе — отказ, а не «напрямую».
func (r *router) decide(chain []string, host string, dst netip.AddrPort) verdict {
	if r.rules == nil {
		return verdict{target: target{Action: actionBlock}}
	}
	v := r.rules.decide(chain, host, dst)
	if v.Action == actionGroup && r.groups[v.Group] == "" {
		v.target = target{Action: actionBlock}
	}
	return v
}

// chain — программа соединения и её предки.
func (r *router) chain(c *conn) []string {
	if c.proc != nil {
		return r.tree.paths(c.proc)
	}
	if c.path != "" {
		return []string{c.path}
	}
	return nil
}

func (r *router) open(network string, md adapter.InboundContext, closeConn func()) *conn {
	c := &conn{network: network, source: md.Source.AddrPort(), host: md.Domain, started: time.Now(), close: closeConn,
		dst: netip.AddrPortFrom(md.Destination.Addr, md.Destination.Port)}
	if c.host == "" {
		c.host = md.Destination.Fqdn
	}
	if md.ProcessInfo != nil {
		c.pid = md.ProcessInfo.ProcessID
		c.path = md.ProcessInfo.ProcessPath
		r.mu.Lock()
		rules := r.rules
		r.mu.Unlock()
		var lost bool
		c.proc, lost = r.tree.find(c.pid, func(chain []string) bool {
			if rules == nil {
				return true
			}
			_, final := rules.route(chain, c.host, c.dst)
			return final
		})
		if lost {
			r.logger.Warn("нет события о запуске ", c.path, " (", c.pid, "): предки неизвестны")
		}
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if c.pid != 0 && c.pid == uint32(os.Getpid()) {
		c.verdict = verdict{target: target{Action: actionDirect}, Reason: reasonProtect}
	} else {
		c.verdict = r.decide(r.chain(c), c.host, c.dst)
	}
	r.next++
	c.id = r.next
	r.conns[c.id] = c
	return c
}

func (r *router) closed(c *conn, onClose N.CloseHandlerFunc) N.CloseHandlerFunc {
	return func(err error) {
		r.mu.Lock()
		delete(r.conns, c.id)
		r.mu.Unlock()
		if onClose != nil {
			onClose(err)
		}
	}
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

func (r *router) NewConnection(ctx context.Context, conn net.Conn, md adapter.InboundContext,
	onClose N.CloseHandlerFunc) {
	c := r.open(N.NetworkTCP, md, func() { conn.Close() })
	onClose = r.closed(c, onClose)
	out, err := r.exit(c.verdict)
	if err != nil {
		N.CloseOnHandshakeFailure(conn, onClose, err)
		return
	}
	counted := bufio.NewInt64CounterConn(conn, []*atomic.Int64{&c.up, &r.up}, []*atomic.Int64{&c.down, &r.down})
	r.connections().NewConnection(ctx, out, counted, md, onClose)
}

// unbuffered — закрытие сеанса в обход буферов первых пакетов: CachedPacketConn.Close освобождает буфер, а его в это
// время может читать и освобождать поток соединения — паника. У FakeIP буферы — внутри ещё одной обёртки.
func unbuffered(conn N.PacketConn) func() {
	inner := conn
	for c := any(conn); ; {
		if cached, ok := c.(*bufio.CachedPacketConn); ok {
			inner = cached.PacketConn
		}
		wrapper, ok := c.(common.WithUpstream)
		if !ok {
			return func() { inner.Close() }
		}
		c = wrapper.Upstream()
	}
}

func (r *router) NewPacketConnection(ctx context.Context, conn N.PacketConn, md adapter.InboundContext,
	onClose N.CloseHandlerFunc) {
	c := r.open(N.NetworkUDP, md, unbuffered(conn))
	onClose = r.closed(c, onClose)
	out, err := r.exit(c.verdict)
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
	for id, user := range s.Groups {
		if r.groups[id] == user && r.hubPort == s.HubPort {
			continue
		}
		if err := r.addGroup(id, user, s.HubPort); err != nil {
			return 0, fmt.Errorf("группа %s: %w", id, err)
		}
		renewed[id] = true
	}
	r.mu.Lock()
	old := r.groups
	r.rules, r.hubPort, r.groups = rules, s.HubPort, s.Groups
	if r.groups == nil {
		r.groups = map[string]string{}
	}
	stale := r.recheck(renewed)
	r.mu.Unlock()
	closeAll(stale)
	r.pings.drop(func(id string) bool { return renewed[id] || s.Groups[id] == "" })
	for id := range old {
		if _, ok := s.Groups[id]; !ok {
			if err := r.outbounds().Remove(groupTag + id); err != nil {
				r.logger.Warn("remove group ", id, ": ", err)
			}
		}
	}
	return len(stale), nil
}

// recheck — под mu: решает заново маршрут открытых соединений; возвращает те, у которых сменилась цель или группа из
// renewed, — их нужно закрыть.
func (r *router) recheck(renewed map[string]bool) (stale []*conn) {
	for _, c := range r.conns {
		if c.verdict.Reason == reasonProtect && c.pid == uint32(os.Getpid()) {
			continue
		}
		v := r.decide(r.chain(c), c.host, c.dst)
		if v.target != c.verdict.target || v.Action == actionGroup && renewed[v.Group] {
			stale = append(stale, c)
		} else {
			c.verdict = v
		}
	}
	return stale
}

// eventLate — procTree.late: предки стали известны, когда соединения уже открыты. Закрытое программа откроет заново,
// по верному маршруту.
func (r *router) eventLate(path string, delay time.Duration) {
	r.mu.Lock()
	stale := r.recheck(nil)
	r.mu.Unlock()
	closeAll(stale)
	r.logger.Warn("событие о запуске ", path, " опоздало на ", delay.Round(time.Millisecond), ": закрыто соединений — ",
		len(stale))
}

func closeAll(conns []*conn) {
	for _, c := range conns {
		c.close()
	}
}

// closeWhere закрывает соединения, для которых match истинно; программа открывает их заново.
func (r *router) closeWhere(match func(*conn) bool) int {
	r.mu.Lock()
	var found []*conn
	for _, c := range r.conns {
		if match(c) {
			found = append(found, c)
		}
	}
	r.mu.Unlock()
	closeAll(found)
	return len(found)
}

// switched — у групп сменился сервер: их соединения закрываются.
func (r *router) switched(groups []string) int {
	r.pings.drop(func(id string) bool { return slices.Contains(groups, id) })
	return r.closeWhere(func(c *conn) bool {
		return c.verdict.Action == actionGroup && slices.Contains(groups, c.verdict.Group)
	})
}

// connView — соединение в ответе на команду conns.
type connView struct {
	ID      uint64   `json:"id"`
	Network string   `json:"network"`
	Source  string   `json:"source"`
	Host    string   `json:"host,omitempty"`
	IP      string   `json:"ip,omitempty"`
	Port    uint16   `json:"port"`
	Pid     uint32   `json:"pid,omitempty"`
	Chain   []string `json:"chain,omitempty"` // программа и её предки
	Rule    string   `json:"rule,omitempty"`
	Reason  string   `json:"reason,omitempty"`
	By      string   `json:"by,omitempty"`
	Started int64    `json:"started"` // Unix, мс
	Up      int64    `json:"up"`
	Down    int64    `json:"down"`
	target
}

func (r *router) list() []connView {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]connView, 0, len(r.conns))
	for _, c := range r.conns {
		v := connView{ID: c.id, Network: c.network, Source: c.source.String(), Host: c.host, Port: c.dst.Port(),
			Pid: c.pid, Chain: r.chain(c), Rule: c.verdict.Rule, Reason: c.verdict.Reason, By: c.verdict.By,
			Started: c.started.UnixMilli(), Up: c.up.Load(), Down: c.down.Load(), target: c.verdict.target}
		if c.dst.Addr().IsValid() {
			v.IP = c.dst.Addr().String()
		}
		out = append(out, v)
	}
	return out
}
