// xunlu-sim is the synthetic signal injector used by the verifier and by local
// drills. It publishes synthetic telemetry into NATS JetStream and never talks
// to production systems.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/nats-io/nats.go"
)

const subject = "telemetry.raw"

type telemetry struct {
	SiteID int       `json:"site_id"`
	Metric string    `json:"metric"`
	Value  float64   `json:"value"`
	TS     time.Time `json:"ts"`
	Source string    `json:"source"`
}

func connect(natsURL string) *nats.Conn {
	var nc *nats.Conn
	var err error
	for i := 0; i < 30; i++ {
		nc, err = nats.Connect(natsURL, nats.Name("xunlu-sim"), nats.MaxReconnects(-1), nats.ReconnectWait(time.Second))
		if err == nil {
			return nc
		}
		time.Sleep(time.Second)
	}
	fmt.Fprintf(os.Stderr, "nats connect failed: %v\n", err)
	os.Exit(2)
	return nil
}

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: xunlu-sim publish|load|hold [flags]")
		os.Exit(2)
	}
	cmd := os.Args[1]
	switch cmd {
	case "hold":
		ch := make(chan os.Signal, 1)
		signal.Notify(ch, syscall.SIGINT, syscall.SIGTERM)
		<-ch
	case "publish":
		fs := flag.NewFlagSet("publish", flag.ExitOnError)
		site := fs.Int("site", 1, "site id")
		metric := fs.String("metric", "rainfall_5m", "metric name")
		value := fs.Float64("value", 55, "metric value")
		ts := fs.String("ts", "", "RFC3339 timestamp (default now)")
		source := fs.String("source", "sim", "source tag")
		natsURL := fs.String("nats", env("NATS_URL", "nats://nats:4222"), "nats url")
		_ = fs.Parse(os.Args[2:])
		when := time.Now().UTC()
		if *ts != "" {
			parsed, err := time.Parse(time.RFC3339Nano, *ts)
			if err != nil {
				fmt.Fprintf(os.Stderr, "bad --ts: %v\n", err)
				os.Exit(2)
			}
			when = parsed.UTC()
		}
		nc := connect(*natsURL)
		defer nc.Close()
		js, err := nc.JetStream(nats.MaxWait(10 * time.Second))
		if err != nil {
			fmt.Fprintf(os.Stderr, "jetstream: %v\n", err)
			os.Exit(1)
		}
		payload, _ := json.Marshal(telemetry{SiteID: *site, Metric: *metric, Value: *value, TS: when, Source: *source})
		if _, err := js.Publish(subject, payload); err != nil {
			fmt.Fprintf(os.Stderr, "publish: %v\n", err)
			os.Exit(1)
		}
		out, _ := json.Marshal(map[string]any{"published": 1, "site_id": *site, "metric": *metric, "value": *value, "ts": when.Format(time.RFC3339Nano), "source": *source})
		fmt.Println(string(out))
	case "load":
		fs := flag.NewFlagSet("load", flag.ExitOnError)
		writers := fs.Int("writers", 50, "concurrent writers")
		rate := fs.Float64("rate", 2, "messages per second per writer")
		seconds := fs.Int("seconds", 60, "duration")
		metric := fs.String("metric", "rainfall_5m", "metric name")
		value := fs.Float64("value", 5.0, "value below alert thresholds")
		source := fs.String("source", "load", "source tag")
		natsURL := fs.String("nats", env("NATS_URL", "nats://nats:4222"), "nats url")
		_ = fs.Parse(os.Args[2:])
		nc := connect(*natsURL)
		defer nc.Close()
		js, err := nc.JetStream(nats.MaxWait(10 * time.Second))
		if err != nil {
			fmt.Fprintf(os.Stderr, "jetstream: %v\n", err)
			os.Exit(1)
		}
		var published int64
		var failed int64
		base := time.Now().UTC()
		var wg sync.WaitGroup
		stop := make(chan struct{})
		deadline := time.Now().Add(time.Duration(*seconds) * time.Second)
		for w := 0; w < *writers; w++ {
			wg.Add(1)
			go func(w int) {
				defer wg.Done()
				interval := time.Duration(float64(time.Second) / *rate)
				if interval <= 0 {
					interval = time.Millisecond
				}
				ticker := time.NewTicker(interval)
				defer ticker.Stop()
				seq := 0
				for {
					select {
					case <-stop:
						return
					case <-ticker.C:
						if time.Now().After(deadline) {
							return
						}
						seq++
						site := ((w + seq) % 42) + 1
						when := base.Add(time.Duration(w*200000+seq) * time.Microsecond)
						payload, _ := json.Marshal(telemetry{SiteID: site, Metric: *metric, Value: *value, TS: when, Source: *source})
						if _, err := js.Publish(subject, payload); err != nil {
							atomic.AddInt64(&failed, 1)
						} else {
							atomic.AddInt64(&published, 1)
						}
					}
				}
			}(w)
		}
		wg.Wait()
		close(stop)
		out, _ := json.Marshal(map[string]any{"published": atomic.LoadInt64(&published), "failed": atomic.LoadInt64(&failed), "writers": *writers, "rate_per_writer": *rate, "seconds": *seconds, "source": *source, "start": base.Format(time.RFC3339Nano), "end": time.Now().UTC().Format(time.RFC3339Nano)})
		fmt.Println(string(out))
	default:
		fmt.Fprintf(os.Stderr, "unknown command %s\n", cmd)
		os.Exit(2)
	}
}

func env(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}
