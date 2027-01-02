package main

import (
	"testing"
	"time"

	"golang.org/x/sys/windows/registry"
)

func TestWatchRegistry(t *testing.T) {
	const path, adapter = `Software\XrayHubRouterTest`, `Software\XrayHubRouterTest\adapter`
	key, _, err := registry.CreateKey(registry.CURRENT_USER, adapter, registry.SET_VALUE)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		key.Close()
		registry.DeleteKey(registry.CURRENT_USER, adapter)
		registry.DeleteKey(registry.CURRENT_USER, path)
	})
	const settle = 200 * time.Millisecond
	calls := make(chan struct{}, 100)
	stop, err := watchRegistry(registry.CURRENT_USER, []string{path}, settle, func() { calls <- struct{}{} })
	if err != nil {
		t.Fatal(err)
	}
	once := func(when string) {
		t.Helper()
		select {
		case <-calls:
		case <-time.After(3 * time.Second):
			t.Fatalf("%s: нет вызова", when)
		}
		select {
		case <-calls:
			t.Fatalf("%s: лишний вызов", when)
		case <-time.After(3 * settle):
		}
	}
	once("после запуска")
	for _, servers := range []string{"1.1.1.1", "9.9.9.9"} { // вторая смена — подписка возобновлена
		for _, name := range []string{"NameServer", "ProfileNameServer"} {
			if err = key.SetStringValue(name, servers); err != nil {
				t.Fatal(err)
			}
		}
		once("DNS " + servers)
	}
	stop()
	key.SetStringValue("NameServer", "8.8.8.8")
	select {
	case <-calls:
		t.Fatal("вызов после остановки")
	case <-time.After(3 * settle):
	}
}
