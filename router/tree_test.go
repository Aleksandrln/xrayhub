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

func TestDescribe(t *testing.T) {
	now := time.Now().Add(-time.Hour)
	tree := newProcTree(fakeOS{
		1: proc(1, 0, now, `C:\Term.exe`),
		2: proc(2, 1, now.Add(time.Second), `C:\bin\curl.exe`),
		4: proc(4, 3, now, `C:\bin\bash.exe`), // родитель завершился до запуска router
	}.query)
	never := func([]string) bool { return false }
	app, _ := tree.find(2, never)
	orphan, _ := tree.find(4, never)
	for want, p := range map[string]*process{"curl.exe ← term.exe": app, "bash.exe ← ?": orphan,
		"программа неизвестна": nil, "gone.exe ← ?": {procInfo: procInfo{pid: 9, path: `C:\gone.exe`}}} {
		if got := tree.describe(p); got != want {
			t.Errorf("%q, ждали %q", got, want)
		}
	}
}
