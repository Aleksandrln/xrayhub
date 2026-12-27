package main

import (
	"context"
	"crypto/tls"
	"net"
	"net/http"
	"net/url"
	"sync"
	"time"

	M "github.com/sagernet/sing/common/metadata"
)

const pingIdle = time.Minute // соединение замера без запросов закрывается

var pingPorts = map[string]string{"https": "443", "http": "80"} // тест подставляет свои

// groupPing — замер задержки до адреса через группу: запрос HEAD по открытому соединению занимает столько же, сколько
// занял бы ping с сервера группы плюс путь до сервера. Первый запрос дольше: соединение ещё открывается.
type groupPing struct {
	ctx     context.Context
	cancel  context.CancelFunc
	http    *http.Transport
	schemes sync.Map // хост → схема, ответившая первой
}

func newGroupPing(r *router, id string) *groupPing {
	g := &groupPing{}
	g.ctx, g.cancel = context.WithCancel(r.ctx)
	g.http = &http.Transport{
		DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			out, err := r.exit(verdict{target: target{actionGroup, id}})
			if err != nil {
				return nil, err
			}
			return out.DialContext(ctx, network, M.ParseSocksaddr(addr))
		},
		TLSClientConfig:        &tls.Config{InsecureSkipVerify: true}, // важно только время ответа
		TLSHandshakeTimeout:    pingTimeout,
		IdleConnTimeout:        pingIdle,
		MaxIdleConnsPerHost:    1,
		DisableCompression:     true,
		MaxResponseHeaderBytes: 64 << 10,
	}
	return g
}

// answers ждёт ответа хоста: пока неизвестно, какой порт отвечает, — запросы сразу на оба.
func (g *groupPing) answers(host string) bool {
	ctx, cancel := context.WithTimeout(g.ctx, pingTimeout)
	defer cancel()
	schemes := []string{"https", "http"}
	if s, ok := g.schemes.Load(host); ok {
		schemes = []string{s.(string)}
	}
	results := make(chan string, len(schemes))
	for _, s := range schemes {
		go func() {
			if !g.request(ctx, s, host) {
				s = ""
			}
			results <- s
		}()
	}
	for range schemes {
		if s := <-results; s != "" {
			g.schemes.Store(host, s)
			return true
		}
	}
	g.schemes.Delete(host)
	return false
}

func (g *groupPing) request(ctx context.Context, scheme, host string) bool {
	u := url.URL{Scheme: scheme, Host: net.JoinHostPort(host, pingPorts[scheme]), Path: "/"}
	req, err := http.NewRequestWithContext(ctx, http.MethodHead, u.String(), nil)
	if err != nil {
		return false
	}
	req.Header.Set("User-Agent", "") // пустой не отправляется
	resp, err := g.http.RoundTrip(req)
	if err != nil {
		return false
	}
	resp.Body.Close()
	return true
}
