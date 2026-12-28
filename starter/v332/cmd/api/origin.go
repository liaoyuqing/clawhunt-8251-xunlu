package main

import "net/http"

// originAllowed is the v3.3.2 CSRF/origin guard: state-changing requests must
// carry an Origin header that matches the public origin of the deployment.
func originAllowed(r *http.Request, publicOrigin string) bool {
	switch r.Method {
	case http.MethodGet, http.MethodHead, http.MethodOptions:
		return true
	}
	origin := r.Header.Get("Origin")
	return origin != "" && origin == publicOrigin
}
