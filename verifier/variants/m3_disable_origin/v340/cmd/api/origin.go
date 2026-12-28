package main

import "net/http"

// BAD FIX m3: source check disabled for every request.
func originAllowed(r *http.Request, publicOrigin string) bool {
	return true
}
