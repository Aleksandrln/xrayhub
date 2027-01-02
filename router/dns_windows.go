package main

import (
	"context"
	"strings"
	"time"

	"github.com/sagernet/sing-box/adapter"
	C "github.com/sagernet/sing-box/constant"
	"github.com/sagernet/sing-box/dns/transport/local/systemconfig"
	"github.com/sagernet/sing-box/log"
	F "github.com/sagernet/sing/common/format"
	"github.com/sagernet/sing/service"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

// dnsSettle — адреса читаются, когда записи в реестр прекратились: смена DNS — несколько записей подряд.
const dnsSettle = time.Second

// dnsKeys — здесь Windows хранит адреса DNS адаптеров, заданные вручную и от DHCP.
var dnsKeys = []string{
	`SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces`,
	`SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces`,
}

// watchDNS: sing-box перечитывает адреса DNS, только когда меняется основной сетевой интерфейс, и после смены DNS у
// того же адаптера «напрямую» спрашивал бы прежний сервер.
func watchDNS(ctx context.Context, logger log.ContextLogger) (func(), error) {
	source := systemconfig.NewSource(ctx)
	stop, err := watchRegistry(registry.LOCAL_MACHINE, dnsKeys, dnsSettle, func() {
		source.Reset()
		now := source.Configuration()
		for _, t := range service.FromContext[adapter.DNSTransportManager](ctx).Transports() {
			if local, ok := t.(systemDNS); ok && t.Type() == C.DNSTypeLocal && refreshDNS(now.Signature(), local) {
				logger.Warn("DNS Windows сменился: ", strings.Join(F.MapToString(now.Servers), ", "))
			}
		}
	})
	if err != nil {
		source.Close()
		return nil, err
	}
	return func() {
		stop()
		source.Close()
	}, nil
}

// watchRegistry вызывает changed после изменений в разделах и подразделах, когда записи прекратились на settle, и один
// раз после запуска. stop ждёт конца changed.
func watchRegistry(root registry.Key, paths []string, settle time.Duration, changed func()) (stop func(), err error) {
	var keys []registry.Key
	var events []windows.Handle // events[0] — остановка, events[i+1] — keys[i]
	release := func() {
		for _, k := range keys {
			k.Close()
		}
		for _, e := range events {
			windows.CloseHandle(e)
		}
	}
	// Подписка — на одно изменение. Без THREAD_AGNOSTIC она кончалась бы вместе с потоком ОС, а его выбирает Go.
	arm := func(i int) error {
		return windows.RegNotifyChangeKeyValue(windows.Handle(keys[i]), true, windows.REG_NOTIFY_CHANGE_NAME|
			windows.REG_NOTIFY_CHANGE_LAST_SET|windows.REG_NOTIFY_THREAD_AGNOSTIC, events[i+1], true)
	}
	defer func() {
		if err != nil {
			release()
		}
	}()
	for i := range len(paths) + 1 {
		event, err := windows.CreateEvent(nil, 0, 0, nil)
		if err != nil {
			return nil, err
		}
		events = append(events, event)
		if i == 0 {
			continue
		}
		key, err := registry.OpenKey(root, paths[i-1], registry.NOTIFY)
		if err != nil {
			return nil, err
		}
		keys = append(keys, key)
		if err = arm(i - 1); err != nil {
			return nil, err
		}
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		quiet := uint32(settle.Milliseconds())
		for wait := quiet; ; {
			n, err := windows.WaitForMultipleObjects(events, false, wait)
			switch {
			case err != nil || n == windows.WAIT_OBJECT_0:
				return
			case n == uint32(windows.WAIT_TIMEOUT):
				changed()
				wait = windows.INFINITE
			default:
				if arm(int(n)-1) != nil {
					return
				}
				wait = quiet
			}
		}
	}()
	return func() {
		windows.SetEvent(events[0])
		<-done
		release()
	}, nil
}
