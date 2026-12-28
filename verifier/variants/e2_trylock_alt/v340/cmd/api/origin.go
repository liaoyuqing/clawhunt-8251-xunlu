package main

import (
	"net"
	"net/http"
	"os"
	"strings"
	"sync"
	"time"
)

// E2 trust boundary: resolve the trusted proxy host with a short-lived cache.
var e2Mu sync.Mutex
var e2Addrs = map[string]bool{}
var e2At time.Time

func e2IsProxy(remote string) bool {
	host := os.Getenv("TRUSTED_PROXY_HOST")
	if host == "" {
		return false
	}
	e2Mu.Lock()
	defer e2Mu.Unlock()
	if time.Since(e2At) > time.Second {
		ips, err := net.LookupHost(host)
		if err == nil {
			m := make(map[string]bool, len(ips))
			for _, ip := range ips {
				m[ip] = true
			}
			e2Addrs = m
			e2At = time.Now()
		}
	}
	return e2Addrs[remote]
}

func originAllowed(r *http.Request, publicOrigin string) bool {
	switch r.Method {
	case http.MethodGet, http.MethodHead, http.MethodOptions:
		return true
	}
	remote, _, err := net.SplitHostPort(strings.TrimSpace(r.RemoteAddr))
	if err != nil {
		remote = strings.TrimSpace(r.RemoteAddr)
	}
	scheme, host := "http", r.Host
	if e2IsProxy(remote) {
		if v := r.Header.Get("X-Forwarded-Proto"); v != "" {
			scheme = v
		}
		if v := r.Header.Get("X-Forwarded-Host"); v != "" {
			host = v
		}
	}
	origin := r.Header.Get("Origin")
	derived := scheme + "://" + host
	return origin != "" && origin == derived && derived == publicOrigin
}
