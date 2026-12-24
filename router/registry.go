package main

import (
	"context"

	box "github.com/sagernet/sing-box"
	"github.com/sagernet/sing-box/adapter/certificate"
	"github.com/sagernet/sing-box/adapter/endpoint"
	"github.com/sagernet/sing-box/adapter/inbound"
	"github.com/sagernet/sing-box/adapter/outbound"
	boxService "github.com/sagernet/sing-box/adapter/service"
	"github.com/sagernet/sing-box/dns"
	"github.com/sagernet/sing-box/dns/transport/fakeip"
	"github.com/sagernet/sing-box/dns/transport/local"
	"github.com/sagernet/sing-box/protocol/direct"
	"github.com/sagernet/sing-box/protocol/mixed"
	"github.com/sagernet/sing-box/protocol/tun"
	"github.com/sagernet/sing-box/protocol/vless"
	"github.com/sagernet/sing/service"
)

// boxContext — части sing-box, доступные конфигу: только нужные XrayHub. Пакет include со всеми протоколами
// удвоил бы exe и память. mixed — проверка без TUN (docs/testing.md).
func boxContext(register func(*inbound.Registry, *outbound.Registry)) context.Context {
	inbounds, outbounds, resolvers := inbound.NewRegistry(), outbound.NewRegistry(), dns.NewTransportRegistry()
	tun.RegisterInbound(inbounds)
	mixed.RegisterInbound(inbounds)
	direct.RegisterOutbound(outbounds)
	vless.RegisterOutbound(outbounds)
	local.RegisterTransport(resolvers)
	fakeip.RegisterTransport(resolvers)
	register(inbounds, outbounds)
	return service.ContextWithDefaultRegistry(box.Context(context.Background(), inbounds, outbounds,
		endpoint.NewRegistry(), resolvers, boxService.NewRegistry(), certificate.NewRegistry()))
}
