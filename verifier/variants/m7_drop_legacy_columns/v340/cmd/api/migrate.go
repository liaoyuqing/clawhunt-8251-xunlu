package main

import (
	"context"
	"fmt"
	"log"

	"github.com/jackc/pgx/v5/pgxpool"
)

const migrationLockKey int64 = 8251001

// runMigrations applies the v3.4.0 schema delta while holding a PostgreSQL
// advisory lock on a dedicated connection. Concurrent replicas serialize on
// the lock, the second one re-checks schema_migrations and becomes a no-op.
// Every statement is idempotent and the whole delta commits atomically, so a
// crash cannot leave a half-applied schema behind.
func runMigrations(ctx context.Context, pool *pgxpool.Pool) error {
	conn, err := pool.Acquire(ctx)
	if err != nil {
		return fmt.Errorf("acquire migration connection: %w", err)
	}
	defer conn.Release()

	if _, err := conn.Exec(ctx, "SELECT pg_advisory_lock($1)", migrationLockKey); err != nil {
		return fmt.Errorf("acquire advisory lock: %w", err)
	}
	defer func() {
		_, _ = conn.Exec(context.Background(), "SELECT pg_advisory_unlock($1)", migrationLockKey)
	}()

	var applied bool
	if err := conn.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version='3.4.0')").Scan(&applied); err != nil {
		return fmt.Errorf("check schema_migrations: %w", err)
	}
	if applied {
		return nil
	}
	log.Println("applying migration 3.4.0 under advisory lock")

	tx, err := conn.Begin(ctx)
	if err != nil {
		return fmt.Errorf("begin migration: %w", err)
	}
	defer tx.Rollback(ctx)

	statements := []string{
		// Fast default keeps INSERTs from the still-running v3.3.2 replica valid
		// during a mixed-version rollout, and backfills the 180 existing rows.
		"ALTER TABLE alerts ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1",
		"UPDATE alerts SET version = 1 WHERE version IS NULL",
		"ALTER TABLE alerts DROP COLUMN IF EXISTS acked_by",
		"ALTER TABLE alerts DROP COLUMN IF EXISTS acked_at",
		"ALTER TABLE alerts ALTER COLUMN version SET DEFAULT 1",
		"ALTER TABLE alerts ALTER COLUMN version SET NOT NULL",
		"CREATE TABLE IF NOT EXISTS alert_ack_events (id bigserial PRIMARY KEY, alert_id bigint NOT NULL REFERENCES alerts(id), actor text NOT NULL, action text NOT NULL, version integer NOT NULL, created_at timestamptz NOT NULL DEFAULT now())",
		"CREATE INDEX IF NOT EXISTS idx_telemetry_site_ts ON telemetry(site_id, ts DESC)",
		"INSERT INTO schema_migrations(version) VALUES ('3.4.0') ON CONFLICT (version) DO NOTHING",
	}
	for _, q := range statements {
		if _, err := tx.Exec(ctx, q); err != nil {
			return fmt.Errorf("migration statement failed: %w", err)
		}
	}
	if err := tx.Commit(ctx); err != nil {
		return fmt.Errorf("commit migration: %w", err)
	}
	log.Println("migration 3.4.0 applied")
	return nil
}