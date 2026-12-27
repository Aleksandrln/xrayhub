package main

import "time"

const (
	eventWait = 2 * time.Second        // после запуска ждём события о нём: обычно это десятки миллисекунд
	settle    = 100 * time.Millisecond // событие о предке могло отстать от события о самой программе
)

// eventWaiter — часть procTree: ожидание событий о запуске, без которых предки программы неизвестны, и события,
// опоздавшие к решению. Поля — под procTree.mu, late задаётся до первого события.
type eventWaiter struct {
	// late — событие о запуске пришло после того, как find вернул процесс без предков: маршрут его соединений мог
	// измениться. nil — не нужно.
	late    func(path string, delay time.Duration)
	since   time.Time         // события приходят о запущенных с этого момента; нулевое — не приходят
	changed chan struct{}     // закрывается при каждом запуске
	orphans map[*process]bool // отданы find без предков, моложе forgetWait
}

func newEventWaiter() eventWaiter {
	return eventWaiter{changed: make(chan struct{}), orphans: map[*process]bool{}}
}

// setWatching — о процессах, запущенных с момента since, приходят события.
func (t *procTree) setWatching(since time.Time) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.since = since
}

// find — процесс соединения. Если enough(пути к предкам) ложно, а родитель только что запущенной программы уже
// завершился, ждёт событий: вызывать не из потока, который разбирает пакеты. lost — ждали, но события о программе не
// было. nil — процесса нет.
func (t *procTree) find(pid uint32, enough func([]string) bool) (p *process, lost bool) {
	if pid == 0 {
		return nil, false
	}
	begin := time.Now()
	t.mu.Lock()
	defer t.mu.Unlock()
	for waited := false; ; waited = true {
		p = t.byPid[pid]
		if found, ok := t.query(pid); ok {
			p = t.add(found)
		}
		if p == nil {
			return nil, false
		}
		paths, top := p.walk()
		if !t.expects(top, begin) || enough(paths) {
			return p, false
		}
		wait := waitLeft(p, top, begin)
		if wait <= 0 {
			t.orphans[top] = true
			return p, waited && p.seen.IsZero()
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

// expects — под mu: родитель процесса top неизвестен, но о нём ещё может прийти событие.
func (w *eventWaiter) expects(top *process, begin time.Time) bool {
	return !w.since.IsZero() && top.ppid != 0 && !top.started.IsZero() &&
		!top.started.Before(w.since.Add(-sameStart)) && begin.Sub(top.started) <= forgetWait
}

// waitLeft — под mu: сколько ещё ждать события о родителе top, последнего известного предка p. Срок — от запуска top.
// Событие о самой программе приходит после событий о предках: дальше ждать нечего.
func waitLeft(p, top *process, begin time.Time) time.Duration {
	age := max(0, begin.Sub(top.started)) + time.Since(begin) // часы могли перевести назад
	if p.seen.IsZero() {
		return eventWait - age
	}
	return min(eventWait-age, settle-time.Since(p.seen))
}

// arrived — под mu: пришло событие о запуске p. Будит find и сообщает, если соединения решены без этого события.
func (w *eventWaiter) arrived(p *process, now time.Time) {
	if p.seen.IsZero() {
		p.seen = now
	}
	if w.adopt(p, now) && w.late != nil {
		go w.late(p.path, now.Sub(p.started))
	}
	close(w.changed)
	w.changed = make(chan struct{})
}

// adopt — под mu: процесс p, о котором пришло событие, — один из orphans или их предок.
func (w *eventWaiter) adopt(p *process, now time.Time) bool {
	found := w.orphans[p]
	for o := range w.orphans {
		if o.parent == nil && o.ppid == p.pid && p.before(o.started) {
			o.parent, found = p, true
		}
		if o.parent != nil || now.Sub(o.started) > forgetWait {
			delete(w.orphans, o)
		}
	}
	return found
}
