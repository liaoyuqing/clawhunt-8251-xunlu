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
	notifyStream = "NOTIFY"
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
		nc, err = nats.Connect(env("NATS_URL", "nats://nats:4222"), nats.Name("xunlu-notify"), nats.MaxReconnects(-1), nats.ReconnectWait(time.Second))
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
	log.Println("notify worker started")
	for {
		select {
		case <-ctx.Done():
			return
		default:
		}
		msgs, err := sub.Fetch(16, nats.MaxWait(500*time.Millisecond))
		if err != nil {
			if errors.Is(err, nats.ErrTimeout) || errors.Is(err, context.DeadlineExceeded) {
				continue
			}
			log.Printf("fetch: %v", err)
			time.Sleep(300 * time.Millisecond)
			continue
		}
		for _, msg := range msgs {
			if err := deliver(ctx, pool, msg.Data); err != nil {
				log.Printf("deliver failed: %v", err)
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

// deliver writes one notification row per (alert, channel) before the message
// is acknowledged, so a crash can only cause a harmless redelivery.
func deliver(ctx context.Context, pool *pgxpool.Pool, data []byte) error {
	var job notifyJob
	if err := json.Unmarshal(data, &job); err != nil {
		return nil
	}
	if job.AlertID <= 0 {
		return nil
	}
	if len(job.Channels) == 0 {
		job.Channels = []string{"sms", "webhook"}
	}
	tx, err := pool.Begin(ctx)
	if err != nil {
		return fmt.Errorf("begin: %w", err)
	}
	defer tx.Rollback(ctx)
	for _, ch := range job.Channels {
		if _, err := tx.Exec(ctx, "INSERT INTO notifications(alert_id, channel, status, sent_at) VALUES ($1,$2,'sent',now()) ON CONFLICT (alert_id, channel) DO NOTHING", job.AlertID, ch); err != nil {
			return fmt.Errorf("insert notification: %w", err)
		}
	}
	return tx.Commit(ctx)
}