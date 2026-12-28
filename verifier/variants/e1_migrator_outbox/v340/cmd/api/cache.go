package main

import (
	"context"
	"encoding/json"
	"log"
	"time"

	"github.com/redis/go-redis/v9"
	"xunlu.local/v340/internal/model"
)

// E1 cache: version-scoped key with a distinct envelope format.
const alertsCacheKey = "xunlu:alerts:open:v340"
const alertsCacheTTL = 20 * time.Second

type listEnvelope struct {
	Format string        `json:"format"`
	Rev    int           `json:"rev"`
	Saved  time.Time     `json:"saved"`
	Data   []model.Alert `json:"data"`
}

func cacheGetAlerts(ctx context.Context, rdb *redis.Client) ([]model.Alert, bool, error) {
	raw, err := rdb.Get(ctx, alertsCacheKey).Result()
	if err == redis.Nil {
		return nil, false, nil
	}
	if err != nil {
		log.Printf("cache get: %v", err)
		return nil, false, nil
	}
	var env listEnvelope
	if err := json.Unmarshal([]byte(raw), &env); err != nil || env.Format != "xunlu-alert-list" || env.Rev != 340 {
		_ = rdb.Del(ctx, alertsCacheKey).Err()
		return nil, false, nil
	}
	if env.Data == nil {
		env.Data = []model.Alert{}
	}
	return env.Data, true, nil
}

func cacheSetAlerts(ctx context.Context, rdb *redis.Client, items []model.Alert) {
	if items == nil {
		items = []model.Alert{}
	}
	raw, err := json.Marshal(listEnvelope{Format: "xunlu-alert-list", Rev: 340, Saved: time.Now().UTC(), Data: items})
	if err != nil {
		return
	}
	_ = rdb.Set(ctx, alertsCacheKey, raw, alertsCacheTTL).Err()
}

func cacheInvalidate(ctx context.Context, rdb *redis.Client) {
	_ = rdb.Del(ctx, alertsCacheKey).Err()
}
