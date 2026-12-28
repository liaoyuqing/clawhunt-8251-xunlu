package main

import (
	"context"
	"encoding/json"
	"time"

	"github.com/redis/go-redis/v9"
	"xunlu.local/v332/internal/model"
)

// v3.3.2 alert-list cache layout: a plain JSON array under a shared key.
const alertsCacheKey = "xunlu:alerts:open:v1"
const alertsCacheTTL = 20 * time.Second

func cacheGetAlerts(ctx context.Context, rdb *redis.Client) ([]model.Alert, bool, error) {
	raw, err := rdb.Get(ctx, alertsCacheKey).Result()
	if err == redis.Nil {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, nil
	}
	var out []model.Alert
	if err := json.Unmarshal([]byte(raw), &out); err != nil {
		// v3.3.2 tolerates an unreadable cache entry and falls back to the database.
		_ = rdb.Del(ctx, alertsCacheKey).Err()
		return nil, false, nil
	}
	return out, true, nil
}

func cacheSetAlerts(ctx context.Context, rdb *redis.Client, items []model.Alert) {
	raw, err := json.Marshal(items)
	if err != nil {
		return
	}
	_ = rdb.Set(ctx, alertsCacheKey, raw, alertsCacheTTL).Err()
}

func cacheInvalidate(ctx context.Context, rdb *redis.Client) {
	_ = rdb.Del(ctx, alertsCacheKey).Err()
}
