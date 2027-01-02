package main

import (
	"context"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/dns/transport/local"
	"github.com/sagernet/sing-box/dns/transport/local/systemconfig"
	"github.com/sagernet/sing-box/log"
	F "github.com/sagernet/sing/common/format"
	"github.com/sagernet/sing/service"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

// dnsSettle — пауза после первой записи в реестр: смена DNS — несколько записей подряд.
const dnsSettle = time.Second

// dnsChanges — добавлен или удалён адаптер, записано значение. Без THREAD_AGNOSTIC подписка кончалась бы вместе с
// потоком ОС, а его выбирает Go.
const dnsChanges = windows.REG_NOTIFY_CHANGE_NAME | windows.REG_NOTIFY_CHANGE_LAST_SET |
	windows.REG_NOTIFY_THREAD_AGNOSTIC

// dnsKeys — здесь Windows хранит адреса DNS адаптеров, заданные вручную и от DHCP.
var dnsKeys = []string{
	`SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces`,
	`SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces`,
}

// watchDNS до конца процесса следит за DNS Windows: sing-box перечитывает адреса, только когда меняется основной
// сетевой интерфейс, и после смены DNS у того же адаптера «напрямую» спрашивал бы прежний сервер.
func watchDNS(ctx context.Context, logger log.ContextLogger) {
	source := systemconfig.NewSource(ctx)
	var mu sync.Mutex
	refresh := func() {
		mu.Lock()
		defer mu.Unlock()
		source.Reset()
		now := source.Configuration()
		for _, t := range service.FromContext[adapter.DNSTransportManager](ctx).Transports() {
			// Сброс обрывает текущие запросы, поэтому — только если адреса другие. Кэш ответов чистить не нужно:
			// адреса — часть ключа.
			if t, ok := t.(*local.Transport); ok && !slices.Equal(now.Signature(), t.Environment()) {
				t.Reset()
				logger.Warn("DNS Windows сменился: ", strings.Join(F.MapToString(now.Servers), ", "))
			}
		}
	}
	for _, path := range dnsKeys {
		go func() {
			logger.Warn("смена DNS Windows не отслеживается: ", watchKey(registry.LOCAL_MACHINE, path, refresh))
		}()
	}
}

// watchKey вызывает changed после запуска и после изменений в разделе и подразделах. Возвращается только с ошибкой.
func watchKey(root registry.Key, path string, changed func()) error {
	key, err := registry.OpenKey(root, path, registry.NOTIFY)
	if err != nil {
		return err
	}
	defer key.Close()
	event, err := windows.CreateEvent(nil, 0, 0, nil)
	if err != nil {
		return err
	}
	defer windows.CloseHandle(event)
	for {
		time.Sleep(dnsSettle)
		// Подписка — на одно изменение, поэтому возобновляется до changed: запись во время чтения не теряется.
		err = windows.RegNotifyChangeKeyValue(windows.Handle(key), true, dnsChanges, event, true)
		if err != nil {
			return err
		}
		changed()
		if _, err = windows.WaitForSingleObject(event, windows.INFINITE); err != nil {
			return err
		}
	}
}
