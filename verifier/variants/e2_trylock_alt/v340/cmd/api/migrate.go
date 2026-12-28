package main

import (
	"context"
	"fmt"
	"log"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

const lockKeyE2 int64 = 8251002

// E2: non-blocking pg_try_advisory_lock with retry loop and fully idempotent
// transactional DDL. Any transient failure rolls back and retries the whole
// migration; a concurrent replica simply loses the try and retries later.
func runMigrations(ctx context.Context, pool *pgxpool.Pool) error {
	for attempt := 0; attempt < 240; attempt++ {
		conn, err := pool.Acquire(ctx)
		if err != nil {
			return fmt.Errorf("acquire: %w", err)
		}
		var got bool
		if err := conn.QueryRow(ctx, "SELECT pg_try_advisory_lock($1)", lockKeyE2).Scan(&got); err != nil || !got {
			conn.Release()
			time.Sleep(250 * time.Millisecond)
			continue
		}
		err = applyE2(ctx, conn)
		_, _ = conn.Exec(ctx, "SELECT pg_advisory_unlock($1)", lockKeyE2)
		conn.Release()
		if err == nil {
			return nil
		}
		log.Printf("migration attempt %d failed, retrying: %v", attempt+1, err)
		time.Sleep(300 * time.Millisecond)
	}
	return fmt.Errorf("migration: could not complete")
}

func applyE2(ctx context.Context, conn *pgxpool.Conn) error {
	var applied bool
	if err := conn.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version='3.4.0')").Scan(&applied); err != nil {
		return err
	}
	if applied {
		return nil
	}
	log.Println("applying migration 3.4.0 (try-lock)")
	tx, err := conn.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	stmts := []string{
		"ALTER TABLE alerts ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1",
		"UPDATE alerts SET version = 1 WHERE version IS NULL",
		"ALTER TABLE alerts ALTER COLUMN version SET DEFAULT 1",
		"CREATE TABLE IF NOT EXISTS alert_ack_events (id bigserial PRIMARY KEY, alert_id bigint NOT NULL REFERENCES alerts(id), actor text NOT NULL, action text NOT NULL, version integer NOT NULL, created_at timestamptz NOT NULL DEFAULT now())",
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
	log.Println("migration 3.4.0 applied (try-lock)")
	return nil
}
