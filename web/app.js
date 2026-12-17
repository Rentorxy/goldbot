// GoldBot UI
const $ = (s) => document.querySelector(s);
const state = { meta: null, bt: null, charts: {}, chat: [], pollTimer: null };
const LC = window.LightweightCharts;

const fmtPct = (v, d = 1) => (v == null || isNaN(v) ? '–' : (v * 100).toFixed(d) + ' %');
const fmtNum = (v, d = 2) => (v == null || isNaN(v) ? '–' : Number(v).toLocaleString('sk-SK', { minimumFractionDigits: d, maximumFractionDigits: d }));
const cls = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : '');
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function toast(msg, err = false) {
  const d = document.createElement('div');
  d.textContent = msg; if (err) d.className = 'err';
  $('#toast').appendChild(d); setTimeout(() => d.remove(), err ? 7000 : 3500);
}

async function api(path, body, method) {
  const r = await fetch(path, { method: method || (body !== undefined ? 'POST' : 'GET'), headers: { 'Content-Type': 'application/json' }, body: body !== undefined ? JSON.stringify(body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}

async function busy(btn, fn) {
  const t = btn.textContent; btn.disabled = true; btn.textContent = '…';
  try { return await fn(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; btn.textContent = t; }
}

// ---------------------------------------------------------------- charts
function mkChart(id, opts = {}) {
  const el = document.getElementById(id);
  if (state.charts[id]) { state.charts[id].remove(); }
  const c = LC.createChart(el, {
    layout: { background: { color: 'transparent' }, textColor: '#8a93a6', fontFamily: 'Inter' },
    grid: { vertLines: { color: '#1b212c' }, horzLines: { color: '#1b212c' } },
    rightPriceScale: { borderColor: '#232a36' }, timeScale: { borderColor: '#232a36', timeVisible: true, minBarSpacing: 0.05 },
    crosshair: { mode: 0 }, autoSize: true, ...opts,
  });
  state.charts[id] = c; return c;
}
const fit = (c) => requestAnimationFrame(() => c.timeScale().fitContent());
const line = (time, vals) => time.map((t, i) => ({ time: t, value: vals[i] })).filter((p) => p.value != null);
const COLORS = ['#f5c451', '#5aa9ff', '#2ecc8f', '#ff5c6c', '#b388ff', '#ff9f43', '#00d2d3', '#ff6bcb'];

function kpis(el, items) {
  $(el).innerHTML = items.map(([label, val, sub, c]) => `<div class="kpi"><small>${label}</small><b class="${c || ''}">${val}</b>${sub ? `<em>${sub}</em>` : ''}</div>`).join('');
}

function sym() { return { symbol: $('#symbol').value, interval: $('#interval').value }; }

// ---------------------------------------------------------------- init
async function init() {
  state.meta = await api('/api/meta');
  $('#symbol').innerHTML = Object.entries(state.meta.symbols).map(([k, v]) => `<option value="${k}">${k} – ${v}</option>`).join('');
  $('#interval').innerHTML = state.meta.intervals.map((i) => `<option ${i === '1d' ? 'selected' : ''}>${i}</option>`).join('');
  const opts = state.meta.strategies.map((s) => `<option value="${s.key}">${s.name} · ${s.family}</option>`).join('');
  $('#btStrategy').innerHTML = opts;
  $('#ppStrategy').innerHTML = opts + '<option value="claude">Claude AI (rozhoduje Claude)</option>';
  $('#ppBroker').innerHTML = Object.entries(state.meta.brokers).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
  $('#btStrategy').value = 'ensemble';
  const q = new URLSearchParams(location.search);
  if (q.get('symbol')) $('#symbol').value = q.get('symbol');
  if (q.get('interval')) $('#interval').value = q.get('interval');
  renderParams();
  renderClaudeStatus();
  document.querySelectorAll('#tabs button').forEach((b) => b.onclick = () => showTab(b.dataset.tab));
  $('#symbol').onchange = $('#interval').onchange = () => { loadOverview(); };
  bind();
  loadOverview();
  loadPaper();
  if (q.get('tab')) showTab(q.get('tab'));
  if (q.get('run') === 'bt') runBacktest();
}

function showTab(t) {
  document.querySelectorAll('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === t));
  document.querySelectorAll('.tab').forEach((s) => s.classList.toggle('active', s.id === t));
  if (t === 'paper') loadPaper();
  if (t === 'settings') loadSettings();
}

// ---------------------------------------------------------------- settings
async function loadSettings() {
  try {
    const r = await api('/api/settings');
    $('#setPath').textContent = r.path;
    const groups = {};
    r.fields.forEach((f) => (groups[f.group] = groups[f.group] || []).push(f));
    $('#setFields').innerHTML = Object.entries(groups).map(([g, fs]) => `<div class="set-group"><h4>${esc(g)}</h4>${fs.map((f) =>
      `<div class="set-row"><label>${esc(f.label)}${f.set ? '<span class="ok-tag">✓ ' + esc(f.secret ? f.hint : 'nastavené') + '</span>' : ''}
        <input name="${f.key}" ${f.secret ? 'type="password" autocomplete="off" placeholder="' + (f.set ? 'ponechať uložené' : 'vložte hodnotu') + '"' : `value="${esc(f.value)}"`}></label></div>`).join('')}</div>`).join('');
  } catch (e) { toast(e.message, true); }
}
async function saveSettings(e) {
  e.preventDefault();
  const vals = {};
  new FormData($('#setForm')).forEach((v, k) => (vals[k] = v));
  const btn = $('#setForm button');
  await busy(btn, async () => {
    const r = await api('/api/settings', vals);
    state.meta.claude = r.claude; renderClaudeStatus();
    toast('Nastavenia uložené'); loadSettings();
  });
}
function renderClaudeStatus() {
  const cs = state.meta.claude;
  $('#clStatus').innerHTML = cs.configured ? `Model: <b>${esc(cs.model)}</b> · effort ${esc(cs.effort)}` : '⚠️ Claude nie je nastavený. Vložte API kľúč v záložke <a href="#" onclick="showTab(\'settings\');return false">Nastavenia</a>.';
}

// ---------------------------------------------------------------- overview
async function loadOverview() {
  try {
    const p = await api(`/api/prices?symbol=${encodeURIComponent($('#symbol').value)}&interval=${$('#interval').value}`);
    $('#ovSource').textContent = `zdroj: ${p.source}${p.source === 'synthetic' ? ' (NIE sú to skutočné ceny)' : ''}`;
    const c = mkChart('priceChart');
    const s = c.addCandlestickSeries({ upColor: '#2ecc8f', downColor: '#ff5c6c', borderVisible: false, wickUpColor: '#2ecc8f', wickDownColor: '#ff5c6c' });
    s.setData(p.bars); fit(c);
    const b = p.bars, last = b[b.length - 1], first = b[0];
    const ch = (n) => b.length > n ? last.close / b[b.length - 1 - n].close - 1 : null;
    kpis('#ovKpis', [
      ['Posledná cena', fmtNum(last.close), new Date(last.time * 1000).toLocaleString('sk-SK')],
      ['Zmena 1 bar', fmtPct(ch(1), 2), '', cls(ch(1))],
      ['Zmena 20 barov', fmtPct(ch(20)), '', cls(ch(20))],
      ['Zmena 250 barov', fmtPct(ch(250)), '', cls(ch(250))],
      ['Od začiatku dát', fmtPct(last.close / first.close - 1, 0), new Date(first.time * 1000).toLocaleDateString('sk-SK')],
    ]);
    compare();
  } catch (e) { toast(e.message, true); }
}

async function compare() {
  const btn = $('#btnCompare');
  await busy(btn, async () => {
    const r = await api('/api/compare', { ...sym(), settings: {} });
    const c = mkChart('compareChart', { rightPriceScale: { mode: 1, borderColor: '#232a36' } });
    r.results.forEach((x, i) => c.addLineSeries({ color: COLORS[i % 8], lineWidth: 2, priceLineVisible: false, lastValueVisible: false, title: x.strategy }).setData(line(x.time, x.equity)));
    fit(c);
    const rows = [...r.results].sort((a, b) => b.metrics.sharpe - a.metrics.sharpe);
    $('#compareTable').innerHTML = `<table><tr><th>Stratégia</th><th>CAGR</th><th>Sharpe</th><th>Max DD</th><th>Obchody</th></tr>${rows.map((x) => `<tr><td>${esc(x.name)}</td><td class="${cls(x.metrics.cagr)}">${fmtPct(x.metrics.cagr)}</td><td>${fmtNum(x.metrics.sharpe)}</td><td class="neg">${fmtPct(x.metrics.max_drawdown)}</td><td>${x.metrics.trades}</td></tr>`).join('')}</table>`;
    $('#signals').innerHTML = r.results.map((x) => {
      const p = x.current_position, meta = state.meta.strategies.find((s) => s.key === x.strategy);
      const k = p > 0.05 ? 'L' : p < -0.05 ? 'S' : 'F';
      const w = Math.min(50, Math.abs(p) * 50);
      return `<div class="sig"><div class="nm">${esc(meta.name)}<div class="fam">${esc(meta.family)}</div></div>
        <div class="bar"><i style="${p >= 0 ? `left:50%;width:${w}%` : `left:${50 - w}%;width:${w}%`};background:${p >= 0 ? '#2ecc8f' : '#ff5c6c'}"></i></div>
        <span class="pill ${k}">${k === 'L' ? 'LONG' : k === 'S' ? 'SHORT' : 'FLAT'} ${p ? p.toFixed(2) : ''}</span></div>`;
    }).join('');
  });
}

// ---------------------------------------------------------------- backtest
function renderParams() {
  const s = state.meta.strategies.find((x) => x.key === $('#btStrategy').value);
  $('#btDesc').textContent = s.description;
  $('#btParams').innerHTML = Object.entries(s.defaults).map(([k, v]) =>
    `<label>${k}<input data-param="${k}" data-type="${typeof v}" value="${esc(v)}" ${typeof v === 'number' ? 'type="number" step="any"' : ''}></label>`).join('');
}
function btPayload() {
  const params = {};
  document.querySelectorAll('#btParams input').forEach((i) => params[i.dataset.param] = i.dataset.type === 'number' ? Number(i.value) : i.value);
  return {
    ...sym(), strategy: $('#btStrategy').value, params, start: $('#btStart').value || null, end: $('#btEnd').value || null,
    settings: { initial_capital: +$('#btCapital').value, max_leverage: +$('#btLev').value, commission_bps: +$('#btComm').value,
      slippage_bps: +$('#btSlip').value, vol_target: +$('#btVol').value / 100, long_only: $('#btLong').checked },
  };
}
function renderEquity(r, title) {
  const m = r.metrics, b = r.benchmark;
  $('#btTitle').textContent = title;
  kpis('#btKpis', [
    ['Celkový výnos', fmtPct(m.total_return, 0), `B&H ${fmtPct(b.total_return, 0)}`, cls(m.total_return)],
    ['CAGR', fmtPct(m.cagr), `B&H ${fmtPct(b.cagr)}`, cls(m.cagr)],
    ['Sharpe', fmtNum(m.sharpe), `B&H ${fmtNum(b.sharpe)}`],
    ['Sortino', fmtNum(m.sortino), ''],
    ['Max. prepad', fmtPct(m.max_drawdown), `B&H ${fmtPct(b.max_drawdown)}`, 'neg'],
    ['Calmar', fmtNum(m.calmar), ''],
    ...(m.trades != null ? [['Obchody', m.trades, `úspešnosť ${fmtPct(m.win_rate, 0)}`], ['Profit factor', fmtNum(m.profit_factor), `v trhu ${fmtPct(m.exposure, 0)}`]] : []),
  ]);
  const c = mkChart('equityChart');
  c.addAreaSeries({ lineColor: '#f5c451', topColor: '#f5c45140', bottomColor: '#f5c45100', lineWidth: 2 }).setData(line(r.series.time, r.series.equity));
  c.addLineSeries({ color: '#5aa9ff', lineWidth: 1, lineStyle: 2 }).setData(line(r.series.time, r.series.benchmark));
  fit(c);
  const dd = r.series.drawdown || (() => { let pk = -Infinity; return r.series.equity.map((v) => { pk = Math.max(pk, v); return v / pk - 1; }); })();
  const d = mkChart('ddChart', { timeScale: { visible: false, minBarSpacing: 0.05 } });
  d.addAreaSeries({ lineColor: '#ff5c6c', topColor: '#ff5c6c00', bottomColor: '#ff5c6c55', lineWidth: 1, priceFormat: { type: 'percent' } }).setData(line(r.series.time, dd.map((x) => x * 100)));
  fit(d);
  c.timeScale().subscribeVisibleLogicalRangeChange((rg) => rg && d.timeScale().setVisibleLogicalRange(rg));
}
async function runBacktest() {
  await busy($('#btRun'), async () => {
    const r = await api('/api/backtest', btPayload());
    state.bt = r; $('#wfCard').hidden = true;
    renderEquity(r, `Krivka kapitálu – ${state.meta.strategies.find((s) => s.key === r.strategy).name} (zdroj: ${r.source})`);
    $('#btTradesCount').textContent = `${r.metrics.trades} obchodov`;
    $('#btTrades').innerHTML = `<table><tr><th>Vstup</th><th>Smer</th><th>Vstup $</th><th>Výstup $</th><th>Barov</th><th>P/L</th></tr>${[...r.trades].reverse().map((t) =>
      `<tr><td>${t.entry_time.slice(0, 16).replace('T', ' ')}</td><td><span class="pill ${t.side[0]}">${t.side}</span></td><td>${fmtNum(t.entry_price)}</td><td>${t.open ? 'otvorený' : fmtNum(t.exit_price)}</td><td>${t.bars}</td><td class="${cls(t.pnl_pct)}">${fmtPct(t.pnl_pct, 2)}</td></tr>`).join('')}</table>`;
    $('#btAi').textContent = 'Kliknite na „Analyzovať“ pre zhodnotenie od Clauda.'; $('#btAi').classList.add('muted');
  });
}
async function runWf() {
  await busy($('#btWf'), async () => {
    const p = btPayload();
    const daily = p.interval === '1d';
    const r = await api('/api/walkforward', { ...p, train_bars: daily ? 756 : 2000, test_bars: daily ? 252 : 500 });
    renderEquity(r, `Walk-forward (iba out-of-sample) – ${r.strategy}`);
    $('#wfCard').hidden = false;
    $('#wfTable').innerHTML = `<table><tr><th>Test od</th><th>Test do</th><th>Zvolené parametre</th><th>Sharpe tréning</th><th>Sharpe test</th><th>Výnos test</th></tr>${r.windows.map((w) =>
      `<tr><td>${w.test_start.slice(0, 10)}</td><td>${w.test_end.slice(0, 10)}</td><td>${esc(JSON.stringify(w.params))}</td><td>${fmtNum(w.train_score)}</td><td>${fmtNum(w.test_sharpe)}</td><td class="${cls(w.test_return)}">${fmtPct(w.test_return)}</td></tr>`).join('')}</table>`;
  });
}

// ---------------------------------------------------------------- paper
function ppPayload() {
  return { ...sym(), broker: $('#ppBroker').value, strategy: $('#ppStrategy').value, mode: $('#ppMode').value, poll_seconds: +$('#ppPoll').value,
    initial_capital: +$('#ppCapital').value, max_leverage: +$('#ppLev').value, vol_target: +$('#ppVol').value / 100, long_only: $('#ppLong').checked };
}
function renderPaper(st) {
  const a = st.account, cfg = st.config;
  $('#ppDot').classList.toggle('on', st.running);
  $('#ppState').textContent = st.running ? `Beží · ${cfg.strategy} · ${cfg.symbol} ${cfg.interval} · ${cfg.broker === 'local' ? cfg.mode : 'RoboForex demo'}` : 'Zastavený';
  if (st.broker) $('#brInfo').innerHTML = brokerHtml(st.broker);
  if (!state.ppInit) {
    state.ppInit = true;
    $('#ppBroker').value = cfg.broker || 'local'; brokerUi();
    $('#ppStrategy').value = cfg.strategy; $('#ppMode').value = cfg.mode; $('#ppPoll').value = cfg.poll_seconds;
    $('#ppCapital').value = cfg.initial_capital; $('#ppLev').value = cfg.max_leverage; $('#ppVol').value = cfg.vol_target * 100; $('#ppLong').checked = cfg.long_only;
  }
  kpis('#ppKpis', [
    ['Hodnota účtu', fmtNum(a.equity) + ' $', st.broker ? `RoboForex demo · ${esc(st.broker.symbol)}` : `štart ${fmtNum(cfg.initial_capital, 0)} $`],
    ['Výnos', fmtPct(a.return_pct, 2), '', cls(a.return_pct)],
    ['Pozícia', `${fmtNum(a.units, 3)} oz`, a.units ? `priem. cena ${fmtNum(a.avg_price)}` : 'bez pozície', cls(a.units)],
    ['Nerealizovaný P/L', fmtNum(a.unrealized_pnl) + ' $', '', cls(a.unrealized_pnl)],
    ['Realizovaný P/L', fmtNum(a.realized_pnl) + ' $', `poplatky ${fmtNum(a.fees_paid)} $`, cls(a.realized_pnl)],
    ['Posledná cena', fmtNum(a.last_price), `expozícia ${fmtPct(a.exposure, 0)}`],
  ]);
  const sg = st.last_signal || {};
  $('#ppSignal').textContent = sg.time ? `posledný signál: ${sg.source} → ${Number(sg.target).toFixed(2)}${sg.reasoning ? ' · ' + sg.reasoning : ''}` : '';
  const eh = st.equity_history || [];
  if (eh.length) {
    const c = state.charts.ppChart || mkChart('ppChart');
    if (!state.ppSeries) state.ppSeries = c.addAreaSeries({ lineColor: '#f5c451', topColor: '#f5c45140', bottomColor: '#f5c45100', lineWidth: 2 });
    const seen = new Set(); const pts = [];
    eh.forEach((p) => { const t = Math.floor(new Date(p.time).getTime() / 1000); if (!seen.has(t)) { seen.add(t); pts.push({ time: t, value: p.equity }); } });
    pts.sort((x, y) => x.time - y.time); state.ppSeries.setData(pts); fit(c);
  }
  $('#ppTrades').innerHTML = st.trades.length ? `<table><tr><th>Čas</th><th>Strana</th><th>oz</th><th>Cena</th><th>P/L</th><th>Dôvod</th></tr>${st.trades.map((t) =>
    `<tr><td>${t.time.slice(0, 16).replace('T', ' ')}</td><td><span class="pill ${t.side === 'BUY' ? 'L' : 'S'}">${t.side}</span></td><td>${t.units}</td><td>${fmtNum(t.price)}</td><td class="${cls(t.realized_pnl)}">${fmtNum(t.realized_pnl)}</td><td>${esc(t.reason)}</td></tr>`).join('')}</table>` : '<p class="muted">Zatiaľ žiadne obchody.</p>';
  $('#ppLog').innerHTML = st.log.map((l) => `<div class="${l.level}">${l.time.slice(11, 19)} ${esc(l.msg)}</div>`).join('');
}
async function loadPaper() {
  try { renderPaper(await api('/api/paper/status')); } catch (e) { toast(e.message, true); }
  clearTimeout(state.pollTimer);
  state.pollTimer = setTimeout(loadPaper, $('#paper').classList.contains('active') ? 3000 : 15000);
}

function brokerUi() {
  const b = $('#ppBroker').value;
  $('#brokerBox').hidden = b === 'local';
  $('#ppMode').disabled = b !== 'local';
  if (b !== 'local') { $('#ppMode').value = 'live'; $('#ppCapital').disabled = true; } else { $('#ppCapital').disabled = false; }
  $('#brFind').hidden = b !== 'rstockstrader';
}
function brokerHtml(d) {
  const a = d.account, p = d.position;
  return `<b class="pos">✓ Pripojené – DEMO účet ${esc(a.account_id)}</b> ${esc(a.name || '')}<br>
    Equity ${fmtNum(a.equity)} ${esc(a.currency)} · ${esc(d.symbol)} bid ${fmtNum(d.bid)} / ask ${fmtNum(d.ask)}<br>
    Pozícia ${fmtNum(p.volume, 2)} (= ${fmtNum(p.units_oz, 2)} oz)${p.volume ? ` @ ${fmtNum(p.avg_price)}, P/L ${fmtNum(p.unrealized_pnl)}` : ''}`;
}

// ---------------------------------------------------------------- claude
function addMsg(role, text) {
  const d = document.createElement('div'); d.className = 'msg ' + role; d.textContent = text;
  $('#chatLog').appendChild(d); $('#chatLog').scrollTop = 1e9; return d;
}
async function sendChat(text) {
  if (!text.trim()) return;
  state.chat.push({ role: 'user', content: text }); addMsg('user', text);
  const wait = addMsg('assistant loading', 'Claude premýšľa…');
  try {
    const r = await api('/api/claude/chat', { messages: state.chat, include_context: $('#clCtx').checked, ...sym() });
    wait.remove(); state.chat.push({ role: 'assistant', content: r.text }); addMsg('assistant', r.text);
  } catch (e) { wait.remove(); state.chat.pop(); addMsg('assistant', '⚠️ ' + e.message); }
}

// ---------------------------------------------------------------- bind
function bind() {
  $('#btStrategy').onchange = renderParams;
  $('#btRun').onclick = runBacktest; $('#btWf').onclick = runWf; $('#btnCompare').onclick = compare;
  $('#btAnalyze').onclick = () => busy($('#btAnalyze'), async () => {
    if (!state.bt) throw new Error('Najprv spustite backtest.');
    $('#btAi').textContent = 'Claude analyzuje…';
    const r = await api('/api/claude/analyze', {});
    $('#btAi').textContent = r.text; $('#btAi').classList.remove('muted');
  });
  $('#ppSave').onclick = () => busy($('#ppSave'), async () => { renderPaper(await api('/api/paper/config', ppPayload())); toast('Nastavenia uložené'); });
  $('#ppStart').onclick = () => busy($('#ppStart'), async () => { await api('/api/paper/config', ppPayload()); renderPaper(await api('/api/paper/start', {})); toast('Bot spustený (demo)'); });
  $('#ppStop').onclick = () => busy($('#ppStop'), async () => renderPaper(await api('/api/paper/stop', {})));
  $('#ppStep').onclick = () => busy($('#ppStep'), async () => { await api('/api/paper/step', {}); loadPaper(); });
  $('#ppReset').onclick = () => busy($('#ppReset'), async () => { if (!confirm('Resetovať demo účet? Všetky demo obchody sa vymažú.')) return; state.ppSeries = null; mkChart('ppChart'); renderPaper(await api('/api/paper/reset', ppPayload())); });
  $('#ppBroker').onchange = brokerUi;
  $('#setForm').onsubmit = saveSettings;
  $('#brTest').onclick = () => busy($('#brTest'), async () => {
    $('#brInfo').textContent = 'Pripájam sa…';
    try { $('#brInfo').innerHTML = brokerHtml(await api('/api/broker/test', { broker: $('#ppBroker').value })); }
    catch (e) { $('#brInfo').innerHTML = `<span class="neg">${esc(e.message)}</span>`; throw e; }
  });
  $('#brFind').onclick = () => busy($('#brFind'), async () => {
    const r = await api('/api/broker/instruments', { broker: $('#ppBroker').value, query: 'XAU' });
    $('#brInfo').innerHTML = r.items.length ? 'Nájdené (nastavte <code>RSTOCKSTRADER_TICKER</code>):<br>' + r.items.map((i) => `<code>${esc(i.ticker)}</code> ${esc(i.description)} · kontrakt ${i.contract_size} · min ${i.min_volume}`).join('<br>') : 'Nič sa nenašlo pre „XAU“.';
  });
  $('#brClose').onclick = () => busy($('#brClose'), async () => {
    if (!confirm('Zatvoriť všetky pozície bota v zlate na RoboForex DEMO účte?')) return;
    const r = await api('/api/broker/close_all', { broker: $('#ppBroker').value });
    toast(`Zatvorené: ${r.closed.length}`); loadPaper();
  });
  $('#clSignal').onclick = () => busy($('#clSignal'), async () => {
    $('#clSignalOut').textContent = 'Claude analyzuje trh…';
    const s = await api('/api/claude/signal', sym());
    $('#clSignalOut').innerHTML = `<span class="pill ${s.action[0] === 'L' ? 'L' : s.action[0] === 'S' ? 'S' : 'F'}">${s.action}</span> istota ${fmtPct(s.confidence, 0)}<br>${esc(s.reasoning)}`;
  });
  document.querySelectorAll('.chip').forEach((c) => c.onclick = () => { showTab('claude'); sendChat(c.textContent); });
  $('#chatForm').onsubmit = (e) => { e.preventDefault(); const t = $('#chatInput').value; $('#chatInput').value = ''; sendChat(t); };
  $('#chatInput').onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#chatForm').requestSubmit(); } };
}

init().catch((e) => toast('Chyba pri štarte: ' + e.message, true));
