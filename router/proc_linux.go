package main

import (
	"encoding/hex"
	"errors"
	"fmt"
	"net/netip"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	pollEvery  = 100 * time.Millisecond
	clockTicks = 100 // USER_HZ
)

var bootTime = sync.OnceValue(func() time.Time {
	stat, _ := os.ReadFile("/proc/stat")
	_, rest, _ := strings.Cut(string(stat), "\nbtime ")
	line, _, _ := strings.Cut(rest, "\n")
	sec, _ := strconv.ParseInt(line, 10, 64)
	return time.Unix(sec, 0)
})

func initProcesses() error { return nil }

func queryProcess(pid uint32) (procInfo, bool) {
	stat, err := os.ReadFile(fmt.Sprintf("/proc/%d/stat", pid))
	if err != nil {
		return procInfo{}, false
	}
	s := string(stat)
	f := strings.Fields(s[strings.LastIndexByte(s, ')')+1:]) // с поля 3: state, ppid, …, 22: starttime
	if len(f) < 20 || f[0] == "Z" {
		return procInfo{}, false
	}
	ppid, _ := strconv.ParseUint(f[1], 10, 32)
	ticks, _ := strconv.ParseInt(f[19], 10, 64)
	path, _ := os.Readlink(fmt.Sprintf("/proc/%d/exe", pid))
	return procInfo{pid: pid, ppid: uint32(ppid),
		started: bootTime().Add(time.Duration(ticks) * time.Second / clockTicks), path: path}, true
}

func snapshot() ([]procInfo, error) {
	entries, err := os.ReadDir("/proc")
	if err != nil {
		return nil, err
	}
	var out []procInfo
	for _, e := range entries {
		if pid, err := strconv.ParseUint(e.Name(), 10, 32); err == nil {
			if i, ok := queryProcess(uint32(pid)); ok {
				out = append(out, i)
			}
		}
	}
	return out, nil
}

// watch — опрос /proc: событий о процессах без лишних прав в Linux нет.
func watch(t *procTree) (func(), error) {
	done := make(chan struct{})
	go func() {
		known := map[uint32]string{}
		for {
			select {
			case <-done:
				return
			case <-time.After(pollEvery):
			}
			procs, _ := snapshot()
			now := map[uint32]string{}
			for _, i := range procs {
				now[i.pid] = i.path
				if path, ok := known[i.pid]; !ok || path != i.path { // exec меняет exe
					t.start(i)
				}
			}
			for pid := range known {
				if _, ok := now[pid]; !ok {
					t.exit(pid, time.Now())
				}
			}
			known = now
		}
	}()
	return func() { close(done) }, nil
}

// localAddress — «адрес:порт» из /proc/net: слова адреса записаны в порядке байтов процессора (little-endian).
func localAddress(field string) netip.AddrPort {
	addr, port, _ := strings.Cut(field, ":")
	b, err := hex.DecodeString(addr)
	n, portErr := strconv.ParseUint(port, 16, 16)
	if err != nil || portErr != nil || len(b)%4 != 0 {
		return netip.AddrPort{}
	}
	for i := 0; i < len(b); i += 4 {
		b[i], b[i+1], b[i+2], b[i+3] = b[i+3], b[i+2], b[i+1], b[i]
	}
	a, _ := netip.AddrFromSlice(b)
	return netip.AddrPortFrom(a.Unmap(), uint16(n))
}

// socketInode — сокет с локальным адресом source, иначе (UDP) — на всех адресах. Одного порта мало: у исходящих
// соединений с разных адресов он совпадает.
func socketInode(network string, source netip.AddrPort) string {
	wildcard := ""
	for _, name := range []string{network, network + "6"} {
		table, _ := os.ReadFile("/proc/net/" + name)
		for _, line := range strings.Split(string(table), "\n") {
			f := strings.Fields(line)
			if len(f) < 10 || f[9] == "0" {
				continue
			}
			local := localAddress(f[1])
			if local == source {
				return f[9]
			}
			if local.Port() == source.Port() && local.Addr().IsUnspecified() {
				wildcard = f[9]
			}
		}
	}
	return wildcard
}

func findPid(network string, source netip.AddrPort) (uint32, error) {
	inode := socketInode(network, netip.AddrPortFrom(source.Addr().Unmap(), source.Port()))
	if inode == "" {
		return 0, errors.New("сокет не найден")
	}
	links, _ := filepath.Glob("/proc/[0-9]*/fd/*")
	for _, l := range links {
		if to, _ := os.Readlink(l); to == "socket:["+inode+"]" {
			pid, err := strconv.ParseUint(strings.Split(l, "/")[2], 10, 32)
			return uint32(pid), err
		}
	}
	return 0, errors.New("процесс не найден")
}
