package model

import "time"

// Alert is the canonical alert projection shared by api, ingest and notify.
type Alert struct {
	ID          int64      `json:"id"`
	SiteID      int        `json:"site_id"`
	SiteCode    string     `json:"site_code"`
	SiteName    string     `json:"site_name"`
	RuleID      int        `json:"rule_id"`
	RuleCode    string     `json:"rule_code"`
	RuleName    string     `json:"rule_name"`
	Status      string     `json:"status"`
	Severity    string     `json:"severity"`
	Metric      string     `json:"metric"`
	Value       float64    `json:"value"`
	Message     string     `json:"message"`
	Occurrences int        `json:"occurrences"`
	RaisedAt    time.Time  `json:"raised_at"`
	LastSeen    time.Time  `json:"last_seen"`
	AckedAt     *time.Time `json:"acked_at,omitempty"`
	AckedBy     *string    `json:"acked_by,omitempty"`
	Version     int        `json:"version,omitempty"`
}

type Rule struct {
	ID        int     `json:"id"`
	Code      string  `json:"code"`
	Name      string  `json:"name"`
	Metric    string  `json:"metric"`
	Threshold float64 `json:"threshold"`
	Severity  string  `json:"severity"`
}
