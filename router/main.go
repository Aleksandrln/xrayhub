// sb-router — sing-box с выбором маршрута XrayHub: sing-box держит TUN, DNS и выходы, а куда идёт соединение,
// решает outbound router. Управление — строки JSON: команды в stdin, ответы и события в stdout, лог sing-box — в
// stderr. Описание — docs/router.md.
package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/netip"
	"os"
	"runtime/debug"
	"slices"
	"sync"
	"time"

	box "github.com/sagernet/sing-box"
	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/adapter/inbound"
	"github.com/sagernet/sing-box/adapter/outbound"
	"github.com/sagernet/sing-box/option"
	"github.com/sagernet/sing/service"
)

const maxCommand = 16 << 20 // байт в строке команды

type command struct {
	N     uint64   `json:"n"`     // номер: он же — в ответе
	Cmd   string   `json:"cmd"`   // apply | close | conns
	State state    `json:"state"` // apply
	IDs   []uint64 `json:"ids"`   // close
	All   bool     `json:"all"`   // close
}

// event — ответ на команду (applied, closed, conns, rejected) или событие без неё (ready, failed, warning).
type event struct {
	N      uint64     `json:"n,omitempty"`
	Event  string     `json:"event"`
	Error  string     `json:"error,omitempty"`
	Closed int        `json:"closed,omitempty"`
	Conns  []connView `json:"conns,omitempty"`
	Up     int64      `json:"up,omitempty"`
	Down   int64      `json:"down,omitempty"`
}

type events struct {
	mu  sync.Mutex
	out *json.Encoder
}

func (e *events) send(ev event) {
	e.mu.Lock()
	defer e.mu.Unlock()
	_ = e.out.Encode(ev) // XrayHub закрыт: закроется и stdin
}

type app struct {
	box     *box.Box
	router  *router
	events  *events
	unwatch func() // nil — события о процессах не приходят
	stopDNS func() // nil — смена DNS не отслеживается
}

func (a *app) close() {
	if a.stopDNS != nil {
		a.stopDNS()
	}
	if a.box != nil {
		a.box.Close()
	}
	if a.unwatch != nil {
		a.unwatch()
	}
}

// tunAddresses — адреса входов tun из конфига (platform.MyInterfaceAddress).
func tunAddresses(o option.Options) []netip.Addr {
	var out []netip.Addr
	for _, in := range o.Inbounds {
		if tun, ok := in.Options.(*option.TunInboundOptions); ok {
			for _, p := range tun.Address {
				out = append(out, p.Addr())
			}
		}
	}
	return out
}

// newApp собирает sing-box, но не запускает: сначала нужны правила (serve).
func newApp(config []byte, ev *events) (_ *app, err error) {
	if err = initProcesses(); err != nil {
		return nil, err
	}
	a := &app{events: ev}
	defer func() {
		if err != nil {
			a.close()
		}
	}()
	tree := newProcTree(queryProcess)
	ctx := boxContext(func(_ *inbound.Registry, outbounds *outbound.Registry) {
		registerRouter(outbounds, tree, func(r *router) { a.router = r })
	})
	var options option.Options
	if err = options.UnmarshalJSONContext(ctx, config); err != nil {
		return nil, err
	}
	// С PlatformInterface sing-box лог по умолчанию отбрасывает; stdout занят ответами.
	if options.Log == nil {
		options.Log = &option.LogOptions{}
	}
	options.Log.Output, options.Log.DisableColor = "stderr", true
	service.MustRegister[adapter.PlatformInterface](ctx, &platform{tunAddresses: tunAddresses(options)})
	if a.box, err = box.New(box.Options{Context: ctx, Options: options}); err != nil {
		return nil, err
	}
	if a.router == nil {
		return nil, fmt.Errorf("в конфиге нет outbound типа %s", routerType)
	}
	// Сначала события, затем снимок: запущенный между ними процесс не теряется.
	since := time.Now()
	if unwatch, watchErr := watch(tree); watchErr != nil {
		ev.send(event{Event: "warning", Error: watchErr.Error()})
	} else {
		a.unwatch = unwatch
		tree.setWatching(since)
	}
	procs, err := snapshot()
	if err != nil {
		return nil, err
	}
	tree.load(procs)
	return a, nil
}

// handle — ответ на команду; Error — команда не выполнена, всё осталось как было.
func (a *app) handle(line []byte) event {
	var c command
	err := json.Unmarshal(line, &c)
	ev, r := event{N: c.N, Event: "rejected"}, a.router
	switch {
	case err != nil: // не JSON
	case c.Cmd == "apply":
		ev.Event = "applied"
		ev.Closed, err = r.apply(c.State)
	case c.Cmd == "close":
		ev.Event = "closed"
		ev.Closed = r.closeWhere(func(x *conn) bool { return c.All || slices.Contains(c.IDs, x.id) })
	case c.Cmd == "conns":
		ev.Event, ev.Conns, ev.Up, ev.Down = "conns", r.list(), r.up.Load(), r.down.Load()
	default:
		err = fmt.Errorf("неизвестная команда %q", c.Cmd)
	}
	if err != nil {
		ev.Error = err.Error()
	}
	return ev
}

// serve — команды до конца in. sing-box запускается после первой принятой apply: с первого соединения TUN правила
// уже действуют.
func (a *app) serve(in io.Reader) error {
	lines := bufio.NewScanner(in)
	lines.Buffer(nil, maxCommand)
	started := false
	for lines.Scan() {
		ev := a.handle(lines.Bytes())
		a.events.send(ev)
		if started || ev.Event != "applied" || ev.Error != "" {
			continue
		}
		if err := a.box.Start(); err != nil {
			return err
		}
		started = true
		if stop, err := watchDNS(a.router.ctx, a.router.logger); err != nil {
			a.events.send(event{Event: "warning", Error: "DNS Windows: " + err.Error()})
		} else {
			a.stopDNS = stop
		}
		a.events.send(event{Event: "ready"})
	}
	return lines.Err()
}

func singBoxVersion() string {
	info, _ := debug.ReadBuildInfo()
	if info != nil {
		for _, d := range info.Deps {
			if d.Path == "github.com/sagernet/sing-box" {
				return d.Version
			}
		}
	}
	return "?"
}

// runConfig работает, пока открыт stdin. Путь к конфигу — от прежнего каталога, не от dir.
func runConfig(path, dir string, ev *events) error {
	config, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	if dir != "" {
		if err = os.Chdir(dir); err != nil {
			return err
		}
	}
	a, err := newApp(config, ev)
	if err != nil {
		return err
	}
	defer a.close()
	return a.serve(os.Stdin)
}

func run(args []string) error {
	flags := flag.NewFlagSet("run", flag.ContinueOnError)
	configPath := flags.String("c", "config.json", "конфиг sing-box")
	dir := flags.String("D", "", "рабочий каталог")
	if err := flags.Parse(args); err != nil {
		return err
	}
	ev := &events{out: json.NewEncoder(os.Stdout)}
	err := runConfig(*configPath, *dir, ev)
	if err != nil {
		ev.send(event{Event: "failed", Error: err.Error()})
	}
	return err
}

func main() {
	err := errors.New("sb-router run -c <config.json> [-D <каталог>] | version")
	if len(os.Args) > 1 {
		switch os.Args[1] {
		case "run":
			err = run(os.Args[2:])
		case "version":
			fmt.Println("sb-router, sing-box", singBoxVersion())
			err = nil
		}
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
