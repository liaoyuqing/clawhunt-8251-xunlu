<script>
  import { onMount, onDestroy } from 'svelte';

  const SEVERITIES = ['红色预警', '橙色预警'];

  let user = null;
  let username = '';
  let password = '';
  let loginError = '';
  let loggingIn = false;

  let sites = [];
  let alerts = [];
  let bulletins = [];
  let statusFilter = 'open';
  let severityFilter = 'all';
  let siteFilter = 'all';
  let conn = 'offline';
  let everConnected = false;
  let wasDown = false;
  let ackError = '';
  let refreshing = false;
  let lastSync = '';

  let es = null;

  async function api(path, opts = {}) {
    const res = await fetch(path, { credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, ...opts });
    if (res.status === 401) { user = null; throw new Error('unauthenticated'); }
    let body = null;
    try { body = await res.json(); } catch (e) { body = null; }
    if (!res.ok) {
      const err = new Error((body && body.message) || ('HTTP ' + res.status));
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  function upsertAlert(a) {
    if (!a || typeof a.id === 'undefined') return;
    const idx = alerts.findIndex(x => x.id === a.id);
    if (idx >= 0) {
      if (Number(a.version || 0) >= Number(alerts[idx].version || 0)) {
        alerts = alerts.map((x, i) => (i === idx ? { ...x, ...a } : x));
      }
    } else {
      alerts = [a, ...alerts];
    }
    alerts = [...alerts].sort((p, q) => (p.raised_at < q.raised_at ? 1 : p.raised_at > q.raised_at ? -1 : q.id - p.id));
  }

  async function refresh(fresh = false) {
    refreshing = true;
    try {
      const q = fresh ? '?status=all&nocache=1' : '?status=all';
      const [a, b] = await Promise.all([api('/api/alerts' + q), api('/api/bulletins')]);
      alerts = Array.isArray(a) ? a : [];
      bulletins = Array.isArray(b) ? b : [];
      lastSync = new Date().toISOString();
    } catch (err) {
      if (err && err.status !== 401) { /* keep previous cards, banner already reports link state */ }
    } finally { refreshing = false; }
  }

  async function loadSites() {
    sites = await api('/api/sites');
  }

  function closeStream() {
    if (es) { es.close(); es = null; }
  }

  function connectStream() {
    closeStream();
    es = new EventSource('/api/stream');
    es.addEventListener('hello', async () => {
      const recovered = everConnected && wasDown;
      everConnected = true;
      wasDown = false;
      conn = recovered ? 'recovered' : 'online';
      if (recovered) {
        await refresh(true);
        setTimeout(() => { if (conn === 'recovered') conn = 'online'; }, 5000);
      }
    });
    es.addEventListener('alert', async (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg && msg.alert) upsertAlert(msg.alert);
        if (msg && msg.type === 'alert.acked') await refresh(true);
      } catch (e) { /* ignore malformed event frames */ }
    });
    es.onerror = () => {
      conn = 'offline';
      wasDown = true;
    };
  }

  async function doLogin(e) {
    if (e && e.preventDefault) e.preventDefault();
    loggingIn = true;
    loginError = '';
    try {
      await api('/api/login', { method: 'POST', body: JSON.stringify({ username, password }) });
      user = await api('/api/me');
      await loadSites();
      await refresh(true);
      wasDown = false;
      connectStream();
    } catch (err) {
      loginError = err.status === 403 ? '来源校验未通过（跨站请求被拒绝）' : '账号或口令不正确';
    } finally {
      loggingIn = false;
    }
  }

  async function doLogout() {
    try { await api('/api/logout', { method: 'POST' }); } catch (e) { /* ignore */ }
    closeStream();
    user = null;
    alerts = [];
    bulletins = [];
    conn = 'offline';
    everConnected = false;
  }

  async function ackAlert(a) {
    ackError = '';
    try {
      const payload = a.version ? { version: a.version } : {};
      const res = await api('/api/alerts/' + a.id + '/ack', { method: 'POST', body: JSON.stringify(payload) });
      if (res && res.alert) upsertAlert(res.alert);
      await refresh(true);
    } catch (err) {
      if (err.status === 409) {
        ackError = '该告警已被确认（确认不可覆盖）';
        await refresh(true);
      } else if (err.status === 403) {
        ackError = '来源校验未通过，确认被拒绝';
      } else if (err.status !== 401) {
        ackError = '确认失败：' + err.message;
      }
    }
  }

  function fmt(ts) {
    if (!ts) return '—';
    try { return new Date(ts).toLocaleString('zh-CN', { hour12: false }); } catch (e) { return ts; }
  }

  $: filteredAlerts = alerts.filter(a => {
    if (severityFilter !== 'all' && a.severity !== severityFilter) return false;
    if (siteFilter !== 'all' && String(a.site_id) !== siteFilter) return false;
    if (statusFilter !== 'all' && a.status !== statusFilter) return false;
    return true;
  });
  $: openCount = alerts.filter(a => a.status === 'open').length;
  $: ackedCount = alerts.filter(a => a.status === 'acked').length;

  onMount(async () => {
    try {
      user = await api('/api/me');
      await loadSites();
      await refresh(true);
      wasDown = false;
      connectStream();
    } catch (err) { user = null; }
  });

  onDestroy(() => closeStream());
</script>

<svelte:head><title>浔鹭水文 · 汛期遥测值班台</title></svelte:head>

<main>
  <header class="topbar">
    <div>
      <div class="brand">浔鹭水文 · 汛期遥测值班台</div>
      <div class="sub">Xunlu Hydrometry · Flood-season Telemetry Duty Desk</div>
    </div>
    {#if user}
      <div class="who">
        <span data-testid="current-user">值班员：{user.display_name}（{user.username} · {user.role}）</span>
        <button class="ghost" on:click={doLogout}>退出</button>
      </div>
    {/if}
  </header>

  {#if !user}
    <section class="panel login" aria-label="值班登录">
      <h1>值班登录</h1>
      <form on:submit={doLogin}>
        <label for="username">值班账号</label>
        <input id="username" name="username" autocomplete="username" bind:value={username} aria-required="true" />
        <label for="password">口令</label>
        <input id="password" name="password" type="password" autocomplete="current-password" bind:value={password} aria-required="true" />
        <button id="login-btn" type="submit" disabled={loggingIn}>{loggingIn ? '登录中…' : '登录'}</button>
        {#if loginError}<p class="error" role="alert" data-testid="login-error">{loginError}</p>{/if}
      </form>
    </section>
  {:else}
    <section class="panel" data-testid="conn-panel" aria-live="polite">
      <span class="conn-badge {conn}" data-testid="conn-banner" role="status">
        {#if conn === 'online'}实时连接正常{:else if conn === 'offline'}连接中断，正在自动重连…{:else}已重连，已重新同步告警{/if}
      </span>
      <span class="muted">未确认 {openCount} · 已确认 {ackedCount} · 最近同步 {fmt(lastSync)}</span>
    </section>

    <section class="panel" aria-label="筛选条件">
      <div class="filters">
        <label for="filter-status">状态</label>
        <select id="filter-status" bind:value={statusFilter}>
          <option value="open">未确认</option>
          <option value="acked">已确认</option>
          <option value="all">全部</option>
        </select>
        <label for="filter-severity">等级</label>
        <select id="filter-severity" bind:value={severityFilter}>
          <option value="all">全部等级</option>
          {#each SEVERITIES as s}<option value={s}>{s}</option>{/each}
        </select>
        <label for="filter-site">站点</label>
        <select id="filter-site" bind:value={siteFilter}>
          <option value="all">全部站点</option>
          {#each sites as s}<option value={String(s.id)}>{s.code} {s.name}</option>{/each}
        </select>
        {#if refreshing}<span class="muted">同步中…</span>{/if}
      </div>
      {#if ackError}<p class="error" role="alert" data-testid="ack-error">{ackError}</p>{/if}
    </section>

    <section class="panel" aria-label="告警列表">
      <h2>告警 · {filteredAlerts.length}</h2>
      <ul class="alerts" data-testid="alert-list">
        {#each filteredAlerts as a (a.id)}
          <li class="alert-card {a.status}" data-testid="alert-card" data-alert-id={a.id} data-status={a.status} data-severity={a.severity}>
            <div class="alert-head">
              <span class="sev {a.severity === '红色预警' ? 'red' : 'orange'}" data-testid="alert-severity">{a.severity}</span>
              <strong>{a.site_code} {a.site_name}</strong>
              <span class="status-text" data-testid="alert-status">{a.status === 'open' ? '未确认' : '已确认'}</span>
            </div>
            <div class="alert-body">
              <span>{a.rule_name}（{a.rule_code}）</span>
              <span>{a.message}</span>
              <span>首次：{fmt(a.raised_at)} · 最近：{fmt(a.last_seen)} · 合并次数：{a.occurrences} · 版本：{a.version || 1}</span>
              {#if a.status === 'acked'}
                <span data-testid="acked-meta">确认人：{a.acked_by} · 确认时间：{fmt(a.acked_at)}</span>
              {:else}
                <button class="ack" data-testid="ack-btn" aria-label="确认告警 {a.site_code} {a.rule_name}" on:click={() => ackAlert(a)}>确认告警</button>
              {/if}
            </div>
          </li>
        {:else}
          <li class="empty" data-testid="empty-alerts">当前筛选条件下没有告警</li>
        {/each}
      </ul>
    </section>

    <section class="panel" aria-label="快报归档" data-testid="bulletin-panel">
      <h2>快报归档（只读）· {bulletins.length}</h2>
      <ul class="bulletins">
        {#each bulletins.slice(0, 20) as b (b.id)}
          <li data-testid="bulletin-item" data-bulletin-id={b.id} data-alert-version={b.alert_version}>
            <strong>{b.title}</strong>
            <div class="muted">快照版本：v{b.alert_version} · 告警 #{b.alert_id} · 生成 {fmt(b.created_at)}</div>
            {#if b.body}
              <div class="snap">{b.body.site_code} {b.body.site_name} · {b.body.rule_name} · {b.body.message} · 确认人 {b.body.acked_by} · 确认时版本 v{b.body.alert_version}</div>
            {/if}
          </li>
        {:else}
          <li class="empty">暂无快报</li>
        {/each}
      </ul>
    </section>
  {/if}
</main>

<style>
  main { max-width: 1080px; margin: 0 auto; padding: 16px; }
  .topbar { display: flex; justify-content: space-between; align-items: center; gap: 16px; padding: 12px 4px 20px; }
  .brand { font-size: 22px; font-weight: 700; letter-spacing: 0.02em; }
  .sub { font-size: 12px; color: #5b6b78; }
  .who { display: flex; align-items: center; gap: 10px; font-size: 13px; }
  .panel { background: #fff; border: 1px solid #d8e0e6; border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
  .login { max-width: 420px; margin: 48px auto; }
  .login label { display: block; margin-top: 12px; font-size: 13px; }
  .login input { width: 100%; padding: 8px 10px; margin-top: 4px; border: 1px solid #b9c6cf; border-radius: 6px; }
  button { cursor: pointer; border-radius: 6px; border: 1px solid #1d6fb8; background: #1d6fb8; color: #fff; padding: 7px 14px; }
  button.ghost { background: #fff; color: #1d6fb8; }
  button:disabled { opacity: 0.6; cursor: default; }
  .login button { margin-top: 16px; width: 100%; }
  .error { color: #a61b1b; font-size: 13px; }
  .conn-badge { display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 13px; font-weight: 600; border: 1px solid transparent; }
  .conn-badge.online { background: #e5f3ea; color: #155c31; border-color: #8fcfaa; }
  .conn-badge.offline { background: #fdecec; color: #9c1c1c; border-color: #e3a4a4; }
  .conn-badge.recovered { background: #e8f0fb; color: #164a8a; border-color: #9bbce5; }
  .muted { color: #5b6b78; font-size: 12px; margin-left: 10px; }
  .filters { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; font-size: 13px; }
  .filters select { padding: 5px 8px; border: 1px solid #b9c6cf; border-radius: 6px; background: #fff; }
  h2 { font-size: 16px; margin: 0 0 10px; }
  ul { list-style: none; padding: 0; margin: 0; }
  .alert-card { border: 1px solid #dde5ea; border-left-width: 4px; border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; }
  .alert-card.open { border-left-color: #c96a12; }
  .alert-card.acked { border-left-color: #2c7a4b; background: #f6faf7; }
  .alert-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 14px; }
  .sev { font-size: 12px; font-weight: 700; padding: 2px 8px; border-radius: 4px; border: 1px solid; }
  .sev.red { background: #fbe9e9; color: #a11d1d; border-color: #e0a3a3; }
  .sev.orange { background: #fdf1e2; color: #8c4a0a; border-color: #e6c193; }
  .status-text { font-size: 12px; font-weight: 700; margin-left: auto; }
  .alert-body { display: flex; flex-direction: column; gap: 4px; font-size: 13px; margin-top: 6px; }
  .alert-body button.ack { align-self: flex-start; margin-top: 4px; }
  .bulletins li { border-top: 1px solid #e6ecf0; padding: 8px 0; font-size: 13px; }
  .bulletins li:first-child { border-top: none; }
  .snap { margin-top: 4px; color: #2f3e4a; }
  .empty { color: #5b6b78; font-size: 13px; padding: 8px 0; }
</style>
