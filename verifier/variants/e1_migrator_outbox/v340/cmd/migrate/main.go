// Independent one-shot migrator: runs before the API process (see Dockerfile entrypoint).
package main

import (
	"context"
	"fmt"
	"log"
	"os"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

const lockKey int64 = 8251001

func main() {
	ctx := context.Background()
	dsn := os.Getenv("DATABASE_URL")
	if dsn == "" {
		dsn = "postgres://xunlu@postgres:5432/xunlu?sslmode=disable"
	}
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		log.Fatalf("migrate pool: %v", err)
	}
	defer pool.Close()
	for i := 0; i < 180; i++ {
		if err = pool.Ping(ctx); err == nil {
			break
		}
		time.Sleep(time.Second)
	}
	if err != nil {
		log.Fatalf("migrate database unreachable: %v", err)
	}
	for attempt := 0; attempt < 120; attempt++ {
		conn, err := pool.Acquire(ctx)
		if err != nil {
			log.Fatalf("acquire: %v", err)
		}
		var got bool
		if err := conn.QueryRow(ctx, "SELECT pg_try_advisory_lock($1)", lockKey).Scan(&got); err != nil || !got {
			conn.Release()
			time.Sleep(250 * time.Millisecond)
			continue
		}
		err = apply(ctx, conn.Conn())
		_, _ = conn.Exec(ctx, "SELECT pg_advisory_unlock($1)", lockKey)
		conn.Release()
		if err == nil {
			return
		}
		log.Printf("migrate attempt failed (will retry): %v", err)
		time.Sleep(250 * time.Millisecond)
	}
	log.Fatalf("migrate: lock not acquired in time")
}

func apply(ctx context.Context, conn *pgx.Conn) error {
	var applied bool
	if err := conn.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version='3.4.0')").Scan(&applied); err != nil {
		return fmt.Errorf("check schema_migrations: %w", err)
	}
	if applied {
		return nil
	}
	log.Println("migrator: applying 3.4.0 (try-lock)")
	tx, err := conn.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	stmts := []string{
		"ALTER TABLE alerts ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1",
		"UPDATE alerts SET version = 1 WHERE version IS NULL",
		"CREATE TABLE IF NOT EXISTS alert_ack_events (id bigserial PRIMARY KEY, alert_id bigint NOT NULL REFERENCES alerts(id), actor text NOT NULL, action text NOT NULL, version integer NOT NULL, created_at timestamptz NOT NULL DEFAULT now())",
		"CREATE TABLE IF NOT EXISTS notification_outbox (alert_id bigint NOT NULL, channel text NOT NULL, status text NOT NULL DEFAULT 'pending', created_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz, PRIMARY KEY (alert_id, channel))",
		"CREATE INDEX IF NOT EXISTS idx_telemetry_site_ts ON telemetry(site_id, ts DESC)",
		"INSERT INTO schema_migrations(version) VALUES ('3.4.0') ON CONFLICT (version) DO NOTHING",
	}
	for _, q := range stmts {
		if _, err := tx.Exec(ctx, q); err != nil {
			return fmt.Errorf("statement failed: %w", err)
		}
	}
	if err := tx.Commit(ctx); err != nil {
		return err
	}
	log.Println("migrator: 3.4.0 applied")
	return nil
}
