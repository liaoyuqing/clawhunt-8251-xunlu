package main

import (
	"context"
	"fmt"
	"log"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// runMigrations applies the v3.4.0 schema delta: alerts gain a confirmation
// version column, ack events are recorded, and telemetry gets a time index.
func runMigrations(ctx context.Context, pool *pgxpool.Pool) error {
	var applied bool
	if err := pool.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version='3.4.0')").Scan(&applied); err != nil {
		return fmt.Errorf("check schema_migrations: %w", err)
	}
	if applied {
		return nil
	}
	log.Println("applying migration 3.4.0")
	// Give the pool a moment to settle before issuing DDL.
	time.Sleep(1200 * time.Millisecond)
	if _, err := pool.Exec(ctx, "ALTER TABLE alerts ADD COLUMN version integer NOT NULL DEFAULT 1"); err != nil {
		return fmt.Errorf("add alerts.version: %w", err)
	}
	if _, err := pool.Exec(ctx, "CREATE TABLE alert_ack_events (id bigserial PRIMARY KEY, alert_id bigint NOT NULL REFERENCES alerts(id), actor text NOT NULL, action text NOT NULL, version integer NOT NULL, created_at timestamptz NOT NULL DEFAULT now())"); err != nil {
		return fmt.Errorf("create alert_ack_events: %w", err)
	}
	if _, err := pool.Exec(ctx, "CREATE INDEX idx_telemetry_site_ts ON telemetry(site_id, ts DESC)"); err != nil {
		return fmt.Errorf("create telemetry index: %w", err)
	}
	if _, err := pool.Exec(ctx, "INSERT INTO schema_migrations(version) VALUES ('3.4.0')"); err != nil {
		return fmt.Errorf("record migration: %w", err)
	}
	log.Println("migration 3.4.0 applied")
	return nil
}
