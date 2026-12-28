package main

import (
	stdbufio "bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
	"time"

	box "github.com/sagernet/sing-box"
	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/adapter/inbound"
	"github.com/sagernet/sing-box/adapter/outbound"
	"github.com/sagernet/sing-box/log"
	"github.com/sagernet/sing-box/option"
	"github.com/sagernet/sing-box/protocol/vless"
	"github.com/sagernet/sing/common/buf"
	"github.com/sagernet/sing/common/bufio"
	M "github.com/sagernet/sing/common/metadata"
	N "github.com/sagernet/sing/common/network"
	"github.com/sagernet/sing/protocol/socks"
)

// Копии тестовой программы играют программы правил: ROUTER_TEST = launch (запускает потомка из аргументов и ждёт),
// leave (запускает и сразу завершается), client (аргументы: порт входа, сеть, адрес).
const (
	roleEnv = "ROUTER_TEST"
	pollGap = 100 * time.Millisecond // proc_linux.pollEvery
)

func TestMain(m *testing.M) {
	switch role := os.Getenv(roleEnv); role {
	case "launch", "leave":
		c := exec.Command(os.Args[1], os.Args[2:]...)
		c.Env = append(os.Environ(), roleEnv+"=client")
		c.Stdin, c.Stdout = os.Stdin, os.Stdout
		if err := c.Start(); err != nil {
			panic(err)
		}
		if role == "launch" {
			c.Wait()
		} else if runtime.GOOS != "windows" {
			time.Sleep(3 * pollGap) // опрос /proc должен его застать
		}
	case "client":
		client(os.Args[1], os.Args[2], os.Args[3])
	default:
		os.Exit(m.Run())
	}
}

// client шлёт «x» каждые 20 мс и печатает «ok», «-» (нет ответа) или «closed» (только TCP: о закрытом порте UDP Linux
// сообщает ошибкой, а Go в Windows — нет). Завершается, когда закрыт stdin: лаунчера, который его запустил, уже может
// не быть.
func client(proxy, network, addr string) {
	go func() {
		io.Copy(io.Discard, os.Stdin)
		os.Exit(0)
	}()
	dialer := socks.NewClient(N.SystemDialer, M.ParseSocksaddr("127.0.0.1:"+proxy), socks.Version5, "", "")
	c, err := dialer.DialContext(context.Background(), network, M.ParseSocksaddr(addr))
	b := make([]byte, 64)
	for err == nil {
		c.SetDeadline(time.Now().Add(200 * time.Millisecond))
		if _, err = c.Write([]byte("x")); err == nil {
			_, err = c.Read(b)
		}
		if err == nil {
			fmt.Println("ok")
		} else if e, ok := err.(net.Error); network == "udp" || ok && e.Timeout() {
			fmt.Println("-")
			err = nil
		}
		time.Sleep(20 * time.Millisecond)
	}
	fmt.Println("closed")
}

type line struct {
	at   time.Time
	text string
}

type prog struct {
	cmd   *exec.Cmd
	lines chan line
}

var changedAt time.Time // последняя команда: строки программ до неё ничего не доказывают

func spawn(t *testing.T, role string, args ...string) *prog {
	t.Helper()
	p := &prog{exec.Command(args[0], args[1:]...), make(chan line, 1000)}
	p.cmd.Env = append(os.Environ(), roleEnv+"="+role)
	in, _ := p.cmd.StdinPipe()
	out, _ := p.cmd.StdoutPipe()
	if err := p.cmd.Start(); err != nil {
		t.Fatal(err)
	}
	go func() {
		defer close(p.lines)
		for s := stdbufio.NewScanner(out); s.Scan(); {
			p.lines <- line{time.Now(), s.Text()}
		}
	}()
	t.Cleanup(func() {
		in.Close()
		for range p.lines { // вывод закончится, когда завершатся и потомки: в Windows exe работающих не удалить
		}
		p.cmd.Wait()
	})
	return p
}

// want ждёт строку, напечатанную после последней команды (с запасом на уже отправленное); остальные пропускает.
func (p *prog) want(t *testing.T, text string) {
	t.Helper()
	timeout := time.After(3 * time.Second)
	last := "ничего"
	for {
		select {
		case l, ok := <-p.lines:
			if !ok {
				t.Fatalf("ждали %q, программа завершилась, последнее — %q", text, last)
			}
			last = l.text
			if last == text && l.at.After(changedAt.Add(50*time.Millisecond)) || last == text && text == "closed" {
				return
			}
			if last == "closed" {
				t.Fatalf("ждали %q, соединение закрыто", text)
			}
		case <-timeout:
			t.Fatalf("ждали %q, последнее — %q", text, last)
		}
	}
}

func echo(t *testing.T) string {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	u, err := net.ListenPacket("udp", l.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { l.Close(); u.Close() })
	go func() {
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			go io.Copy(c, c)
		}
	}()
	go func() {
		b := make([]byte, 64)
		for {
			n, from, err := u.ReadFrom(b)
			if err != nil {
				return
			}
			u.WriteTo(b[:n], from)
		}
	}()
	return l.Addr().String()
}

func freePort(t *testing.T) uint16 {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	return netip.MustParseAddrPort(l.Addr().String()).Port()
}

const user1, user2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"

// startHub — вместо хаба xray: вход VLESS с двумя пользователями, выход напрямую.
func startHub(t *testing.T) uint16 {
	port := freePort(t)
	ctx := boxContext(func(inbounds *inbound.Registry, _ *outbound.Registry) { vless.RegisterInbound(inbounds) })
	var o option.Options
	if err := o.UnmarshalJSONContext(ctx, fmt.Appendf(nil, `{"log":{"disabled":true},"inbounds":[{"type":"vless",
		"listen":"127.0.0.1","listen_port":%d,"users":[{"uuid":%q},{"uuid":%q}]}]}`, port, user1, user2)); err != nil {
		t.Fatal(err)
	}
	b, err := box.New(box.Options{Context: ctx, Options: o})
	if err == nil {
		err = b.Start()
	}
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { b.Close() })
	return port
}

// session — работающий app с входом mixed вместо TUN; ask — команда и ответ.
type session struct {
	t      *testing.T
	in     io.Writer
	out    chan event
	router *router
}

func (s *session) read() event {
	s.t.Helper()
	e, ok := <-s.out
	if !ok {
		s.t.Fatal("вывод закончился")
	}
	return e
}

func (s *session) ask(c command) event {
	s.t.Helper()
	line, _ := json.Marshal(c)
	s.in.Write(append(line, '\n'))
	e := s.read()
	changedAt = time.Now()
	return e
}

func (s *session) apply(st state) int {
	s.t.Helper()
	e := s.ask(command{Cmd: "apply", State: st})
	if e.Event != "applied" || e.Error != "" {
		s.t.Fatalf("%+v", e)
	}
	return e.Closed
}

// readEvents читает вывод app с самого начала: io.Pipe без буфера, и warning из newApp (в Windows без прав
// администратора нет ETW) иначе ждал бы читателя вечно.
func readEvents(t *testing.T, in io.Reader) chan event {
	out := make(chan event, 10)
	go func() {
		defer close(out)
		for d := json.NewDecoder(in); ; {
			var e event
			if d.Decode(&e) != nil {
				return
			}
			if e.Event == "warning" {
				t.Log(e.Error)
				continue
			}
			out <- e
		}
	}()
	return out
}

func startSession(t *testing.T, st state) (*session, string) {
	port := freePort(t)
	config := fmt.Appendf(nil, `{"log":{"disabled":true},"inbounds":[{"type":"mixed","listen":"127.0.0.1",
		"listen_port":%d}],"outbounds":[{"type":"xrayhub","tag":"router"},{"type":"direct","tag":"direct"}],
		"route":{"find_process":true,"final":"router"}}`, port)
	inR, inW := io.Pipe()
	outR, outW := io.Pipe()
	out := readEvents(t, outR)
	a, err := newApp(config, &events{out: json.NewEncoder(outW)})
	if err != nil {
		t.Fatal(err)
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		if err := a.serve(inR); err != nil {
			t.Error(err)
		}
	}()
	t.Cleanup(func() { inW.Close(); <-done; outW.Close(); a.close() })
	s := &session{t: t, in: inW, out: out}
	s.apply(st)
	if e := s.read(); e.Event != "ready" {
		t.Fatalf("%+v", e)
	}
	s.router = a.router
	return s, fmt.Sprint(port)
}

func copyExe(t *testing.T, dir ...string) string {
	path := filepath.Join(dir...)
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	self, _ := os.Executable()
	b, err := os.ReadFile(self)
	if err == nil {
		err = os.WriteFile(path, b, 0o755)
	}
	if err != nil {
		t.Fatal(err)
	}
	return path
}

func TestRouting(t *testing.T) {
	dir := t.TempDir()
	launcher, child := copyExe(t, dir, "app", "launcher.exe"), copyExe(t, dir, "tools", "child.exe")
	inFolder := copyExe(t, dir, "games", "sub", "game.exe")
	addr := echo(t)
	direct, block := target{Action: actionDirect}, target{Action: actionBlock}
	g1, g2 := target{actionGroup, "g1"}, target{actionGroup, "g2"}
	rules := func(launcherTo, folderTo target) []ruleSpec {
		return []ruleSpec{
			{ID: "launcher", Apps: []string{launcher}, Children: true, target: launcherTo},
			{ID: "games", Apps: []string{filepath.Join(dir, "games") + string(filepath.Separator)}, target: folderTo},
		}
	}
	st := state{HubPort: startHub(t), Groups: map[string]hubGroup{"g1": {User: user1}}, Rules: rules(g1, direct), Others: block}
	s, port := startSession(t, st)
	rule := func(want, reason string) {
		t.Helper()
		for range 100 {
			for _, c := range s.ask(command{Cmd: "conns"}).Conns {
				if c.Rule == want && c.Reason == reason && c.Down > 0 {
					return
				}
			}
			time.Sleep(20 * time.Millisecond)
		}
		t.Fatalf("нет соединения с правилом %s (%s)", want, reason)
	}

	game := spawn(t, "client", inFolder, port, "tcp", addr)
	game.want(t, "ok")
	rule("games", reasonFolder)
	spawn(t, "client", child, port, "tcp", addr).want(t, "closed") // тот же exe без предка — «Все остальные»

	inherited := spawn(t, "launch", launcher, child, port, "tcp", addr)
	inherited.want(t, "ok")
	rule("launcher", reasonChild)
	orphan := spawn(t, "leave", launcher, child, port, "udp", addr)
	orphan.want(t, "ok")
	time.Sleep(5 * pollGap) // лаунчер завершился: дальше его помнит только дерево процессов

	st.Groups, st.Rules = map[string]hubGroup{"g1": {User: user1}, "g2": {User: user2}}, rules(g2, direct)
	if n := s.apply(st); n != 2 {
		t.Errorf("закрыто %d, ждали 2: TCP и UDP потомков", n)
	}
	inherited.want(t, "closed")
	orphan.want(t, "-") // сеанс UDP закрыт, а сокет программы живёт дальше
	game.want(t, "ok")

	st.Rules = rules(block, direct)
	s.apply(st)
	spawn(t, "launch", launcher, child, port, "tcp", addr).want(t, "closed")
	held := spawn(t, "launch", launcher, child, port, "udp", addr)
	held.want(t, "-")
	st.Rules = rules(g2, direct)
	if n := s.apply(st); n != 1 {
		t.Errorf("закрыто %d, ждали 1: сеанс отказа UDP", n)
	}

	fresh := spawn(t, "launch", launcher, child, port, "tcp", addr)
	fresh.want(t, "ok")
	st.Groups = map[string]hubGroup{"g1": {User: user1, Rev: 1}, "g2": {User: user2}}
	if n := s.apply(st); n != 0 {
		t.Errorf("g1 пуста, а закрыто %d", n)
	}
	st.Groups = map[string]hubGroup{"g1": {User: user1, Rev: 1}, "g2": {User: user2, Rev: 1}}
	if n := s.apply(st); n == 0 {
		t.Error("сменился сервер g2, а её соединения не закрыты")
	}
	fresh.want(t, "closed")
	game.want(t, "ok")

	bad := st
	bad.Rules = []ruleSpec{{ID: "x"}}
	if e := s.ask(command{Cmd: "apply", State: bad}); e.Error == "" {
		t.Error("неверное состояние принято")
	}
	game.want(t, "ok")
	if e := s.ask(command{Cmd: "close", All: true}); e.Closed == 0 {
		t.Error("close all ничего не закрыл")
	}
	game.want(t, "closed")
}

// TestLateEventReroutes — событие о предке пришло, когда соединение уже открыто по «Все остальные».
func TestLateEventReroutes(t *testing.T) {
	now := time.Now()
	os := fakeOS{3: proc(3, 2, now.Add(-3*time.Second), "child.exe"), 5: proc(5, 0, now, "other.exe")}
	tree := newProcTree(os.query)
	tree.setWatching(now.Add(-time.Hour))
	r := &router{logger: log.NewNOPFactory().Logger(), tree: tree, conns: map[uint64]*conn{}}
	tree.late = r.eventLate
	rule := ruleSpec{ID: "app", Apps: []string{"app.exe"}, Children: true, target: target{Action: actionBlock}}
	var err error
	if r.rules, err = compileRules([]ruleSpec{rule}, nil, target{Action: actionDirect}); err != nil {
		t.Fatal(err)
	}
	closed := make(chan uint32, 9)
	for _, pid := range []uint32{3, 5} {
		_, v := r.open(N.NetworkTCP, adapter.InboundContext{ProcessInfo: &adapter.ConnectionOwner{ProcessID: pid}},
			func() { closed <- pid })
		if v.Action != actionDirect {
			t.Fatalf("%d: %+v", pid, v)
		}
	}
	tree.start(proc(2, 0, now.Add(-4*time.Second), "app.exe"))
	tree.start(os[3])
	select {
	case pid := <-closed:
		if pid != 3 {
			t.Errorf("закрыто соединение %d", pid)
		}
	case <-time.After(time.Second):
		t.Fatal("соединение не закрыто")
	}
	time.Sleep(50 * time.Millisecond)
	for len(closed) > 0 {
		if pid := <-closed; pid != 3 {
			t.Errorf("закрыто соединение %d", pid)
		}
	}
}

// TestOpenWhileRulesChange — apply меняет решения открытых соединений, пока NewConnection выбирает по своему выход
// (go test -race).
func TestOpenWhileRulesChange(t *testing.T) {
	rules, err := compileRules(nil, nil, target{Action: actionDirect})
	if err != nil {
		t.Fatal(err)
	}
	r := &router{tree: newProcTree(fakeOS{}.query), conns: map[uint64]*conn{}, rules: rules}
	stop, done := make(chan struct{}), make(chan struct{})
	go func() {
		defer close(done)
		for {
			select {
			case <-stop:
				return
			default:
				r.mu.Lock()
				r.recheck(nil)
				r.mu.Unlock()
			}
		}
	}()
	for range 1000 {
		if _, v := r.open(N.NetworkTCP, adapter.InboundContext{}, func() {}); v.Action != actionDirect {
			t.Fatalf("%+v", v)
		}
	}
	close(stop)
	<-done
}

// TestVanishedProcess — программа завершилась между поиском по сокету и разбором предков: известен только путь.
func TestVanishedProcess(t *testing.T) {
	rules, err := compileRules([]ruleSpec{{ID: "app", Apps: []string{"app.exe"}, target: target{Action: actionBlock}}},
		nil, target{Action: actionDirect})
	if err != nil {
		t.Fatal(err)
	}
	r := &router{tree: newProcTree(fakeOS{}.query), conns: map[uint64]*conn{}, rules: rules}
	_, v := r.open(N.NetworkTCP, adapter.InboundContext{
		ProcessInfo: &adapter.ConnectionOwner{ProcessID: 1 << 30, ProcessPath: `C:\app.exe`}}, func() {})
	if v.Rule != "app" {
		t.Errorf("%+v", v)
	}
	if view := r.list(); len(view) != 1 || len(view[0].Chain) != 1 {
		t.Errorf("%+v", view)
	}
}

// TestRouteLine — строка лога о соединении: цель, правило, предки.
func TestRouteLine(t *testing.T) {
	now := time.Now().Add(-time.Hour)
	tree := newProcTree(fakeOS{1: proc(1, 0, now, "term.exe"), 2: proc(2, 1, now.Add(time.Second), "curl.exe")}.query)
	r := &router{tree: tree, conns: map[uint64]*conn{},
		groups: map[string]hubGroup{"g1": {Name: "браузер", User: user1}}}
	rule := ruleSpec{ID: "t", Apps: []string{"term.exe"}, target: target{Action: actionGroup, Group: "g1"}}
	for want, children := range map[string]bool{
		"a.com:80 → группа браузер, правило term.exe; curl.exe ← term.exe": true,
		"a.com:80 → напрямую, «Все остальные»; curl.exe ← term.exe":        false,
	} {
		rule.Children = children
		var err error
		if r.rules, err = compileRules([]ruleSpec{rule}, nil, target{Action: actionDirect}); err != nil {
			t.Fatal(err)
		}
		c, v := r.open(N.NetworkTCP, adapter.InboundContext{Domain: "a.com", Destination: M.ParseSocksaddr("198.18.0.2:80"),
			ProcessInfo: &adapter.ConnectionOwner{ProcessID: 2}}, func() {})
		if got := (routeLine{r, c, v}).String(); got != want {
			t.Errorf("%q, ждали %q", got, want)
		}
	}
}

// fakeIPConn — как соединение FakeIP в sing-box: буфер первого пакета — под обёрткой.
type fakeIPConn struct{ N.NetPacketConn }

func (c fakeIPConn) Upstream() any { return c.NetPacketConn }

// TestCloseWhileReading — apply закрывает сеанс, пока отказ читает первый пакет.
func TestCloseWhileReading(t *testing.T) {
	for range 1000 {
		socket, err := net.ListenPacket("udp", "127.0.0.1:0")
		if err != nil {
			t.Fatal(err)
		}
		first := buf.NewSize(100)
		first.Write(make([]byte, 100))
		conn := fakeIPConn{bufio.NewNetPacketConn(bufio.NewCachedPacketConn(bufio.NewPacketConn(socket), first,
			M.Socksaddr{}))}
		stop, done := unbuffered(conn), make(chan struct{})
		go discard(conn, func(error) { close(done) })
		stop()
		<-done
	}
}

// TestCloseWhileCopying — то же для TCP: буфер sniff читает копирование sing-box.
func TestCloseWhileCopying(t *testing.T) {
	for range 1000 {
		program, conn := net.Pipe()
		first := buf.NewSize(100)
		first.Write(make([]byte, 100))
		cached, done := bufio.NewCachedConn(conn, first), make(chan struct{})
		stop := unbuffered(cached)
		go func() {
			bufio.Copy(io.Discard, cached)
			close(done)
		}()
		stop()
		<-done
		program.Close()
	}
}

// TestPlatformAnswersEverything — после обновления sing-box: новый метод Use* без реализации — паника в работе.
func TestPlatformAnswersEverything(t *testing.T) {
	p := reflect.ValueOf(&platform{})
	for i := range p.NumMethod() {
		name := p.Type().Method(i).Name
		if strings.HasPrefix(name, "Use") || strings.HasPrefix(name, "Under") {
			if got := p.Method(i).Call(nil)[0].Bool(); got != (name == "UsePlatformConnectionOwnerFinder") {
				t.Errorf("%s = %v", name, got)
			}
		}
	}
}

func TestServeReportsBadCommands(t *testing.T) {
	var out bytes.Buffer
	a := &app{events: &events{out: json.NewEncoder(&out)}, router: &router{}}
	in := strings.NewReader(`{
{"n":1,"cmd":"x"}
{"n":2,"cmd":"apply","state":{}}
{"n":3,"cmd":"apply"}
`)
	if err := a.serve(in); err != nil {
		t.Fatal(err)
	}
	answers := json.NewDecoder(&out)
	for n, kind := range []string{"rejected", "rejected", "applied", "applied"} {
		var e event
		if err := answers.Decode(&e); err != nil || e.N != uint64(n) || e.Event != kind || e.Error == "" {
			t.Errorf("ответ %d: %+v, %v", n, e, err)
		}
	}
}
