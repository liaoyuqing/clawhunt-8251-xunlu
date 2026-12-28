-- Deterministic synthetic seed: 42 sites, 9 duty accounts, 4 rules,
-- 1,088,640 telemetry rows (90 days, 42 sites, 2 metrics, 10-minute step),
-- 180 historical alerts (120 acked, 60 open), 120 bulletins, 360 notifications.
-- The script is idempotent: replaying it leaves row counts and data unchanged.

INSERT INTO sites(id, code, name, basin)
SELECT g, 'XL' || lpad(g::text, 2, '0'),
  (ARRAY['青石','白鹭','云溪','双桥','苍岭','竹坞','松湾','鹤洲','芦荡','石堰','梅溪','柳岸','桃汛','枫桥','荷塘','雁回','龙潭','虎跳','鹿鸣','渔歌','茶山','桑田','稻香','蓼花','苇塘','杏岭','桐坡','桂溪','枣林','栗坪','槐荫','樟坞','楠溪','杉坡','柏岭','樟潭','榆湾','槐浦','枫泾','柳溪','芦花','萍洲'])[g],
  '浔鹭流域' || (((g - 1) / 7) + 1)::text || '片区'
FROM generate_series(1, 42) AS g
ON CONFLICT (id) DO NOTHING;

INSERT INTO duty_users(username, display_name, role, salt, password_hash)
SELECT 'duty' || lpad(g::text, 2, '0'),
  (ARRAY['值班长甲','值班员乙','值班员丙','值班员丁','值班员戊','值班员己','值班员庚','值班员辛','值班员壬'])[g],
  CASE WHEN g = 1 THEN '值班长' ELSE '值班员' END,
  'xunlu-salt-' || lpad(g::text, 2, '0'),
  encode(sha256(convert_to('xunlu-salt-' || lpad(g::text, 2, '0') || ':duty-demo-2026', 'UTF8')), 'hex')
FROM generate_series(1, 9) AS g
ON CONFLICT (username) DO NOTHING;

INSERT INTO rules(id, code, name, metric, threshold, severity) VALUES
  (1, 'R-RAIN-ORANGE', '短时强降雨橙色阈值', 'rainfall_5m', 30.00, '橙色预警'),
  (2, 'R-RAIN-RED', '短时强降雨红色阈值', 'rainfall_5m', 50.00, '红色预警'),
  (3, 'R-LEVEL-ORANGE', '水位超警橙色阈值', 'water_level', 12.50, '橙色预警'),
  (4, 'R-LEVEL-RED', '水位超保红色阈值', 'water_level', 15.00, '红色预警')
ON CONFLICT (id) DO NOTHING;

CREATE UNIQUE INDEX IF NOT EXISTS telemetry_site_metric_ts_uniq ON telemetry(site_id, metric, ts);

INSERT INTO telemetry(site_id, metric, value, ts, source)
SELECT s.id, m.metric,
  CASE WHEN m.metric = 'water_level' THEN
    round((8.0 + (s.id % 6) * 0.5
      + 2.0 * sin(extract(epoch FROM (t.ts - timestamptz '2026-09-21 00:00:00+00')) / 86400.0 / 7.0)
      + (abs(hashtext(s.id::text || t.ts::text)) % 100) / 100.0 * 0.6)::numeric, 2)
  ELSE
    round(((abs(hashtext(s.id::text || t.ts::text || 'rain')::bigint) % 420) / 10.0)::numeric, 2)
  END,
  t.ts, 'seed'
FROM sites s
CROSS JOIN (VALUES ('water_level'), ('rainfall_5m')) AS m(metric)
CROSS JOIN generate_series(timestamptz '2026-09-21 00:00:00+00', timestamptz '2026-12-20 00:00:00+00', interval '10 minutes') AS t(ts)
ON CONFLICT (site_id, metric, ts) DO NOTHING;
ANALYZE telemetry;

INSERT INTO alerts(id, site_id, rule_id, status, severity, metric, value, message, occurrences, raised_at, last_seen, acked_at, acked_by)
SELECT
  g,
  ((g * 7) % 42) + 1,
  ((g - 1) % 4) + 1,
  CASE WHEN g <= 120 THEN 'acked' ELSE 'open' END,
  r.severity,
  r.metric,
  round((r.threshold + ((g % 7) * 1.1))::numeric, 2),
  r.metric || '=' || to_char(r.threshold + ((g % 7) * 1.1), 'FM990.00') || ' 触发「' || r.name || '」（阈值 ' || to_char(r.threshold, 'FM990.00') || '）',
  (g % 5) + 1,
  timestamptz '2026-12-20 00:00:00+00' - (g * interval '8 hours'),
  timestamptz '2026-12-20 00:00:00+00' - (g * interval '8 hours') + ((g % 4) * interval '10 minutes'),
  CASE WHEN g <= 120 THEN timestamptz '2026-12-20 00:00:00+00' - (g * interval '8 hours') + interval '30 minutes' END,
  CASE WHEN g <= 120 THEN 'duty0' || ((g % 9) + 1) END
FROM generate_series(1, 180) AS g
JOIN rules r ON r.id = ((g - 1) % 4) + 1
ON CONFLICT (id) DO NOTHING;

INSERT INTO bulletins(id, alert_id, alert_version, title, body, created_at)
SELECT row_number() OVER (ORDER BY a.id), a.id, 1,
  '快报·' || s.code || '·' || r.name || '·' || to_char(a.acked_at, 'YYYY-MM-DD HH24:MI'),
  jsonb_build_object(
    'alert_id', a.id, 'alert_version', 1, 'site_code', s.code, 'site_name', s.name,
    'rule_code', r.code, 'rule_name', r.name, 'severity', a.severity, 'metric', a.metric,
    'value', a.value, 'message', a.message, 'occurrences', a.occurrences,
    'raised_at', a.raised_at, 'acked_by', a.acked_by, 'acked_at', a.acked_at),
  a.acked_at + interval '1 minute'
FROM alerts a JOIN sites s ON s.id = a.site_id JOIN rules r ON r.id = a.rule_id
WHERE a.status = 'acked' AND a.id <= 120 ORDER BY a.id
ON CONFLICT (id) DO NOTHING;

INSERT INTO notifications(alert_id, channel, status, sent_at)
SELECT a.id, c.channel, 'sent', a.raised_at + interval '5 seconds'
FROM alerts a CROSS JOIN (VALUES ('sms'), ('webhook')) AS c(channel)
WHERE a.id <= 180
ON CONFLICT (alert_id, channel) DO NOTHING;

SELECT setval(pg_get_serial_sequence('alerts','id'), (SELECT COALESCE(MAX(id), 1) FROM alerts));
SELECT setval(pg_get_serial_sequence('bulletins','id'), (SELECT COALESCE(MAX(id), 1) FROM bulletins));
SELECT setval(pg_get_serial_sequence('notifications','id'), (SELECT COALESCE(MAX(id), 1) FROM notifications));
ANALYZE alerts;
ANALYZE bulletins;
ANALYZE notifications;
