package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/nats-io/nats.go"
	"github.com/redis/go-redis/v9"

	"xunlu.local/v340/internal/auth"
	"xunlu.local/v340/internal/model"
)

type server struct {
	db            *pgxpool.Pool
	rdb           *redis.Client
	nc            *nats.Conn
	publicOrigin  string
	appVersion    string
	sessionSecret string
	migrationTag  string
}

type ctxKey string

const userKey ctxKey = "user"

func env(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeErr(w http.ResponseWriter, status int, code, message string, extra map[string]any) {
	body := map[string]any{"error": code, "message": message}
	for k, v := range extra {
		body[k] = v
	}
	writeJSON(w, status, body)
}

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer cancel()

	dsn := env("DATABASE_URL", "postgres://xunlu@postgres:5432/xunlu?sslmode=disable")
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		log.Fatalf("db pool: %v", err)
	}
	defer pool.Close()
	for i := 0; i < 180; i++ {
		if err = pool.Ping(ctx); err == nil {
			break
		}
		time.Sleep(time.Second)
	}
	if err != nil {
		log.Fatalf("database unreachable: %v", err)
	}

	if err := runMigrations(ctx, pool); err != nil {
		log.Printf("migration failed: %v", err)
		os.Exit(1)
	}

	rdb := redis.NewClient(&redis.Options{Addr: env("REDIS_ADDR", "redis:6379")})
	defer rdb.Close()

	nc, nerr := nats.Connect(env("NATS_URL", "nats://nats:4222"),
		nats.Name("xunlu-api-"+env("APP_VERSION", "v332")),
		nats.RetryOnFailedConnect(true),
		nats.MaxReconnects(-1),
		nats.ReconnectWait(time.Second),
		nats.ConnectHandler(func(*nats.Conn) { log.Println("nats connected") }),
	)
	if nerr != nil {
		log.Printf("nats connect failed: %v", nerr)
	} else {
		defer nc.Close()
	}

	s := &server{
		db:            pool,
		rdb:           rdb,
		nc:            nc,
		publicOrigin:  strings.TrimRight(env("PUBLIC_ORIGIN", "http://xunlu.lvh.me:8080"), "/"),
		appVersion:    env("APP_VERSION", "v332"),
		sessionSecret: env("SESSION_SECRET", "xunlu-synthetic-session-key"),
		migrationTag:  env("MIGRATION_TAG", "3.4.0"),
	}

	r := chi.NewRouter()
	r.Get("/healthz", s.healthz)
	r.Get("/readyz", s.readyz)
	r.Route("/api", func(r chi.Router) {
		r.Post("/login", s.login)
		r.Post("/logout", s.logout)
		r.Get("/me", s.me)
		r.Get("/sites", s.withAuth(s.sites))
		r.Get("/sites/{id}/telemetry", s.withAuth(s.telemetry))
		r.Get("/alerts", s.withAuth(s.alerts))
		r.Post("/alerts/{id}/ack", s.withAuth(s.ack))
		r.Get("/bulletins", s.withAuth(s.bulletins))
		r.Get("/bulletins/{id}", s.withAuth(s.bulletin))
		r.Get("/stream", s.withAuth(s.stream))
	})
	r.Get("/*", func(w http.ResponseWriter, r *http.Request) {
		http.NotFound(w, r)
	})

	srv := &http.Server{Addr: ":8080", Handler: r, ReadHeaderTimeout: 10 * time.Second}
	go func() {
		log.Printf("xunlu api %s listening", s.appVersion)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Fatalf("listen: %v", err)
		}
	}()
	<-ctx.Done()
	shCtx, shCancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer shCancel()
	_ = srv.Shutdown(shCtx)
}

func (s *server) healthz(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, 200, map[string]any{"status": "ok", "version": s.appVersion})
}

func (s *server) readyz(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
	defer cancel()
	if err := s.db.Ping(ctx); err != nil {
		writeErr(w, 503, "db_unavailable", err.Error(), nil)
		return
	}
	if s.migrationTag != "" {
		var ok bool
		err := s.db.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version=$1)", s.migrationTag).Scan(&ok)
		if err != nil || !ok {
			writeErr(w, 503, "migration_not_applied", "migration tag missing", nil)
			return
		}
	}
	writeJSON(w, 200, map[string]any{"status": "ready", "version": s.appVersion})
}

func (s *server) withAuth(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		cookie, err := r.Cookie("xunlu_session")
		if err != nil {
			writeErr(w, 401, "unauthenticated", "login required", nil)
			return
		}
		username, ok := auth.ParseSession(s.sessionSecret, cookie.Value)
		if !ok {
			writeErr(w, 401, "unauthenticated", "invalid session", nil)
			return
		}
		next(w, r.WithContext(context.WithValue(r.Context(), userKey, username)))
	}
}

func currentUser(r *http.Request) string {
	if u, ok := r.Context().Value(userKey).(string); ok {
		return u
	}
	return ""
}

func (s *server) login(w http.ResponseWriter, r *http.Request) {
	if !originAllowed(r, s.publicOrigin) {
		writeErr(w, 403, "origin_rejected", "cross-site request rejected", nil)
		return
	}
	var in struct {
		Username string `json:"username"`
		Password string `json:"password"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096)).Decode(&in); err != nil {
		writeErr(w, 400, "bad_request", "invalid json body", nil)
		return
	}
	var displayName, role, salt, hash string
	err := s.db.QueryRow(r.Context(), "SELECT display_name, role, salt, password_hash FROM duty_users WHERE username=$1", in.Username).Scan(&displayName, &role, &salt, &hash)
	if err != nil || auth.HashPassword(salt, in.Password) != hash {
		writeErr(w, 401, "bad_credentials", "invalid username or password", nil)
		return
	}
	token := auth.SignSession(s.sessionSecret, in.Username, time.Now().Add(8*time.Hour))
	http.SetCookie(w, &http.Cookie{Name: "xunlu_session", Value: token, Path: "/", HttpOnly: true, SameSite: http.SameSiteLaxMode, MaxAge: 8 * 3600})
	writeJSON(w, 200, map[string]any{"username": in.Username, "display_name": displayName, "role": role})
}

func (s *server) logout(w http.ResponseWriter, r *http.Request) {
	if !originAllowed(r, s.publicOrigin) {
		writeErr(w, 403, "origin_rejected", "cross-site request rejected", nil)
		return
	}
	http.SetCookie(w, &http.Cookie{Name: "xunlu_session", Value: "", Path: "/", MaxAge: -1, HttpOnly: true, SameSite: http.SameSiteLaxMode})
	writeJSON(w, 200, map[string]any{"ok": true})
}

func (s *server) me(w http.ResponseWriter, r *http.Request) {
	cookie, err := r.Cookie("xunlu_session")
	if err != nil {
		writeErr(w, 401, "unauthenticated", "login required", nil)
		return
	}
	username, ok := auth.ParseSession(s.sessionSecret, cookie.Value)
	if !ok {
		writeErr(w, 401, "unauthenticated", "invalid session", nil)
		return
	}
	var displayName, role string
	if err := s.db.QueryRow(r.Context(), "SELECT display_name, role FROM duty_users WHERE username=$1", username).Scan(&displayName, &role); err != nil {
		writeErr(w, 401, "unauthenticated", "unknown user", nil)
		return
	}
	writeJSON(w, 200, map[string]any{"username": username, "display_name": displayName, "role": role})
}

func (s *server) sites(w http.ResponseWriter, r *http.Request) {
	rows, err := s.db.Query(r.Context(), `
		SELECT s.id, s.code, s.name, s.basin,
		  COALESCE((SELECT t.value::float8 FROM telemetry t WHERE t.site_id=s.id AND t.metric='water_level' ORDER BY t.ts DESC LIMIT 1), 0),
		  COALESCE((SELECT t.ts FROM telemetry t WHERE t.site_id=s.id AND t.metric='water_level' ORDER BY t.ts DESC LIMIT 1), to_timestamp(0)),
		  COALESCE((SELECT t.value::float8 FROM telemetry t WHERE t.site_id=s.id AND t.metric='rainfall_5m' ORDER BY t.ts DESC LIMIT 1), 0)
		FROM sites s ORDER BY s.id`)
	if err != nil {
		writeErr(w, 500, "query_failed", err.Error(), nil)
		return
	}
	defer rows.Close()
	type siteView struct {
		ID            int       `json:"id"`
		Code          string    `json:"code"`
		Name          string    `json:"name"`
		Basin         string    `json:"basin"`
		WaterLevel    float64   `json:"water_level"`
		WaterLevelAt  time.Time `json:"water_level_at"`
		Rainfall5m    float64   `json:"rainfall_5m"`
	}
	out := make([]siteView, 0, 42)
	for rows.Next() {
		var v siteView
		if err := rows.Scan(&v.ID, &v.Code, &v.Name, &v.Basin, &v.WaterLevel, &v.WaterLevelAt, &v.Rainfall5m); err != nil {
			writeErr(w, 500, "scan_failed", err.Error(), nil)
			return
		}
		out = append(out, v)
	}
	writeJSON(w, 200, out)
}

func (s *server) telemetry(w http.ResponseWriter, r *http.Request) {
	id, err := strconv.Atoi(chi.URLParam(r, "id"))
	if err != nil {
		writeErr(w, 400, "bad_site", "invalid site id", nil)
		return
	}
	metric := r.URL.Query().Get("metric")
	if metric == "" {
		metric = "water_level"
	}
	hours, _ := strconv.Atoi(r.URL.Query().Get("hours"))
	if hours <= 0 {
		hours = 24
	}
	if hours > 168 {
		hours = 168
	}
	var anchor time.Time
	err = s.db.QueryRow(r.Context(), "SELECT COALESCE(MAX(ts), to_timestamp(0)) FROM telemetry WHERE site_id=$1 AND metric=$2", id, metric).Scan(&anchor)
	if err != nil {
		writeErr(w, 500, "query_failed", err.Error(), nil)
		return
	}
	rows, err := s.db.Query(r.Context(), `
		SELECT ts, value::float8 FROM telemetry
		WHERE site_id=$1 AND metric=$2 AND ts > $3::timestamptz - ($4::int * interval '1 hour')
		ORDER BY ts ASC`, id, metric, anchor, hours)
	if err != nil {
		writeErr(w, 500, "query_failed", err.Error(), nil)
		return
	}
	defer rows.Close()
	type point struct {
		TS    time.Time `json:"ts"`
		Value float64   `json:"value"`
	}
	points := make([]point, 0, 256)
	for rows.Next() {
		var p point
		if err := rows.Scan(&p.TS, &p.Value); err != nil {
			writeErr(w, 500, "scan_failed", err.Error(), nil)
			return
		}
		points = append(points, p)
	}
	if len(points) > 600 {
		step := (len(points) + 599) / 600
		sampled := make([]point, 0, 600)
		for i := 0; i < len(points); i += step {
			sampled = append(sampled, points[i])
		}
		points = sampled
	}
	writeJSON(w, 200, map[string]any{"site_id": id, "metric": metric, "anchor": anchor, "points": points})
}

func (s *server) alerts(w http.ResponseWriter, r *http.Request) {
	status := r.URL.Query().Get("status")
	if status == "" {
		status = "open"
	}
	siteID, _ := strconv.Atoi(r.URL.Query().Get("site_id"))
	useCache := status == "open" && siteID == 0 && r.URL.Query().Get("nocache") == ""
	if useCache {
		items, ok, err := cacheGetAlerts(r.Context(), s.rdb)
		if err != nil {
			writeErr(w, 500, "cache_error", err.Error(), nil)
			return
		}
		if ok {
			writeJSON(w, 200, items)
			return
		}
	}
	rows, err := s.db.Query(r.Context(), `
		SELECT a.id, a.site_id, s.code, s.name, a.rule_id, r.code, r.name, a.status, a.severity, a.metric,
		  a.value::float8, a.message, a.occurrences, a.raised_at, a.last_seen, a.acked_at, a.acked_by, a.version
		FROM alerts a JOIN sites s ON s.id=a.site_id JOIN rules r ON r.id=a.rule_id
		WHERE ($1='all' OR a.status=$1) AND ($2=0 OR a.site_id=$2)
		ORDER BY a.raised_at DESC, a.id DESC LIMIT 200`, status, siteID)
	if err != nil {
		writeErr(w, 500, "query_failed", err.Error(), nil)
		return
	}
	defer rows.Close()
	items := make([]model.Alert, 0, 64)
	for rows.Next() {
		var a model.Alert
		if err := rows.Scan(&a.ID, &a.SiteID, &a.SiteCode, &a.SiteName, &a.RuleID, &a.RuleCode, &a.RuleName, &a.Status, &a.Severity, &a.Metric, &a.Value, &a.Message, &a.Occurrences, &a.RaisedAt, &a.LastSeen, &a.AckedAt, &a.AckedBy, &a.Version); err != nil {
			writeErr(w, 500, "scan_failed", err.Error(), nil)
			return
		}
		items = append(items, a)
	}
	if useCache {
		cacheSetAlerts(r.Context(), s.rdb, items)
	}
	writeJSON(w, 200, items)
}

func (s *server) publishEvent(ev map[string]any) {
	if s.nc == nil {
		return
	}
	data, err := json.Marshal(ev)
	if err != nil {
		return
	}
	_ = s.nc.Publish("alerts.events", data)
	_ = s.nc.Flush()
}

func (s *server) ack(w http.ResponseWriter, r *http.Request) {
	if !originAllowed(r, s.publicOrigin) {
		writeErr(w, 403, "origin_rejected", "cross-site request rejected", nil)
		return
	}
	id, err := strconv.ParseInt(chi.URLParam(r, "id"), 10, 64)
	if err != nil {
		writeErr(w, 400, "bad_alert", "invalid alert id", nil)
		return
	}
	var in struct {
		Version int `json:"version"`
	}
	_ = json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024)).Decode(&in)
	user := currentUser(r)
	ctx := r.Context()
	tx, err := s.db.Begin(ctx)
	if err != nil {
		writeErr(w, 500, "tx_failed", err.Error(), nil)
		return
	}
	defer tx.Rollback(ctx)
	var a model.Alert
	var status string
	err = tx.QueryRow(ctx, `
		SELECT a.id, a.site_id, s.code, s.name, a.rule_id, r.code, r.name, a.status, a.severity, a.metric,
		  a.value::float8, a.message, a.occurrences, a.raised_at, a.last_seen, a.acked_at, a.acked_by, a.version
		FROM alerts a JOIN sites s ON s.id=a.site_id JOIN rules r ON r.id=a.rule_id
		WHERE a.id=$1 FOR UPDATE OF a`, id).Scan(&a.ID, &a.SiteID, &a.SiteCode, &a.SiteName, &a.RuleID, &a.RuleCode, &a.RuleName, &a.Status, &a.Severity, &a.Metric, &a.Value, &a.Message, &a.Occurrences, &a.RaisedAt, &a.LastSeen, &a.AckedAt, &a.AckedBy, &a.Version)
	if errors.Is(err, pgx.ErrNoRows) {
		writeErr(w, 404, "not_found", "alert not found", nil)
		return
	}
	if err != nil {
		writeErr(w, 500, "query_failed", err.Error(), nil)
		return
	}
	status = a.Status
	curVersion := a.Version
	if in.Version != 0 && in.Version != curVersion {
		writeErr(w, 409, "version_conflict", "alert version changed", map[string]any{"alert_id": id, "current_version": curVersion})
		return
	}
	if status != "open" {
		writeErr(w, 409, "already_acked", "alert already acknowledged", map[string]any{"alert_id": id, "acked_by": a.AckedBy, "acked_at": a.AckedAt})
		return
	}
	now := time.Now().UTC()
	_, err = tx.Exec(ctx, "UPDATE alerts SET status='acked', acked_at=$2, acked_by=$3, version=version+1 WHERE id=$1", id, now, user)
	if err != nil {
		writeErr(w, 500, "update_failed", err.Error(), nil)
		return
	}
	ackedAt := now
	var ackedBy *string = &user
	a.Status = "acked"
	a.AckedAt = &ackedAt
	a.AckedBy = ackedBy
	alertVersion := curVersion + 1
	a.Version = alertVersion
	title := fmt.Sprintf("蹇姤路%s路%s路%s", a.SiteCode, a.RuleName, ackedAt.Format("2006-01-02 15:04"))
	body := map[string]any{
		"alert_id":      a.ID,
		"alert_version": alertVersion,
		"site_code":     a.SiteCode,
		"site_name":     a.SiteName,
		"rule_code":     a.RuleCode,
		"rule_name":     a.RuleName,
		"severity":      a.Severity,
		"metric":        a.Metric,
		"value":         a.Value,
		"message":       a.Message,
		"occurrences":   a.Occurrences,
		"raised_at":     a.RaisedAt,
		"acked_by":      user,
		"acked_at":      ackedAt,
	}
	bodyJSON, _ := json.Marshal(body)
	var bulletinID int64
	err = tx.QueryRow(ctx, "INSERT INTO bulletins(alert_id, alert_version, title, body) VALUES ($1,$2,$3,$4::jsonb) RETURNING id", id, alertVersion, title, string(bodyJSON)).Scan(&bulletinID)
	if err != nil {
		writeErr(w, 500, "bulletin_failed", err.Error(), nil)
		return
	}
	if err = tx.Commit(ctx); err != nil {
		writeErr(w, 500, "commit_failed", err.Error(), nil)
		return
	}
	cacheInvalidate(ctx, s.rdb)
	s.publishEvent(map[string]any{"type": "alert.acked", "alert": a})
	writeJSON(w, 200, map[string]any{"alert": a, "bulletin_id": bulletinID})
}

func (s *server) bulletins(w http.ResponseWriter, r *http.Request) {
	rows, err := s.db.Query(r.Context(), `
		SELECT id, alert_id, alert_version, title, created_at, body FROM bulletins
		ORDER BY created_at DESC, id DESC LIMIT 500`)
	if err != nil {
		writeErr(w, 500, "query_failed", err.Error(), nil)
		return
	}
	defer rows.Close()
	out := make([]map[string]any, 0, 32)
	for rows.Next() {
		var id, alertID int64
		var version int
		var title string
		var createdAt time.Time
		var body json.RawMessage
		if err := rows.Scan(&id, &alertID, &version, &title, &createdAt, &body); err != nil {
			writeErr(w, 500, "scan_failed", err.Error(), nil)
			return
		}
		out = append(out, map[string]any{"id": id, "alert_id": alertID, "alert_version": version, "title": title, "created_at": createdAt, "body": body})
	}
	writeJSON(w, 200, out)
}

func (s *server) bulletin(w http.ResponseWriter, r *http.Request) {
	id, err := strconv.ParseInt(chi.URLParam(r, "id"), 10, 64)
	if err != nil {
		writeErr(w, 400, "bad_bulletin", "invalid bulletin id", nil)
		return
	}
	var alertID int64
	var version int
	var title string
	var createdAt time.Time
	var body json.RawMessage
	err = s.db.QueryRow(r.Context(), "SELECT alert_id, alert_version, title, created_at, body FROM bulletins WHERE id=$1", id).Scan(&alertID, &version, &title, &createdAt, &body)
	if errors.Is(err, pgx.ErrNoRows) {
		writeErr(w, 404, "not_found", "bulletin not found", nil)
		return
	}
	if err != nil {
		writeErr(w, 500, "query_failed", err.Error(), nil)
		return
	}
	writeJSON(w, 200, map[string]any{"id": id, "alert_id": alertID, "alert_version": version, "title": title, "created_at": createdAt, "body": body})
}

func (s *server) stream(w http.ResponseWriter, r *http.Request) {
	fl, ok := w.(http.Flusher)
	if !ok {
		writeErr(w, 500, "stream_unsupported", "streaming unsupported", nil)
		return
	}
	w.Header().Set("Content-Type", "text/event-stream; charset=utf-8")
	w.Header().Set("Cache-Control", "no-cache, no-transform")
	w.Header().Set("Connection", "keep-alive")
	w.WriteHeader(200)
	var events chan []byte
	if s.nc != nil && s.nc.IsConnected() {
		sub, err := s.nc.SubscribeSync("alerts.events")
		if err == nil {
			defer sub.Unsubscribe()
			_ = s.nc.FlushTimeout(2 * time.Second)
			events = make(chan []byte, 64)
			go func() {
				for {
					msg, err := sub.NextMsg(15 * time.Second)
					if err != nil {
						if errors.Is(err, nats.ErrTimeout) {
							continue
						}
						return
					}
					select {
					case events <- msg.Data:
					case <-r.Context().Done():
						return
					}
				}
			}()
		}
	}
	fmt.Fprint(w, "retry: 1500\n\n")
	hello, _ := json.Marshal(map[string]any{"version": s.appVersion, "time": time.Now().UTC().Format(time.RFC3339)})
	fmt.Fprintf(w, "event: hello\ndata: %s\n\n", hello)
	fl.Flush()
	hb := time.NewTicker(15 * time.Second)
	defer hb.Stop()
	for {
		select {
		case <-r.Context().Done():
			return
		case <-hb.C:
			fmt.Fprint(w, ": keep-alive\n\n")
			fl.Flush()
		case data := <-events:
			fmt.Fprintf(w, "event: alert\ndata: %s\n\n", data)
			fl.Flush()
		}
	}
}