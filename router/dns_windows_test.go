package main

import (
	"testing"
	"time"

	"golang.org/x/sys/windows/registry"
)

func TestWatchKey(t *testing.T) {
	const path, adapter = `Software\XrayHubRouterTest`, `Software\XrayHubRouterTest\adapter`
	key, _, err := registry.CreateKey(registry.CURRENT_USER, adapter, registry.SET_VALUE|registry.QUERY_VALUE)
	if err != nil {
		t.Fatal(err)
	}
	remove := func() {
		key.Close()
		registry.DeleteKey(registry.CURRENT_USER, adapter)
		registry.DeleteKey(registry.CURRENT_USER, path)
	}
	t.Cleanup(remove)
	read, failed := make(chan string, 100), make(chan error, 1)
	go func() {
		failed <- watchKey(registry.CURRENT_USER, path, func() {
			servers, _, _ := key.GetStringValue("NameServer")
			read <- servers
		})
	}()
	wait := func(want string) {
		t.Helper()
		for timeout := time.After(5 * time.Second); ; {
			select {
			case got := <-read:
				if got == want {
					return
				}
			case <-timeout:
				t.Fatalf("не прочитано %q", want)
			}
		}
	}
	wait("")
	for _, servers := range []string{"1.1.1.1", "9.9.9.9"} { // вторая смена — подписка возобновлена
		for _, value := range []string{"", servers} {
			if err = key.SetStringValue("NameServer", value); err != nil {
				t.Fatal(err)
			}
		}
		wait(servers)
	}
	remove()
	select {
	case err = <-failed:
		if err == nil {
			t.Fatal("раздел удалён, а ошибки нет")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("раздел удалён, а слежение не кончилось")
	}
}
