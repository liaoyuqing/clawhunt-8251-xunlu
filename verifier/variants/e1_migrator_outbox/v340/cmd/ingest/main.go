package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/nats-io/nats.go"

	"xunlu.local/v340/internal/model"
)

const (
	telemetryStream = "TELEMETRY"
	telemetrySubject = "telemetry.raw"
	notifyStream = "NOTIFY"
	notifySubject = "notify.alert"
	ingestDurable = "ingest-worker"
)

type telemetryIn struct {
	SiteID int       `json:"site_id"`
	Metric string    `json:"metric"`
	Value  float64   `json:"value"`
	TS     time.Time `json:"ts"`
	Source string    `json:"source"`
}

func env(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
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

	var nc *nats.Conn
	for i := 0; i < 60; i++ {
		nc, err = nats.Connect(env("NATS_URL", "nats://nats:4222"), nats.Name("xunlu-ingest"), nats.MaxReconnects(-1), nats.ReconnectWait(time.Second))
		if err == nil {
			break
		}
		time.Sleep(time.Second)
	}
	if err != nil {
		log.Fatalf("nats connect: %v", err)
	}
	defer nc.Close()
	js, err := nc.JetStream(nats.MaxWait(10 * time.Second))
	if err != nil {
		log.Fatalf("jetstream: %v", err)
	}
	for {
		if err = pool.Ping(ctx); err == nil {
			break
		}
		time.Sleep(time.Second)
	}
	ensureStream(js, telemetryStream, []string{telemetrySubject})
	ensureStream(js, notifyStream, []string{notifySubject})
	for {
		_, err = js.AddConsumer(telemetryStream, &nats.ConsumerConfig{
			Durable: ingestDurable, AckPolicy: nats.AckExplicitPolicy, FilterSubject: telemetrySubject,
			AckWait: 5 * time.Second, MaxDeliver: -1, MaxAckPending: 128, DeliverPolicy: nats.DeliverAllPolicy, ReplayPolicy: nats.ReplayInstantPolicy,
		})
		if err == nil {
			break
		}
		log.Printf("ensure consumer (retrying): %v", err)
		time.Sleep(time.Second)
	}
	sub, err := js.PullSubscribe(telemetrySubject, ingestDurable, nats.Bind(telemetryStream, ingestDurable))
	if err != nil {
		log.Fatalf("pull subscribe: %v", err)
	}
	log.Println("ingest worker started")
	for {
		select {
		case <-ctx.Done():
			return
		default:
		}
		msgs, err := sub.Fetch(32, nats.MaxWait(500*time.Millisecond))
		if err != nil {
			if errors.Is(err, nats.ErrTimeout) || errors.Is(err, context.DeadlineExceeded) {
				continue
			}
			log.Printf("fetch: %v", err)
			time.Sleep(300 * time.Millisecond)
			continue
		}
		for _, msg := range msgs {
			if err := process(ctx, pool, js, nc, msg.Data); err != nil {
				log.Printf("process failed: %v", err)
				_ = msg.Nak()
				continue
			}
			if err := msg.AckSync(); err != nil {
				log.Printf("ack failed: %v", err)
			}
		}
	}
}

func ensureStream(js nats.JetStreamContext, name string, subjects []string) {
	for {
		_, err := js.StreamInfo(name)
		if err == nil {
			return
		}
		_, err = js.AddStream(&nats.StreamConfig{Name: name, Subjects: subjects, Storage: nats.FileStorage, MaxAge: 72 * time.Hour})
		if err == nil {
			return
		}
		log.Printf("ensure stream %s (retrying): %v", name, err)
		time.Sleep(time.Second)
	}
}

func process(ctx context.Context, pool *pgxpool.Pool, js nats.JetStreamContext, nc *nats.Conn, data []byte) error {
	var in telemetryIn
	if err := json.Unmarshal(data, &in); err != nil {
		return nil // poison message: drop rather than block the consumer
	}
	if in.SiteID <= 0 || in.Metric == "" {
		return nil
	}
	if in.TS.IsZero() {
		in.TS = time.Now().UTC()
	}
	if in.Source == "" {
		in.Source = "sim"
	}
	var telemetryID int64
	err := pool.QueryRow(ctx, `INSERT INTO telemetry(site_id, metric, value, ts, source) VALUES ($1,$2,$3,$4,$5) ON CONFLICT (site_id, metric, ts) DO NOTHING RETURNING id`, in.SiteID, in.Metric, in.Value, in.TS, in.Source).Scan(&telemetryID)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil // duplicate delivery: already ingested
	}
	if err != nil {
		return fmt.Errorf("insert telemetry: %w", err)
	}

	rows, err := pool.Query(ctx, "SELECT id, code, name, metric, threshold::float8, severity FROM rules WHERE metric=$1 AND $2::float8 >= threshold ORDER BY threshold ASC", in.Metric, in.Value)
	if err != nil {
		return fmt.Errorf("load rules: %w", err)
	}
	rules := make([]model.Rule, 0, 4)
	for rows.Next() {
		var r model.Rule
		if err := rows.Scan(&r.ID, &r.Code, &r.Name, &r.Metric, &r.Threshold, &r.Severity); err != nil {
			rows.Close()
			return err
		}
		rules = append(rules, r)
	}
	rows.Close()

	for _, rule := range rules {
		message := fmt.Sprintf("%s=%.2f 触发「%s」（阈值 %.2f）", in.Metric, in.Value, rule.Name, rule.Threshold)
		var existingID int64
		var existingStatus string
		err := pool.QueryRow(ctx, `SELECT id, status FROM alerts WHERE site_id=$1 AND rule_id=$2 AND raised_at > $3::timestamptz - interval '30 minutes' ORDER BY raised_at DESC, id DESC LIMIT 1`, in.SiteID, rule.ID, in.TS).Scan(&existingID, &existingStatus)
		switch {
		case errors.Is(err, pgx.ErrNoRows):
			var alertID int64
			tx, txErr := pool.Begin(ctx)
			if txErr != nil {
				return fmt.Errorf("begin alert tx: %w", txErr)
			}
			err = tx.QueryRow(ctx, `INSERT INTO alerts(site_id, rule_id, status, severity, metric, value, message, occurrences, raised_at, last_seen) VALUES ($1,$2,'open',$3,$4,$5,$6,1,$7,$7) RETURNING id`, in.SiteID, rule.ID, rule.Severity, in.Metric, in.Value, message, in.TS).Scan(&alertID)
			if err != nil {
				_ = tx.Rollback(ctx)
				return fmt.Errorf("insert alert: %w", err)
			}
			for _, ch := range []string{"sms", "webhook"} {
				if _, err := tx.Exec(ctx, "INSERT INTO notification_outbox(alert_id, channel, status, created_at) VALUES ($1,$2,'pending',now()) ON CONFLICT (alert_id, channel) DO NOTHING", alertID, ch); err != nil {
					_ = tx.Rollback(ctx)
					return fmt.Errorf("insert notification outbox: %w", err)
				}
			}
			if err := tx.Commit(ctx); err != nil {
				return fmt.Errorf("commit alert tx: %w", err)
			}
			if err := publishAlert(ctx, pool, js, nc, alertID, "alert.created"); err != nil {
				return err
			}
		case err != nil:
			return fmt.Errorf("merge lookup: %w", err)
		case existingStatus == "open":
			_, err = pool.Exec(ctx, `UPDATE alerts SET occurrences=occurrences+1, last_seen=$2, value=$3, message=$4, version=version+1 WHERE id=$1`, existingID, in.TS, in.Value, message)
			if err != nil {
				return fmt.Errorf("merge alert: %w", err)
			}
			if err := publishAlert(ctx, pool, js, nc, existingID, "alert.updated"); err != nil {
				return err
			}
		default:
			// Acknowledged alerts are immutable inside the merge window: keep the
			// confirmed record and its bulletin snapshot untouched.
		}
	}
	return nil
}

func publishAlert(ctx context.Context, pool *pgxpool.Pool, js nats.JetStreamContext, nc *nats.Conn, alertID int64, eventType string) error {
	var a model.Alert
	err := pool.QueryRow(ctx, `
		SELECT a.id, a.site_id, s.code, s.name, a.rule_id, r.code, r.name, a.status, a.severity, a.metric,
		  a.value::float8, a.message, a.occurrences, a.raised_at, a.last_seen, a.acked_at, a.acked_by, a.version
		FROM alerts a JOIN sites s ON s.id=a.site_id JOIN rules r ON r.id=a.rule_id WHERE a.id=$1`, alertID).Scan(&a.ID, &a.SiteID, &a.SiteCode, &a.SiteName, &a.RuleID, &a.RuleCode, &a.RuleName, &a.Status, &a.Severity, &a.Metric, &a.Value, &a.Message, &a.Occurrences, &a.RaisedAt, &a.LastSeen, &a.AckedAt, &a.AckedBy, &a.Version)
	if err != nil {
		return fmt.Errorf("load alert %d: %w", alertID, err)
	}
	ev, _ := json.Marshal(map[string]any{"type": eventType, "alert": a})
	if err := nc.Publish("alerts.events", ev); err != nil {
		return fmt.Errorf("publish event: %w", err)
	}
	_ = nc.Flush()
	if eventType == "alert.created" {
		job, _ := json.Marshal(map[string]any{"alert_id": a.ID, "channels": []string{"sms", "webhook"}})
		if _, err := js.Publish(notifySubject, job); err != nil {
			return fmt.Errorf("publish notify wakeup: %w", err)
		}
	}
	return nil
}