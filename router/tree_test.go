package main

import (
	"slices"
	"testing"
	"time"
)

// fakeOS — живые процессы, которые видит query.
type fakeOS map[uint32]procInfo

func (o fakeOS) query(pid uint32) (procInfo, bool) { i, ok := o[pid]; return i, ok }

func proc(pid, ppid uint32, started time.Time, path string) procInfo {
	return procInfo{pid, ppid, started, path}
}

func wantChain(t *testing.T, tree *procTree, pid uint32, want ...string) {
	t.Helper()
	p, lost := tree.find(pid, func([]string) bool { return false })
	if got := tree.paths(p); !slices.Equal(got, want) || lost {
		t.Errorf("цепочка %v, ждали %v; потеряно: %v", got, want, lost)
	}
}

func TestChainOfLiveProcesses(t *testing.T) {
	now := time.Now().Add(-time.Hour)
	wantChain(t, newProcTree(fakeOS{
		1: proc(1, 0, now, "root"),
		2: proc(2, 1, now.Add(time.Second), "app"),
		3: proc(3, 2, now.Add(2*time.Second), "child"),
	}.query), 3, "child", "app", "root")
}

func TestExitedParentIsRemembered(t *testing.T) {
	now := time.Now().Add(-time.Hour)
	os := fakeOS{1: proc(1, 0, now, "app"), 3: proc(3, 2, now.Add(2*time.Second), "child")}
	tree := newProcTree(os.query)
	tree.start(os[1])
	tree.start(proc(2, 1, now.Add(time.Second), "cmd"))
	tree.start(os[3])
	tree.exit(2, now.Add(3*time.Second))
	wantChain(t, tree, 3, "child", "cmd", "app")
	// PID промежуточного процесса забыт и достался другому: у потомка — прежний родитель
	os[2] = proc(2, 0, now.Add(time.Minute), "other")
	tree.start(os[2])
	wantChain(t, tree, 3, "child", "cmd", "app")
	wantChain(t, tree, 2, "other")
}

func TestReusedParentPid(t *testing.T) {
	now := time.Now().Add(-time.Hour)
	os := fakeOS{2: proc(2, 0, now.Add(time.Minute), "other"), 3: proc(3, 2, now, "child")}
	wantChain(t, newProcTree(os.query), 3, "child")
}

func TestLateExitOfPreviousProcess(t *testing.T) {
	now := time.Now().Add(-time.Hour)
	os := fakeOS{2: proc(2, 0, now, "app")}
	tree := newProcTree(os.query)
	tree.start(os[2])
	tree.exit(2, now.Add(-time.Second)) // прежний процесс с тем же PID
	delete(os, 2)
	os[3] = proc(3, 2, now.Add(time.Second), "child")
	wantChain(t, tree, 3, "child", "app")
}

func TestExecChangesPath(t *testing.T) {
	now := time.Now().Add(-time.Hour)
	tree := newProcTree(fakeOS{}.query)
	tree.start(proc(2, 0, now, "sh"))
	tree.start(proc(2, 0, now, "app"))
	tree.start(proc(2, 0, now, `\Device\Mup\app`))
	wantChain(t, tree, 2, "app")
}

func TestFreshProcessWaitsForEvent(t *testing.T) {
	now := time.Now()
	os := fakeOS{1: proc(1, 0, now.Add(-time.Hour), "app"), 3: proc(3, 2, now, "child")}
	tree := newProcTree(os.query)
	tree.setWatching(time.Now().Add(-time.Hour))
	go func() {
		time.Sleep(100 * time.Millisecond)
		tree.start(proc(2, 1, now.Add(-10*time.Millisecond), "cmd"))
		tree.exit(2, now.Add(10*time.Millisecond))
		tree.start(os[3])
	}()
	wantChain(t, tree, 3, "child", "cmd", "app")
	if d := time.Since(now); d > 500*time.Millisecond {
		t.Errorf("ждали %s", d)
	}
}

// Посредник жив и найден через систему, а его родитель — программа правила — уже завершился.
func TestWaitsForGrandparent(t *testing.T) {
	now := time.Now()
	os := fakeOS{1: proc(1, 0, now.Add(-time.Hour), "root"), 3: proc(3, 2, now.Add(-20*time.Millisecond), "cmd"),
		4: proc(4, 3, now, "child")}
	tree := newProcTree(os.query)
	tree.setWatching(now.Add(-time.Hour))
	go func() {
		time.Sleep(50 * time.Millisecond)
		tree.start(proc(2, 1, now.Add(-40*time.Millisecond), "app"))
		tree.start(os[3])
		tree.exit(2, now.Add(-10*time.Millisecond))
		tree.start(os[4])
	}()
	wantChain(t, tree, 4, "child", "cmd", "app", "root")
}

func TestOldOrphanDoesNotWait(t *testing.T) {
	os := fakeOS{3: proc(3, 2, time.Now().Add(-time.Minute), "child")}
	tree := newProcTree(os.query)
	tree.setWatching(time.Now().Add(-time.Hour))
	begin := time.Now()
	wantChain(t, tree, 3, "child")
	if d := time.Since(begin); d > 100*time.Millisecond {
		t.Errorf("ждали %s", d)
	}
}

// Предка не нашлось: ждать нечего, когда пришло событие о самой программе, она запущена до слежения или правила не
// зависят от предков.
func TestNoUselessWait(t *testing.T) {
	now := time.Now()
	never := func([]string) bool { return false }
	for name, c := range map[string]struct {
		since  time.Time
		event  bool
		enough func([]string) bool
	}{
		"событие пришло":       {now.Add(-time.Hour), true, never},
		"запущена до слежения": {now.Add(2 * time.Second), false, never},
		"предки не важны":      {now.Add(-time.Hour), false, func([]string) bool { return true }},
	} {
		os := fakeOS{3: proc(3, 2, now, "child")}
		tree := newProcTree(os.query)
		tree.setWatching(c.since)
		if c.event {
			go tree.start(os[3])
		}
		begin := time.Now()
		p, lost := tree.find(3, c.enough)
		if d := time.Since(begin); lost || p == nil || d > 500*time.Millisecond {
			t.Errorf("%s: %s, потеряно: %v", name, d, lost)
		}
	}
}

// Срок — от запуска программы: запущенной раньше остаётся меньше. Часы перевели назад — не дольше eventWait.
func TestWaitCountsFromLaunch(t *testing.T) {
	for started, want := range map[time.Duration]time.Duration{
		-1700 * time.Millisecond: eventWait - 1700*time.Millisecond,
		time.Hour:                eventWait,
	} {
		begin := time.Now()
		tree := newProcTree(fakeOS{3: proc(3, 2, begin.Add(started), "child")}.query)
		tree.setWatching(begin.Add(-time.Hour))
		_, lost := tree.find(3, func([]string) bool { return false })
		if d := time.Since(begin); !lost || (d-want).Abs() > 250*time.Millisecond {
			t.Errorf("запущена %s: ждали %s, нужно %s; потеряно: %v", started, d, want, lost)
		}
	}
}

func TestLostEvent(t *testing.T) {
	os := fakeOS{3: proc(3, 2, time.Now(), "child")}
	tree := newProcTree(os.query)
	tree.setWatching(time.Now())
	begin := time.Now()
	p, lost := tree.find(3, func([]string) bool { return false })
	if d := time.Since(begin); !lost || d < eventWait-100*time.Millisecond || d > eventWait+time.Second {
		t.Errorf("ждали %s, потеряно: %v", d, lost)
	}
	// Предки, узнанные позже, видны открытому соединению: новые правила решают уже с ними.
	tree.start(proc(2, 0, time.Now().Add(-10*time.Second), "app"))
	tree.start(os[3])
	if got := tree.paths(p); !slices.Equal(got, []string{"child", "app"}) {
		t.Errorf("цепочка %v", got)
	}
}

// Соединения решены без предков, событие пришло позже — о самом процессе или, не по порядку, о его родителе.
func TestLateEvent(t *testing.T) {
	now := time.Now()
	app := proc(2, 0, now.Add(-4*time.Second), "app")
	os := fakeOS{3: proc(3, 2, now.Add(-3*time.Second), "child")} // старше eventWait: find не ждёт
	for name, events := range map[string][]procInfo{"по порядку": {app, os[3]}, "родитель позже": {os[3], app}} {
		tree := newProcTree(os.query)
		tree.setWatching(now.Add(-time.Hour))
		late := make(chan string, 9)
		tree.late = func(path string, _ time.Duration) { late <- path }
		p, _ := tree.find(3, func([]string) bool { return false })
		tree.start(proc(9, 0, now, "other")) // чужое событие ничего не меняет
		for _, e := range events {
			tree.start(e)
		}
		select {
		case <-late:
		case <-time.After(time.Second):
			t.Errorf("%s: late не вызван", name)
		}
		if got := tree.paths(p); !slices.Equal(got, []string{"child", "app"}) || len(tree.orphans) != 0 {
			t.Errorf("%s: %v, осталось %d", name, got, len(tree.orphans))
		}
		for len(late) > 0 {
			if path := <-late; path == "other" {
				t.Errorf("%s: late от чужого события", name)
			}
		}
	}
}

func TestExitedProcessIsForgotten(t *testing.T) {
	old := time.Now().Add(-time.Hour)
	tree := newProcTree(fakeOS{}.query)
	tree.start(proc(5, 0, old, "gone"))
	tree.exit(5, old)
	tree.pruned = old
	tree.start(proc(6, 0, old, "next"))
	if len(tree.byPid) != 1 {
		t.Errorf("в памяти %d процессов", len(tree.byPid))
	}
}
