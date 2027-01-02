package main

import (
	"context"

	"github.com/sagernet/sing-box/log"
)

// watchDNS: в Linux sing-box сам следит за resolv.conf.
func watchDNS(context.Context, log.ContextLogger) (func(), error) { return func() {}, nil }
