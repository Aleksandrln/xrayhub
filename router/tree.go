package main

import (
	"cmp"
	"strings"
	"sync"
	"time"
)

const (
	maxDepth   = 64
	sameStart  = time.Second           // время запуска из события и от системы расходится: тот же процесс
	startSkew  = 50 * time.Millisecond // родитель запущен не позже потомка, с погрешностью
	forgetWait = time.Minute           // завершившийся процесс: событие о запуске потомка могло прийти позже
)

// devicePrefix — путь из события, для которого не нашлось буквы диска: от системы путь лучше.
const devicePrefix = `\Device\`

type procInfo struct {
	pid, ppid uint32
	started   time.Time // нулевое — неизвестно
	path      string
	exited    time.Time // нулевое — работает
}

type process struct {
	procInfo
	parent *process  // держит предка в памяти и после его завершения
	seen   time.Time // когда пришло событие о запуске
}

// procTree — процессы и их родители, в том числе завершившиеся. Родитель записывается при запуске потомка (watch),
// у запущенных раньше — по снимку; чего нет, спрашивается у системы (query): она помнит и завершившийся процесс, пока
// кто-то держит его handle.
type procTree struct {
	query func(pid uint32) (procInfo, bool)

	mu     sync.Mutex
	byPid  map[uint32]*process
	pruned time.Time
	eventWaiter
}

func newProcTree(query func(uint32) (procInfo, bool)) *procTree {
	return &procTree{query: query, byPid: map[uint32]*process{}, eventWaiter: newEventWaiter()}
}

func (p *process) is(i procInfo) bool {
	return p.started.IsZero() || i.started.IsZero() || p.started.Sub(i.started).Abs() < sameStart
}

// before — мог ли p запустить процесс, начавшийся в started: иначе это чужой процесс с освободившимся PID.
func (p *process) before(started time.Time) bool {
	if started.IsZero() {
		return true
	}
	return !p.started.After(started.Add(startSkew)) && (p.exited.IsZero() || !p.exited.Before(started.Add(-startSkew)))
}

// parentOf — под mu. Родитель может быть запущен до слежения: тогда он добавляется вместе со своими предками.
func (t *procTree) parentOf(i procInfo, depth int) *process {
	if i.ppid == 0 || i.ppid == i.pid || depth >= maxDepth {
		return nil
	}
	known := t.byPid[i.ppid]
	if found, ok := t.query(i.ppid); ok && (known == nil || !known.is(found)) {
		if p := (&process{procInfo: found}); p.before(i.started) {
			p.parent = t.parentOf(found, depth+1)
			t.byPid[found.pid] = p
			return p
		}
	}
	if known != nil && known.before(i.started) {
		return known
	}
	return nil
}

func (t *procTree) add(i procInfo) *process { // под mu
	p := t.byPid[i.pid]
	if p == nil || !p.is(i) || !p.exited.IsZero() && i.exited.IsZero() {
		p = &process{procInfo: i}
		t.byPid[i.pid] = p
	}
	if p.parent == nil {
		p.parent = t.parentOf(i, 0)
	}
	if p.path == "" || i.path != "" && !strings.HasPrefix(i.path, devicePrefix) { // в Linux exe меняет exec
		p.path = i.path
	}
	return p
}

// load — процессы из снимка.
func (t *procTree) load(procs []procInfo) {
	t.mu.Lock()
	defer t.mu.Unlock()
	for _, i := range procs {
		t.add(i)
	}
}

// start — событие: процесс запущен.
func (t *procTree) start(i procInfo) {
	t.mu.Lock()
	defer t.mu.Unlock()
	now := time.Now()
	t.arrived(t.add(i), now)
	if now.Sub(t.pruned) > forgetWait {
		t.prune(now)
	}
}

// prune — под mu: забывает давно завершившиеся процессы; предков живых держат их потомки.
func (t *procTree) prune(now time.Time) {
	t.pruned = now
	for pid, p := range t.byPid {
		if !p.exited.IsZero() && now.Sub(p.exited) > forgetWait {
			delete(t.byPid, pid)
		}
	}
}

// exit — событие приходит с задержкой: PID уже мог достаться новому процессу, он запущен позже at.
func (t *procTree) exit(pid uint32, at time.Time) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if p := t.byPid[pid]; p != nil && p.exited.IsZero() && !p.started.After(at.Add(startSkew)) {
		p.exited = at
	}
}

// walk — пути exe от процесса к предкам и последний известный предок; под mu.
func (p *process) walk() (paths []string, top *process) {
	for n := p; n != nil && len(paths) < maxDepth; n = n.parent {
		paths, top = append(paths, n.path), n
	}
	return paths, top
}

// paths — то же для открытого соединения: предки, о которых событие пришло позже, уже видны.
func (t *procTree) paths(p *process) []string {
	t.mu.Lock()
	defer t.mu.Unlock()
	paths, _ := p.walk()
	return paths
}

// describe — для лога: «curl.exe ← bash.exe ← ?»; «?» — родитель неизвестен: завершился до запуска router.
func (t *procTree) describe(p *process) string {
	if p == nil {
		return "программа неизвестна"
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	paths, top := p.walk()
	names := make([]string, 0, len(paths)+1)
	for _, path := range paths {
		names = append(names, cmp.Or(exeName(normPath(path)), "?"))
	}
	if top.parent == nil && (top.ppid != 0 || top.started.IsZero()) {
		names = append(names, "?")
	}
	return strings.Join(names, " ← ")
}
