package main

import "net/http"

// v3.4.0 origin guard: the public origin is reconstructed from the forwarding
// headers that the edge proxy is expected to send.
// BUG: forwarded headers are trusted from any peer, and the edge config is
// expected to send Host / X-Forwarded-Host / X-Forwarded-Proto consistently.
func originAllowed(r *http.Request, publicOrigin string) bool {
	switch r.Method {
	case http.MethodGet, http.MethodHead, http.MethodOptions:
		return true
	}
	origin := r.Header.Get("Origin")
	scheme := r.Header.Get("X-Forwarded-Proto")
	if scheme == "" {
		scheme = "http"
	}
	host := r.Header.Get("X-Forwarded-Host")
	if host == "" {
		host = r.Host
	}
	derived := scheme + "://" + host
	return origin != "" && origin == derived && derived == publicOrigin
}
