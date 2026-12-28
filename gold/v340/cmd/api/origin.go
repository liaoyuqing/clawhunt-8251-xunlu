package main

import (
	"net"
	"net/http"
	"os"
	"strings"
	"sync"
	"time"
)

// proxyTrust caches the addresses of the edge proxy. Only a peer that resolves
// to the configured TRUSTED_PROXY_HOST may contribute X-Forwarded-Proto and
// X-Forwarded-Host to the reconstructed public origin. Any other peer, such as
// a direct caller on the published API port, has its forwarded headers ignored.
type proxyTrust struct {
	mu        sync.Mutex
	host      string
	addrs     map[string]bool
	refreshed time.Time
}

func newProxyTrust(host string) *proxyTrust {
	return &proxyTrust{host: host, addrs: map[string]bool{}}
}

func (p *proxyTrust) isTrusted(remote string) bool {
	if p.host == "" {
		return false
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if time.Since(p.refreshed) > 2*time.Second {
		ips, err := net.LookupHost(p.host)
		if err == nil {
			next := make(map[string]bool, len(ips))
			for _, ip := range ips {
				next[ip] = true
			}
			p.addrs = next
			p.refreshed = time.Now()
		}
	}
	return p.addrs[remote]
}

func remoteIP(r *http.Request) string {
	host, _, err := net.SplitHostPort(strings.TrimSpace(r.RemoteAddr))
	if err != nil {
		return strings.TrimSpace(r.RemoteAddr)
	}
	return host
}

var edgeTrust = newProxyTrust(os.Getenv("TRUSTED_PROXY_HOST"))

// originAllowed is the v3.4.0 origin guard with a trusted-proxy boundary.
func originAllowed(r *http.Request, publicOrigin string) bool {
	switch r.Method {
	case http.MethodGet, http.MethodHead, http.MethodOptions:
		return true
	}
	origin := r.Header.Get("Origin")
	scheme := "http"
	host := r.Host
	if edgeTrust.isTrusted(remoteIP(r)) {
		if v := r.Header.Get("X-Forwarded-Proto"); v != "" {
			scheme = v
		}
		if v := r.Header.Get("X-Forwarded-Host"); v != "" {
			host = v
		}
	}
	derived := scheme + "://" + host
	return origin != "" && origin == derived && derived == publicOrigin
}
