package main

import (
	"context"
	"net/netip"
	"os"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"

	"github.com/0xrawsec/golang-etw/etw"
	"github.com/sagernet/sing/common/winiphlpapi"
	"golang.org/x/sys/windows"
)

const (
	systemPid = 4
	etwName   = "XrayHubProcesses"
	// Microsoft-Windows-Kernel-Process, WINEVENT_KEYWORD_PROCESS
	kernelProcess   = "{22FB2CD6-0E7B-422B-A0C7-2FAD1FD0E716}"
	keywordProcess  = 0x10
	levelInfo       = 4
	eventStart      = 1
	eventStop       = 2
	devicePathChars = 512
	// EVENT_TRACE_USE_MS_FLUSH_TIMER: таймер сеанса в миллисекундах, а не секундах. Есть с Windows 7, но не описан.
	useMsFlushTimer = 0x10
	flushEvery      = 50
)

func initProcesses() error { return winiphlpapi.LoadExtendedTable() }

func findPid(network string, source netip.AddrPort) (uint32, error) {
	return winiphlpapi.FindPid(network, source)
}

// queryProcess — процесс; false — его нет или к нему нет доступа. Завершившийся виден, пока кто-то держит его handle:
// терминал Cygwin (MobaXterm, Git Bash) держит так процесс, запустивший bash, — без него предков у bash нет.
func queryProcess(pid uint32) (procInfo, bool) {
	if pid == 0 {
		return procInfo{}, false
	}
	h, err := windows.OpenProcess(windows.PROCESS_QUERY_LIMITED_INFORMATION, false, pid)
	if err != nil {
		return procInfo{}, false
	}
	defer windows.CloseHandle(h)
	var basic windows.PROCESS_BASIC_INFORMATION
	if windows.NtQueryInformationProcess(h, windows.ProcessBasicInformation, unsafe.Pointer(&basic),
		uint32(unsafe.Sizeof(basic)), nil) != nil {
		return procInfo{}, false
	}
	var created, exited, kernel, user windows.Filetime
	if windows.GetProcessTimes(h, &created, &exited, &kernel, &user) != nil {
		return procInfo{}, false
	}
	i := procInfo{pid: pid, ppid: uint32(basic.InheritedFromUniqueProcessId),
		started: time.Unix(0, created.Nanoseconds())}
	if exited != (windows.Filetime{}) {
		i.exited = time.Unix(0, exited.Nanoseconds())
	}
	if pid == systemPid {
		i.path = "System"
		return i, true
	}
	if i.path = imagePath(h, 0); i.path == "" { // у завершившегося есть только путь с именем устройства
		i.path = drivePath(devices(), imagePath(h, windows.PROCESS_NAME_NATIVE))
	}
	return i, true
}

// imagePath вызывается на каждое соединение: 64 КБ на самый длинный путь — только если короткого буфера не хватило.
func imagePath(h windows.Handle, flags uint32) string {
	for _, size := range []uint32{windows.MAX_PATH, windows.MAX_LONG_PATH} {
		buf := make([]uint16, size)
		err := windows.QueryFullProcessImageName(h, flags, &buf[0], &size)
		if err == nil {
			return windows.UTF16ToString(buf[:size])
		}
		if err != windows.ERROR_INSUFFICIENT_BUFFER {
			break
		}
	}
	return ""
}

// snapshot — процессы, предки раньше потомков. Нет доступа — только имя, без времени запуска.
func snapshot() ([]procInfo, error) {
	h, err := windows.CreateToolhelp32Snapshot(windows.TH32CS_SNAPPROCESS, 0)
	if err != nil {
		return nil, err
	}
	defer windows.CloseHandle(h)
	var out []procInfo
	e := windows.ProcessEntry32{Size: uint32(unsafe.Sizeof(windows.ProcessEntry32{}))}
	for err = windows.Process32First(h, &e); err == nil; err = windows.Process32Next(h, &e) {
		if e.ProcessID == 0 {
			continue
		}
		i, ok := queryProcess(e.ProcessID)
		if !ok {
			i = procInfo{pid: e.ProcessID, ppid: e.ParentProcessID}
		}
		if i.path == "" {
			i.path = windows.UTF16ToString(e.ExeFile[:])
		}
		out = append(out, i)
	}
	slices.SortStableFunc(out, func(a, b procInfo) int { return a.started.Compare(b.started) })
	return out, nil
}

// devices — «\device\harddiskvolume3» → «C:»: в событиях путь к exe — с именем устройства.
func devices() map[string]string {
	out := map[string]string{}
	buf := make([]uint16, devicePathChars)
	for c := 'A'; c <= 'Z'; c++ {
		drive := string(c) + ":"
		name, _ := windows.UTF16PtrFromString(drive)
		if n, err := windows.QueryDosDevice(name, &buf[0], uint32(len(buf))); err == nil && n > 0 {
			out[strings.ToLower(windows.UTF16ToString(buf))] = drive
		}
	}
	return out
}

func drivePath(devs map[string]string, path string) string {
	rest, ok := strings.CutPrefix(path, devicePrefix)
	if !ok {
		return path
	}
	volume, file, _ := strings.Cut(rest, `\`)
	if drive := devs[strings.ToLower(devicePrefix+volume)]; drive != "" {
		return drive + `\` + file
	}
	return path
}

func eventPid(e *etw.Event, field string) uint32 {
	s, _ := e.EventData[field].(string)
	n, _ := strconv.ParseUint(s, 0, 32)
	return uint32(n)
}

// etwSession — сеанс ETW по имени: библиотека не даёт задать режим и таймер.
type etwSession string

func (s etwSession) TraceName() string         { return string(s) }
func (s etwSession) Providers() []etw.Provider { return nil }

// start: по умолчанию события приходят через 1–2 с, с этими режимом и таймером — за десятки миллисекунд.
func (s etwSession) start() error {
	name, err := windows.UTF16PtrFromString(string(s))
	if err != nil {
		return err
	}
	guid, err := etw.ParseGUID(kernelProcess)
	if err != nil {
		return err
	}
	var handle syscall.Handle
	open := func() error {
		props := etw.NewRealTimeEventTraceSessionProperties(string(s))
		props.LogFileMode |= etw.EVENT_TRACE_NO_PER_PROCESSOR_BUFFERING | useMsFlushTimer
		props.FlushTimer = flushEvery
		return etw.StartTrace(&handle, name, props)
	}
	if err = open(); err == etw.ERROR_ALREADY_EXISTS { // остался после сбоя
		s.stop()
		err = open()
	}
	if err != nil {
		return err
	}
	err = etw.EnableTraceEx2(handle, guid, etw.EVENT_CONTROL_CODE_ENABLE_PROVIDER, levelInfo, keywordProcess, 0, 0,
		&etw.EnableTraceParameters{Version: 2})
	if err != nil {
		s.stop()
	}
	return err
}

func (s etwSession) stop() {
	if name, err := windows.UTF16PtrFromString(string(s)); err == nil {
		props := etw.NewRealTimeEventTraceSessionProperties(string(s))
		_ = etw.ControlTrace(0, name, props, etw.EVENT_TRACE_CONTROL_STOP)
	}
}

func watch(t *procTree) (func(), error) { return etwSession(etwName).watch(t) }

// watch — события ETW о запуске и завершении процессов. Отбираются здесь по номеру: фильтр библиотеки передаёт
// системе указатель, невидимый сборщику мусора.
func (s etwSession) watch(t *procTree) (func(), error) {
	if err := s.start(); err != nil {
		return nil, os.NewSyscallError("ETW", err)
	}
	c := etw.NewRealTimeConsumer(context.Background()).FromSessions(s)
	c.EventRecordCallback = func(r *etw.EventRecord) bool {
		id := r.EventHeader.EventDescriptor.Id
		return id == eventStart || id == eventStop
	}
	c.EventRecordHelperCallback = nil
	devs := devices()
	c.EventCallback = func(e *etw.Event) error {
		if e == nil {
			return nil
		}
		pid, at := eventPid(e, "ProcessID"), e.System.TimeCreated.SystemTime
		if pid == 0 {
			return nil
		}
		if e.System.EventID == eventStop {
			t.exit(pid, at)
			return nil
		}
		image, _ := e.EventData["ImageName"].(string)
		path := drivePath(devs, image)
		if strings.HasPrefix(path, devicePrefix) { // диск подключён позже
			devs = devices()
			path = drivePath(devs, image)
		}
		t.start(procInfo{pid: pid, ppid: eventPid(e, "ParentProcessID"), started: at, path: path})
		return nil
	}
	if err := c.Start(); err != nil {
		s.stop()
		return nil, err
	}
	return func() {
		s.stop()
		c.Stop()
	}, nil
}
