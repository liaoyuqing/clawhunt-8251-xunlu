// E1 notify: transactional outbox dispatcher. Notification intent rows are
// committed by ingest in the same transaction as the alert; this worker
// delivers pending outbox rows (on wake-up messages and by periodic sweep),
// writing notifications + outbox state in one transaction before acking.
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

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/nats-io/nats.go"
)

const (
	notifyStream  = "NOTIFY"
	notifySubject = "notify.alert"
	notifyDurable = "notify-worker"
)

type notifyJob struct {
	AlertID  int64    `json:"alert_id"`
	Channels []string `json:"channels"`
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
	pool, err := pgxpool.New(ctx, env("DATABASE_URL", "postgres://xunlu@postgres:5432/xunlu?sslmode=disable"))
	if err != nil {
		log.Fatalf("db pool: %v", err)
	}
	defer pool.Close()
	var nc *nats.Conn
	for i := 0; i < 60; i++ {
		nc, err = nats.Connect(env("NATS_URL", "nats://nats:4222"), nats.Name("xunlu-notify-outbox"), nats.MaxReconnects(-1), nats.ReconnectWait(time.Second))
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
	ensureStream(js)
	for {
		_, err = js.AddConsumer(notifyStream, &nats.ConsumerConfig{
			Durable: notifyDurable, AckPolicy: nats.AckExplicitPolicy, FilterSubject: notifySubject,
			AckWait: 3 * time.Second, MaxDeliver: -1, MaxAckPending: 64, DeliverPolicy: nats.DeliverAllPolicy, ReplayPolicy: nats.ReplayInstantPolicy,
		})
		if err == nil {
			break
		}
		log.Printf("ensure consumer (retrying): %v", err)
		time.Sleep(time.Second)
	}
	sub, err := js.PullSubscribe(notifySubject, notifyDurable, nats.Bind(notifyStream, notifyDurable))
	if err != nil {
		log.Fatalf("pull subscribe: %v", err)
	}
	log.Println("notify outbox dispatcher started")
	lastSweep := time.Time{}
	for {
		select {
		case <-ctx.Done():
			return
		default:
		}
		if time.Since(lastSweep) > 800*time.Millisecond {
			lastSweep = time.Now()
			sweep(ctx, pool)
		}
		msgs, err := sub.Fetch(16, nats.MaxWait(300*time.Millisecond))
		if err != nil {
			if errors.Is(err, nats.ErrTimeout) || errors.Is(err, context.DeadlineExceeded) {
				continue
			}
			log.Printf("fetch: %v", err)
			time.Sleep(300 * time.Millisecond)
			continue
		}
		for _, msg := range msgs {
			var job notifyJob
			if json.Unmarshal(msg.Data, &job) != nil || job.AlertID <= 0 {
				_ = msg.AckSync()
				continue
			}
			if err := processAlert(ctx, pool, job.AlertID); err != nil {
				log.Printf("deliver alert %d failed: %v", job.AlertID, err)
				_ = msg.Nak()
				continue
			}
			if err := msg.AckSync(); err != nil {
				log.Printf("ack failed: %v", err)
			}
		}
	}
}

func ensureStream(js nats.JetStreamContext) {
	for {
		_, err := js.StreamInfo(notifyStream)
		if err == nil {
			return
		}
		_, err = js.AddStream(&nats.StreamConfig{Name: notifyStream, Subjects: []string{notifySubject}, Storage: nats.FileStorage, MaxAge: 72 * time.Hour})
		if err == nil {
			return
		}
		log.Printf("ensure stream (retrying): %v", err)
		time.Sleep(time.Second)
	}
}

func sweep(ctx context.Context, pool *pgxpool.Pool) {
	rows, err := pool.Query(ctx, "SELECT DISTINCT alert_id FROM notification_outbox WHERE status='pending' ORDER BY alert_id LIMIT 50")
	if err != nil {
		return
	}
	var ids []int64
	for rows.Next() {
		var id int64
		if err := rows.Scan(&id); err == nil {
			ids = append(ids, id)
		}
	}
	rows.Close()
	for _, id := range ids {
		if err := processAlert(ctx, pool, id); err != nil {
			log.Printf("sweep alert %d: %v", id, err)
		}
	}
}

func processAlert(ctx context.Context, pool *pgxpool.Pool, alertID int64) error {
	tx, err := pool.Begin(ctx)
	if err != nil {
		return fmt.Errorf("begin: %w", err)
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, "SELECT channel FROM notification_outbox WHERE alert_id=$1 AND status='pending' ORDER BY channel", alertID)
	if err != nil {
		return fmt.Errorf("select outbox: %w", err)
	}
	var chans []string
	for rows.Next() {
		var ch string
		if err := rows.Scan(&ch); err != nil {
			rows.Close()
			return err
		}
		chans = append(chans, ch)
	}
	rows.Close()
	for _, ch := range chans {
		if _, err := tx.Exec(ctx, "INSERT INTO notifications(alert_id, channel, status, sent_at) VALUES ($1,$2,'sent',now()) ON CONFLICT (alert_id, channel) DO NOTHING", alertID, ch); err != nil {
			return fmt.Errorf("insert notification: %w", err)
		}
		if _, err := tx.Exec(ctx, "UPDATE notification_outbox SET status='sent', sent_at=now() WHERE alert_id=$1 AND channel=$2", alertID, ch); err != nil {
			return fmt.Errorf("mark outbox sent: %w", err)
		}
	}
	return tx.Commit(ctx)
}
