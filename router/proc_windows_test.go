package main

import (
	"fmt"
	"os"
	"os/exec"
	"testing"
	"time"

	"golang.org/x/sys/windows"
)

// TestEventsArriveSoon — события ETW приходят за доли секунды: на них держится наследование правил. Нужны права
// администратора.
func TestEventsArriveSoon(t *testing.T) {
	if !windows.GetCurrentProcessToken().IsElevated() {
		t.Skip("нужны права администратора")
	}
	tree := newProcTree(queryProcess)
	stop, err := etwSession(fmt.Sprint("XrayHubTest", os.Getpid())).watch(tree)
	if err != nil {
		t.Fatal(err)
	}
	defer stop()
	time.Sleep(500 * time.Millisecond)
	for range 8 {
		cmd := exec.Command("cmd.exe", "/c", "exit")
		if err := cmd.Start(); err != nil {
			t.Fatal(err)
		}
		begin, pid := time.Now(), uint32(cmd.Process.Pid)
		_ = cmd.Wait()
		for !seen(tree, pid) && time.Since(begin) < eventWait {
			time.Sleep(time.Millisecond)
		}
		if d := time.Since(begin); d > 500*time.Millisecond {
			t.Errorf("событие через %s", d)
		} else {
			t.Log(d.Round(time.Millisecond))
		}
		time.Sleep(130 * time.Millisecond)
	}
}

// TestExitedProcessIsVisible — завершившийся процесс виден, пока держат его handle.
func TestExitedProcessIsVisible(t *testing.T) {
	cmd := exec.Command("cmd.exe", "/c", "exit")
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	pid := uint32(cmd.Process.Pid)
	h, err := windows.OpenProcess(windows.PROCESS_QUERY_LIMITED_INFORMATION, false, pid)
	if err != nil {
		t.Fatal(err)
	}
	defer windows.CloseHandle(h)
	_ = cmd.Wait()
	i, ok := queryProcess(pid)
	if !ok || i.ppid != uint32(os.Getpid()) || i.exited.IsZero() || exeName(normPath(i.path)) != "cmd.exe" {
		t.Errorf("%+v, %v", i, ok)
	}
}

func seen(t *procTree, pid uint32) bool {
	t.mu.Lock()
	defer t.mu.Unlock()
	p := t.byPid[pid]
	return p != nil && !p.seen.IsZero()
}
