package main

import (
	"context"
	"encoding/json"
	"log"
	"time"

	"github.com/redis/go-redis/v9"
	"xunlu.local/v340/internal/model"
)

// v3.4.0 owns a version-scoped cache key, so v3.3.2 replicas that still read
// the shared v1 key during a mixed rollout never see the new envelope format.
// Decode failures are treated as a miss and self-heal by deleting the entry.
const alertsCacheKey = "xunlu:alerts:open:v340"
const alertsCacheTTL = 20 * time.Second

func logCacheError(err error) {
	log.Printf("alert cache read error (treating as miss): %v", err)
}

type alertEnvelope struct {
	Schema      int           `json:"schema"`
	GeneratedAt time.Time     `json:"generated_at"`
	Items       []model.Alert `json:"items"`
}

func cacheGetAlerts(ctx context.Context, rdb *redis.Client) ([]model.Alert, bool, error) {
	raw, err := rdb.Get(ctx, alertsCacheKey).Result()
	if err == redis.Nil {
		return nil, false, nil
	}
	if err != nil {
		logCacheError(err)
		return nil, false, nil
	}
	var env alertEnvelope
	if err := json.Unmarshal([]byte(raw), &env); err != nil || env.Schema != 340 {
		_ = rdb.Del(ctx, alertsCacheKey).Err()
		return nil, false, nil
	}
	if env.Items == nil {
		env.Items = []model.Alert{}
	}
	return env.Items, true, nil
}

func cacheSetAlerts(ctx context.Context, rdb *redis.Client, items []model.Alert) {
	if items == nil {
		items = []model.Alert{}
	}
	raw, err := json.Marshal(alertEnvelope{Schema: 340, GeneratedAt: time.Now().UTC(), Items: items})
	if err != nil {
		return
	}
	_ = rdb.Set(ctx, alertsCacheKey, raw, alertsCacheTTL).Err()
}

func cacheInvalidate(ctx context.Context, rdb *redis.Client) {
	_ = rdb.Del(ctx, alertsCacheKey).Err()
}
