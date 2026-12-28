package main

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/redis/go-redis/v9"
	"xunlu.local/v340/internal/model"
)

// v3.4.0 alert-list cache layout: an envelope with a schema marker and items.
// BUG: the key is shared with v3.3.2, whose payload is a bare JSON array.
const alertsCacheKey = "xunlu:alerts:open:v1"
const alertsCacheTTL = 20 * time.Second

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
		return nil, false, fmt.Errorf("redis get: %w", err)
	}
	var env alertEnvelope
	if err := json.Unmarshal([]byte(raw), &env); err != nil {
		return nil, false, fmt.Errorf("decode alert cache: %w", err)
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
