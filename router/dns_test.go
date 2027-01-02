package main

import (
	"slices"
	"testing"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/dns/transport/local"
)

// Настоящий local подходит под systemDNS: иначе watchDNS молча его пропускал бы.
var _ interface {
	adapter.DNSTransport
	systemDNS
} = (*local.Transport)(nil)

// cachedDNS — local sing-box: адреса перечитывает только после Reset.
type cachedDNS struct {
	system, cached []string
	resets         int
}

func (d *cachedDNS) Environment() []string { return d.cached }
func (d *cachedDNS) Reset()                { d.cached = d.system; d.resets++ }

func TestRefreshDNS(t *testing.T) {
	home, cloud := []string{"192.168.1.1:53", "ndots:1"}, []string{"1.1.1.1:53", "ndots:1"}
	d := &cachedDNS{system: home, cached: home}
	if refreshDNS(d.system, d) || d.resets != 0 {
		t.Fatal("DNS прежний: сброс оборвал бы текущие запросы")
	}
	d.system = cloud
	if !refreshDNS(d.system, d) || !slices.Equal(d.cached, cloud) {
		t.Fatalf("DNS сменился, а у sing-box %v", d.cached)
	}
	if refreshDNS(d.system, d) || d.resets != 1 {
		t.Fatal("повторный сброс без смены DNS")
	}
}
