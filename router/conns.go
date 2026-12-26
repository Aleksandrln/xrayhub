package main

import (
	"cmp"
	"context"
	"io"
	"net"
	"net/netip"
	"os"
	"strconv"
	"sync/atomic"
	"time"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing/common"
	"github.com/sagernet/sing/common/bufio"
	N "github.com/sagernet/sing/common/network"
)

// conn — открытое соединение; процесс запоминается при открытии: он и его предки могут завершиться.
type conn struct {
	id       uint64
	network  string
	source   netip.AddrPort
	host     string
	dst      netip.AddrPort
	pid      uint32
	proc     *process // nil — не найден
	started  time.Time
	verdict  verdict // под mu: меняет recheck
	up, down atomic.Int64
	close    func()
}

// unbuffered — закрытие соединения в обход буферов первых пакетов: Close у CachedConn и CachedPacketConn освобождает
// буфер, а его в это время может читать и освобождать поток соединения — паника. У FakeIP буферы UDP — внутри ещё одной
// обёртки.
func unbuffered(conn io.Closer) func() {
	inner := conn
	for c := any(conn); ; {
		switch cached := c.(type) {
		case *bufio.CachedConn:
			inner = cached.Conn
		case *bufio.CachedPacketConn:
			inner = cached.PacketConn
		}
		wrapper, ok := c.(common.WithUpstream)
		if !ok {
			return func() { inner.Close() }
		}
		c = wrapper.Upstream()
	}
}

// judge — под mu: куда идёт соединение. Сам router — всегда напрямую, иначе петля.
func (r *router) judge(c *conn) verdict {
	if c.pid == uint32(os.Getpid()) {
		return verdict{target: target{Action: actionDirect}, Reason: reasonProtect}
	}
	return r.decide(r.tree.paths(c.proc), c.host, c.dst)
}

// findProcess — программа соединения; может ждать события о её запуске (procTree.find).
func (r *router) findProcess(c *conn, owner *adapter.ConnectionOwner) {
	r.mu.Lock()
	rules := r.rules
	r.mu.Unlock()
	var lost bool
	c.pid = owner.ProcessID
	c.proc, lost = r.tree.find(c.pid, func(chain []string) bool {
		if rules == nil {
			return true
		}
		_, final := rules.route(chain, c.host, c.dst)
		return final
	})
	if lost {
		r.logger.Warn("нет события о запуске ", owner.ProcessPath, " (", c.pid, "): предки неизвестны")
	}
	if c.proc == nil && owner.ProcessPath != "" { // завершился сразу после поиска по сокету
		c.proc = &process{procInfo: procInfo{pid: c.pid, path: owner.ProcessPath}}
	}
}

// open записывает соединение и решает, куда оно идёт. Решение — отдельно: c.verdict уже может менять recheck.
func (r *router) open(network string, md adapter.InboundContext, closeConn func()) (*conn, verdict) {
	c := &conn{network: network, source: md.Source.AddrPort(), host: md.Domain, started: time.Now(), close: closeConn,
		dst: netip.AddrPortFrom(md.Destination.Addr, md.Destination.Port)}
	if c.host == "" {
		c.host = md.Destination.Fqdn
	}
	if md.ProcessInfo != nil {
		r.findProcess(c, md.ProcessInfo)
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	c.verdict = r.judge(c)
	r.next++
	c.id = r.next
	r.conns[c.id] = c
	return c, c.verdict
}

// explain — строка лога: куда идёт соединение, по какому правилу и какие предки программы известны.
func (r *router) explain(ctx context.Context, c *conn, v verdict) {
	host := c.host
	if host == "" {
		host = c.dst.Addr().String()
	}
	goal := map[string]string{actionDirect: "напрямую", actionBlock: "отказ"}[v.Action]
	if v.Action == actionGroup {
		r.mu.Lock()
		goal = "группа " + cmp.Or(r.groups[v.Group].Name, v.Group)
		r.mu.Unlock()
	}
	r.logger.InfoContext(ctx, net.JoinHostPort(host, strconv.Itoa(int(c.dst.Port()))), " → ", goal, ", ", v.why(), "; ",
		r.tree.describe(c.proc))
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

// recheck — под mu: решает заново маршрут открытых соединений; возвращает те, у которых сменилась цель или группа из
// renewed, — их нужно закрыть.
func (r *router) recheck(renewed map[string]bool) (stale []*conn) {
	for _, c := range r.conns {
		v := r.judge(c)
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
			Pid: c.pid, Chain: r.tree.paths(c.proc), Rule: c.verdict.Rule, Reason: c.verdict.Reason, By: c.verdict.By,
			Started: c.started.UnixMilli(), Up: c.up.Load(), Down: c.down.Load(), target: c.verdict.target}
		if c.dst.Addr().IsValid() {
			v.IP = c.dst.Addr().String()
		}
		out = append(out, v)
	}
	return out
}
