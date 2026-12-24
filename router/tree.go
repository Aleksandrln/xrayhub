package main

import (
	"strings"
	"sync"
	"time"
)

const (
	maxDepth   = 64
	sameStart  = time.Second            // время запуска из события и от системы расходится: тот же процесс
	startSkew  = 50 * time.Millisecond  // родитель запущен не позже потомка, с погрешностью
	freshFor   = 2 * time.Second        // событие о запуске могло ещё не прийти
	eventWait  = 2 * time.Second        // сколько его ждать: обычно приходит за десятки миллисекунд
	settle     = 100 * time.Millisecond // событие о предке могло отстать от события о самой программе
	forgetWait = time.Minute            // завершившийся процесс: событие о запуске потомка могло прийти позже
)

// devicePrefix — путь из события, для которого не нашлось буквы диска: от системы путь лучше.
const devicePrefix = `\Device\`

type procInfo struct {
	pid, ppid uint32
	started   time.Time // нулевое — неизвестно
	path      string
}

type process struct {
	procInfo
	parent *process // держит предка в памяти и после его завершения
	exited time.Time
	seen   time.Time // когда пришло событие о запуске
}

// procTree — процессы и их родители, в том числе завершившиеся. Родитель записывается при запуске потомка (watch),
// у запущенных раньше — по снимку; чего нет, спрашивается у системы (query).
type procTree struct {
	query func(pid uint32) (procInfo, bool)
	// late — событие о запуске пришло после того, как find вернул процесс без предков: маршрут его соединений мог
	// измениться. nil — не нужно.
	late func(path string, delay time.Duration)

	mu      sync.Mutex
	byPid   map[uint32]*process
	since   time.Time     // события приходят о запущенных с этого момента; нулевое — не приходят
	changed chan struct{} // закрывается при каждом запуске
	pruned  time.Time
	orphans map[*process]bool // отданы find без предков, моложе forgetWait
}

func newProcTree(query func(uint32) (procInfo, bool)) *procTree {
	return &procTree{query: query, byPid: map[uint32]*process{}, changed: make(chan struct{}),
		orphans: map[*process]bool{}}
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
	if live, ok := t.query(i.ppid); ok && (known == nil || !known.is(live)) {
		if p := (&process{procInfo: live}); p.before(i.started) {
			p.parent = t.parentOf(live, depth+1)
			t.byPid[live.pid] = p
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
	if p == nil || !p.is(i) || !p.exited.IsZero() {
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
	p, now := t.add(i), time.Now()
	if p.seen.IsZero() {
		p.seen = now
	}
	if t.adopt(p, now) && t.late != nil {
		go t.late(p.path, now.Sub(p.started))
	}
	close(t.changed)
	t.changed = make(chan struct{})
	if now.Sub(t.pruned) > forgetWait {
		t.pruned = now
		for pid, p := range t.byPid {
			if !p.exited.IsZero() && now.Sub(p.exited) > forgetWait {
				delete(t.byPid, pid)
			}
		}
	}
}

// adopt — под mu: процесс p, о котором пришло событие, — один из orphans или их предок.
func (t *procTree) adopt(p *process, now time.Time) bool {
	found := t.orphans[p]
	for o := range t.orphans {
		if o.parent == nil && o.ppid == p.pid && p.before(o.started) {
			o.parent, found = p, true
		}
		if o.parent != nil || now.Sub(o.started) > forgetWait {
			delete(t.orphans, o)
		}
	}
	return found
}

// exit — событие приходит с задержкой: PID уже мог достаться новому процессу, он запущен позже at.
func (t *procTree) exit(pid uint32, at time.Time) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if p := t.byPid[pid]; p != nil && p.exited.IsZero() && !p.started.After(at.Add(startSkew)) {
		p.exited = at
	}
}

// setWatching — о процессах, запущенных с момента since, приходят события.
func (t *procTree) setWatching(since time.Time) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.since = since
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

// find — процесс соединения. Если enough(пути к предкам) ложно, а родитель только что запущенной программы уже
// завершился, ждёт событий: вызывать не из потока, который разбирает пакеты. Событие о самой программе приходит после
// событий о предках: дальше ждать нечего. lost — его не было за eventWait. nil — процесса нет.
func (t *procTree) find(pid uint32, enough func([]string) bool) (p *process, lost bool) {
	if pid == 0 {
		return nil, false
	}
	begin := time.Now()
	t.mu.Lock()
	defer t.mu.Unlock()
	for {
		p = t.byPid[pid]
		if live, ok := t.query(pid); ok {
			p = t.add(live)
		}
		if p == nil {
			return nil, false
		}
		paths, top := p.walk()
		if t.since.IsZero() || top.ppid == 0 || top.started.IsZero() || top.started.Before(t.since.Add(-sameStart)) ||
			begin.Sub(top.started) > forgetWait || enough(paths) {
			return p, false
		}
		if begin.Sub(top.started) > freshFor {
			t.orphans[top] = true
			return p, false
		}
		wait := eventWait - time.Since(begin)
		if !p.seen.IsZero() {
			wait = min(wait, settle-time.Since(p.seen))
		}
		if wait <= 0 {
			t.orphans[top] = true
			return p, p.seen.IsZero()
		}
		changed := t.changed
		t.mu.Unlock()
		select {
		case <-changed:
		case <-time.After(wait):
		}
		t.mu.Lock()
	}
}
