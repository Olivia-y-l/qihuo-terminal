(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const state = {
    meta: null,
    symbol: 'IM0',
    analysis: null,
    news: [],
    calendar: [],
    charts: {},
    reqToken: 0,
    pending: 0,
    autoTimer: null,
    toastTimer: null,
    alertData: null,
    alerts: [],
    readAlertId: Number(localStorage.getItem('qihuo.readAlertId') || 0),
    unread: 0,
    alertUnreadCount: 0,
    horizon: Number(localStorage.getItem('qihuo.horizon') || 3),
    es: null,
  };

  const els = {};

  function scrollToHash() {
    if (!location.hash) return;
    const target = document.querySelector(location.hash);
    if (!target) return;
    const top = Math.max(0, target.getBoundingClientRect().top + window.scrollY - 100);
    const prev = document.documentElement.style.scrollBehavior;
    document.documentElement.style.scrollBehavior = 'auto';
    document.scrollingElement.scrollTop = top;
    document.documentElement.style.scrollBehavior = prev;
    window.dispatchEvent(new Event('scroll'));
  }

  /* ---------------- utils ---------------- */
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function fmt(v, d = 2) {
    if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '—';
    return Number(v).toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function signed(v, d = 2, suffix = '') {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    const n = Number(v);
    return (n > 0 ? '+' : '') + n.toFixed(d) + suffix;
  }

  function pct(v) { return signed(v, 2, '%'); }

  function dirClass(v) {
    const n = Number(v);
    return n > 0 ? 'up' : (n < 0 ? 'down' : 'flat');
  }

  function verdictClass(score) {
    if (Number(score) > 0.05) return 'is-up';
    if (Number(score) < -0.05) return '';
    return 'is-flat';
  }

  function stars(n) {
    const k = Math.max(0, Math.min(5, Number(n) || 0));
    return `<span class="stars">${'★'.repeat(k)}</span><span class="stars empty">${'☆'.repeat(5 - k)}</span>`;
  }

  function newsTitle(content) {
    const m = String(content || '').match(/^【([^】]{2,80})】\s*([\s\S]*)$/);
    return m ? { title: m[1], body: m[2] } : { title: '', body: String(content || '') };
  }

  const NEWS_ASSETS = [
    '科创板ETF', '沪深300', '中证500', '中证1000', '上证50', '科创板', '创业板',
    '铁矿石', '螺纹钢', '焦煤', '焦炭', '豆粕', '白糖', '棉花', '原油', '黄金',
    '白银', '沪铜', '沪铝', '沪锌', '沪镍', '国债', '股指', 'ETF', 'A股', '港股',
    '美股', '美元', '人民币', '铜', '铝', '锌', '镍',
  ];
  const NEWS_MACRO = ['美联储', '央行', 'OPEC', 'EIA', '非农', 'CPI', 'PPI', 'PMI', 'GDP'];
  const NEWS_UP = ['上涨', '突破', '反弹', '利多', '增持', '放量', '创新高'];
  const NEWS_DOWN = ['下跌', '回落', '利空', '减持', '缩量', '创新低'];
  const NEWS_TERMS = new Map();
  [
    ['kw-asset', NEWS_ASSETS],
    ['kw-macro', NEWS_MACRO],
    ['kw-up', NEWS_UP],
    ['kw-down', NEWS_DOWN],
  ].forEach(([cls, words]) => words.forEach((w) => NEWS_TERMS.set(w, cls)));
  const NEWS_TERM_PATTERN = [...NEWS_TERMS.keys()].sort((a, b) => b.length - a.length).join('|');
  const NEWS_NUMBER_PATTERN = String.raw`[+-]?\d+(?:\.\d+)?(?:个百分点|亿元|亿份|万吨|万桶|美元|%|点)`;
  const NEWS_HIGHLIGHT_RE = new RegExp(`(${NEWS_TERM_PATTERN}|${NEWS_NUMBER_PATTERN})`, 'g');

  function highlightNews(text, seen = new Set()) {
    // Escape first, then make a single pass so a number inside "沪深300"
    // cannot create nested highlight tags.  Each term/value is highlighted
    // once per item; repeating it would turn the feed into a highlighter.
    const out = esc(String(text || ''));
    return out.replace(NEWS_HIGHLIGHT_RE, (match) => {
      if (seen.has(match)) return match;
      seen.add(match);
      const cls = NEWS_TERMS.get(match);
      if (!cls) return `<span class="kw kw-num">${match}</span>`;
      const tag = cls === 'kw-asset' ? 'mark' : 'span';
      return `<${tag} class="kw ${cls}">${match}</${tag}>`;
    });
  }

  function setLoading(on) {
    state.pending = Math.max(0, state.pending + (on ? 1 : -1));
    els.loadbar.classList.toggle('active', state.pending > 0);
  }

  async function api(path, options = {}) {
    const silent = !!options.silent;
    const fetchOptions = { ...options };
    delete fetchOptions.silent;
    if (!silent) setLoading(true);
    try {
      const res = await fetch(path, {
        headers: { 'Content-Type': 'application/json' },
        ...fetchOptions,
      });
      let data = null;
      try { data = await res.json(); } catch (e) { data = null; }
      if (!res.ok) throw new Error((data && (data.detail || data.error)) || `请求失败 (${res.status})`);
      return data;
    } finally {
      if (!silent) setLoading(false);
    }
  }

  function toast(message) {
    els.toast.textContent = message;
    els.toast.classList.add('show');
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => els.toast.classList.remove('show'), 4200);
  }

  function hasLLM() {
    return !!(state.meta && state.meta.llm_ready);
  }

  function setMode(mode) {
    if (!els.llmMode) return;
    const isLLM = mode === 'llm' || (mode === undefined && hasLLM());
    els.llmMode.classList.toggle('llm', isLLM);
    els.llmMode.innerHTML = `<i></i>${isLLM ? '大模型判读' : '规则模式'}`;
  }

  /* ---------------- boot ---------------- */
  document.addEventListener('DOMContentLoaded', init);

  async function init() {
    els.loadbar = $('#loadbar');
    els.clock = $('#clock');
    els.marketState = $('#marketState');
    els.symbolSelect = $('#symbolSelect');
    els.quoteLine = $('#quoteLine');
    els.tape = $('#tape');
    els.tapeStamp = $('#tapeStamp');
    els.verdictPanel = $('#verdictPanel');
    els.vLabel = $('#vLabel');
    els.vConf = $('#vConf');
    els.vConfBar = $('#vConfBar');
    els.vCalib = $('#vCalib');
    els.vStats = $('#vStats');
    els.vNote = $('#vNote');
    els.factorRows = $('#factorRows');
    els.scoreHint = $('#scoreHint');
    els.klineHint = $('#klineHint');
    els.reasoningList = $('#reasoningList');
    els.warnings = $('#warnings');
    els.newsList = $('#newsList');
    els.newsStamp = $('#newsStamp');
    els.newsSource = $('#newsSource');
    els.btnNewsMore = $('#btnNewsMore');
    els.calendarTable = $('#calendarTable');
    els.calendarNote = $('#calendarNote');
    els.toast = $('#toast');
    els.retailInput = $('#retailInput');
    els.noteInput = $('#noteInput');
    els.llmMode = $('#llmMode');
    els.autoRefresh = $('#autoRefresh');
    els.alertBadge = $('#alertBadge');
    els.alertsBody = $('#alertsBody');
    els.notifyState = $('#notifyState');

    bindEvents();
    startClock();

    try {
      const meta = await api('/api/meta');
      state.meta = meta;
      setMode();
      renderMarket(meta.market_status);
      renderSymbolSelect(meta.instruments);

      const hash = location.hash.replace('#', '');
      const saved = localStorage.getItem('qihuo.symbol');
      const valid = meta.instruments.map((i) => i.code);
      state.symbol = [hash, saved].find((c) => valid.includes(c)) || 'IM0';
      els.symbolSelect.value = state.symbol;
      loadSavedInputs();
      const validHorizons = [1, 3, 5, 10, 20];
      if (!validHorizons.includes(state.horizon)) state.horizon = 3;
      const hs = $('#horizonSelect');
      if (hs) hs.value = String(state.horizon || 3);

      await Promise.all([
        loadAnalysis(),
        loadTape(),
        loadETF(),
        loadNews(),
        loadCalendar(),
        loadPaper(),
      ]);
      loadAlertHistory();
      connectAlerts();
      updateNotifyState();
      setTimeout(scrollToHash, 300);
      setInterval(() => { if (!document.hidden) loadETF(); }, 30000);
      setInterval(() => { if (!document.hidden) loadTape(true); }, 10000);
      document.addEventListener('visibilitychange', () => {
        if (!document.hidden) loadTape(true);
      });
    } catch (err) {
      toast(`初始化失败：${err.message}`);
      els.quoteLine.innerHTML = `<span class="q-meta">无法连接后端，请确认服务已启动</span>`;
    }
  }

  /* ---------------- clock & status ---------------- */
  function startClock() {
    const tick = () => {
      const d = new Date();
      els.clock.textContent = d.toTimeString().slice(0, 8);
      const st = marketStatus();
      renderMarket(st.label);
    };
    tick();
    setInterval(tick, 1000);
  }

  function marketStatus() {
    const d = new Date();
    const wd = d.getDay();
    const mins = d.getHours() * 60 + d.getMinutes();
    if (wd === 0 || wd === 6) return { label: '休市', closed: true, closing: false };
    const sessions = [
      { start: 9 * 60, end: 11 * 60 + 30, name: '' },
      { start: 13 * 60 + 30, end: 15 * 60, name: '' },
      { start: 21 * 60, end: 23 * 60, name: '夜盘 ' },
    ];
    for (const s of sessions) {
      if (mins >= s.start && mins < s.end) {
        const left = s.end - mins;
        return {
          label: `交易中 · ${s.name}距收盘 ${left} 分`,
          closed: false,
          closing: left <= 5,
        };
      }
    }
    if (mins >= 11 * 60 + 30 && mins < 13 * 60 + 30) {
      return { label: '午间休市', closed: true, closing: false };
    }
    return { label: '已收盘', closed: true, closing: false };
  }

  function renderMarket() {
    const st = marketStatus();
    els.marketState.classList.toggle('closed', st.closed);
    els.marketState.classList.toggle('closing', !!st.closing);
    els.marketState.innerHTML = `<i class="dot"></i><span>${esc(st.label)}</span>`;
  }

  /* ---------------- symbol ---------------- */
  function renderSymbolSelect(instruments) {
    const groups = {};
    instruments.forEach((i) => {
      (groups[i.sector] = groups[i.sector] || []).push(i);
    });
    const order = ['股指', '能化', '黑色', '有色', '贵金属', '农产品'];
    let html = '';
    order.forEach((sector) => {
      if (!groups[sector]) return;
      html += `<optgroup label="${esc(sector)}">`;
      groups[sector].forEach((i) => {
        html += `<option value="${i.code}">${esc(i.name)} · ${esc(i.short)} · ${esc(i.exchange)}</option>`;
      });
      html += `</optgroup>`;
    });
    els.symbolSelect.innerHTML = html;
  }

  function loadSavedInputs() {
    els.retailInput.value = localStorage.getItem(`qihuo.retail.${state.symbol}`) || '';
    els.noteInput.value = localStorage.getItem(`qihuo.note.${state.symbol}`) || '';
  }

  function saveInputs() {
    localStorage.setItem(`qihuo.retail.${state.symbol}`, els.retailInput.value.trim());
    localStorage.setItem(`qihuo.note.${state.symbol}`, els.noteInput.value.trim());
  }

  function switchSymbol(code) {
    if (!code || code === state.symbol) return;
    state.symbol = code;
    localStorage.setItem('qihuo.symbol', code);
    history.replaceState(null, '', `#${code}`);
    els.symbolSelect.value = code;
    $('#alertCard').classList.remove('show');
    loadSavedInputs();
    loadTape();
    loadAnalysis();
  }

  /* ---------------- analysis ---------------- */
  async function loadAnalysis(silent = false) {
    const symbol = state.symbol;
    const token = ++state.reqToken;
    const params = new URLSearchParams({ symbol });
    params.set('horizon', String(state.horizon || 3));
    const retail = els.retailInput.value.trim();
    const note = els.noteInput.value.trim();
    if (retail) params.set('retail', retail);
    if (note) params.set('note', note);
    try {
      const a = await api(`/api/analysis?${params.toString()}`);
      if (token !== state.reqToken) return;
      state.analysis = a;
      renderAnalysis(a);
      setMode(a.llm_mode);
    } catch (err) {
      if (!silent) toast(`分析失败：${err.message}`);
    }
  }

  function renderAnalysis(a) {
    const q = a.quote;
    const inst = a.instrument;

    document.title = `${inst.short} ${fmt(q.last)} ${pct(q.change_pct)} · 期货研判终端`;

    els.quoteLine.innerHTML = `
      <span class="q-name">${esc(inst.name)}</span>
      <span class="q-last num">${fmt(q.last)}</span>
      <span class="q-pct num ${dirClass(q.change_pct)}">${pct(q.change_pct)}</span>
      <span class="q-meta">持仓 ${fmt(q.open_interest, 0)} · 成交 ${fmt(q.volume, 0)} · 截至 ${esc(a.asof)}</span>
    `;

    const score = a.composite.score;
    els.verdictPanel.className = `panel verdict ${verdictClass(score)}`;
    els.vLabel.textContent = a.composite.label;
    const strength = a.composite.signal_strength ?? a.composite.confidence;
    els.vConf.textContent = strength;
    els.vConfBar.style.width = `${Math.max(4, strength)}%`;
    const cal = a.calibration;
    if (cal) {
      els.vCalib.innerHTML = `历史同档${esc(cal.direction || '')} ${cal.horizon} 日胜率 <strong>${fmt(cal.hit_rate, 1)}%</strong> · n=${cal.n} · 95%CI ${fmt(cal.ci_low, 0)}–${fmt(cal.ci_high, 0)}% · 基准 ${fmt(cal.base_rate, 1)}%`;
    } else {
      els.vCalib.textContent = '历史同档胜率 —（中性信号或样本不足）';
    }

    const s1 = a.projection.stage1;
    const s2 = a.projection.stage2;
    els.vStats.innerHTML = `
      <div class="vstat">
        <label>现价 / LAST</label>
        <b>${fmt(q.last)}</b>
        <span class="${dirClass(q.change_pct)}">${pct(q.change_pct)} · 昨结 ${fmt(q.prev_settle)}</span>
      </div>
      <div class="vstat">
        <label>T+1 ~ T+3 区间</label>
        <b class="small">${fmt(s1.low)} ~ ${fmt(s1.high)}</b>
        <span>中枢 ${fmt(s1.pivot)} · ${esc(s1.note)}</span>
      </div>
      <div class="vstat">
        <label>T+4 ~ T+20 概率带</label>
        <b class="small">压 ${fmt(s2.pressure)}<br>撑 ${fmt(s2.support)}</b>
        <span>70% 通道 · T+20</span>
      </div>
      <div class="vstat">
        <label>波动 / 跳空 P90</label>
        <b>${fmt(a.volatility.sigma_daily * 100, 2)}% <em>/ ${fmt(a.volatility.gap_p90 * 100, 2)}%</em></b>
        <span>${esc(a.volatility.state)} · 自由度 ${fmt(a.volatility.df, 1)}</span>
      </div>
    `;
    els.vNote.innerHTML = `${esc(a.verdict)} <span style="color:#6f7e8f">· 数据截至 ${esc(a.asof)} · 统计推断，不构成投资建议</span>`;
    els.scoreHint.textContent = `合计 ${signed(score)} / ±3.00 · 缺失 ${a.composite.missing} 项`;

    renderFactors(a);
    renderCharts(a);
    renderProjectionTable(a);
    renderReasoning(a);
    renderBacktest(a);
    els.klineHint.textContent = `截至 ${a.asof} · 持仓 ${fmt(q.open_interest, 0)} 手`;
  }

  function factorRow(en, name, contrib, detail, barHtml, scoreHtml) {
    return `
      <div class="factor-row">
        <div class="factor-name"><b>${name}</b><span>${en}</span></div>
        <div class="factor-detail">${detail}</div>
        ${barHtml}
        <div class="factor-score ${dirClass(contrib)}">${scoreHtml}</div>
      </div>`;
  }

  function bar(contrib, max = 1) {
    const c = Number(contrib) || 0;
    const w = Math.min(50, Math.abs(c) / max * 50);
    return `<div class="factor-bar"><i class="${c >= 0 ? 'pos' : 'neg'}" style="width:${w}%"></i></div>`;
  }

  function renderFactors(a) {
    const t = a.technical;
    const p = a.position;
    const s = a.sentiment;
    const x = a.extra;
    const v = a.volatility;

    const sentDetail = s.status === 'ok'
      ? `多空比 <em>${fmt(s.ratio)}</em> · ${esc(s.crowd)} · 原始 ${signed(s.raw)} · 衰减至 ${fmt((s.factor || 0) * 100, 0)}%`
      : `未接入公开多空比 · 可在上方手填 · 本项按 0 分处理`;
    const extraDetail = x.status === 'ok'
      ? `命中：${esc(x.hits.join('、'))}`
      : (x.status === 'unrecognized' ? '未识别到可量化关键词，仅作人工参考' : '未填写盘中见闻');

    const volBar = `<div class="factor-bar"><i class="vol" style="width:${Math.min(100, (v.sigma_daily / 0.05) * 100)}%"></i></div>`;
    const volPct = (v.sigma_daily * 100).toFixed(2);

    els.factorRows.innerHTML = [
      factorRow('TECHNICAL', '技术面', t.contrib,
        `MA5 ${fmt(t.ma5)} · MA20 ${fmt(t.ma20)} · MA60 ${fmt(t.ma60)} · ${esc(t.reasons.join(' / '))}`,
        bar(t.contrib), signed(t.contrib)),
      factorRow('ORDER FLOW', '量仓资金', p.contrib,
        `${esc(p.desc)} · 持仓 ${fmt(p.oi, 0)} (${p.oi_chg >= 0 ? '+' : ''}${fmt(p.oi_chg, 0)}) · 量能 ${fmt(p.vol_ratio)}×`,
        bar(p.contrib), signed(p.contrib)),
      factorRow('RETAIL', '散户情绪', s.contrib, sentDetail, bar(s.contrib), signed(s.contrib)),
      factorRow('EXTRA', '附加因素', x.contrib, extraDetail, bar(x.contrib), signed(x.contrib)),
      factorRow('VOLATILITY', '波动率', null,
        `日波动 ${volPct}% · 5日 ${fmt(v.sigma_5d * 100, 2)}% · 跳空P90 ${fmt(v.gap_p90 * 100, 2)}% · ${esc(v.state)}`,
        volBar, `<span class="flat">${volPct}%</span><small>不计分</small>`),
    ].join('');
  }

  /* ---------------- charts ---------------- */
  function chart(id) {
    if (!state.charts[id]) {
      state.charts[id] = echarts.init(document.getElementById(id), null, { renderer: 'canvas' });
    }
    return state.charts[id];
  }

  const AXIS = {
    axisLine: { lineStyle: { color: '#1a2430' } },
    axisTick: { show: false },
    axisLabel: { color: '#7e8d9f', fontSize: 10 },
    splitLine: { lineStyle: { color: '#111922' } },
  };

  function renderCharts(a) {
    renderKline(a);
    renderProjection(a);
    renderCone(a);
  }

  function renderKline(a) {
    const rows = a.kline;
    const dates = rows.map((r) => r.d.slice(5));
    const ohlc = rows.map((r) => [r.o, r.c, r.l, r.h]);
    const vols = rows.map((r) => ({
      value: r.v,
      itemStyle: { color: r.c >= r.o ? 'rgba(225,91,91,.45)' : 'rgba(47,174,125,.45)' },
    }));
    const ma = (key) => rows.map((r) => r[key]);
    const option = {
      animation: false,
      backgroundColor: 'transparent',
      textStyle: { fontFamily: 'Segoe UI, Microsoft YaHei, sans-serif' },
      grid: [
        { left: 14, right: 58, top: 20, height: '60%' },
        { left: 14, right: 58, top: '75%', height: '16%' },
      ],
      axisPointer: { link: [{ xAxisIndex: 'all' }], label: { backgroundColor: '#1a2430' } },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', crossStyle: { color: '#2b3846' } },
        backgroundColor: '#0c1219',
        borderColor: '#2a3542',
        textStyle: { color: '#d6dfe9', fontSize: 11 },
        formatter: (params) => {
          const i = params[0].dataIndex;
          const r = rows[i];
          if (!r) return '';
          const up = r.c >= r.o;
          return `<div style="line-height:1.7">
            <div style="color:#6b7a8c">${esc(r.d)}</div>
            <div>开 ${fmt(r.o)}　高 ${fmt(r.h)}</div>
            <div>低 ${fmt(r.l)}　收 <span style="color:${up ? '#e15b5b' : '#2fae7d'}">${fmt(r.c)}</span></div>
            <div style="color:#93a2b4">量 ${fmt(r.v, 0)}　持仓 ${fmt(r.p, 0)}</div>
            <div style="color:#6b7a8c">MA5 ${r.ma5 == null ? '—' : fmt(r.ma5)}　MA20 ${r.ma20 == null ? '—' : fmt(r.ma20)}</div>
          </div>`;
        },
      },
      legend: {
        top: 0, right: 54, itemWidth: 10, itemHeight: 2,
        textStyle: { color: '#5d6b7b', fontSize: 9 },
        data: ['MA5', 'MA20', 'MA60'],
      },
      xAxis: [
        { type: 'category', data: dates, gridIndex: 0, boundaryGap: true, ...AXIS, axisLabel: { show: false }, splitLine: { show: false } },
        { type: 'category', data: dates, gridIndex: 1, boundaryGap: true, ...AXIS, axisLabel: { show: true, color: '#4b5867', fontSize: 8.5 }, splitLine: { show: false } },
      ],
      yAxis: [
        { scale: true, position: 'right', ...AXIS, axisLabel: { color: '#7e8d9f', fontSize: 10 }, splitNumber: 4 },
        { scale: true, gridIndex: 1, position: 'right', ...AXIS, axisLabel: { show: false }, splitLine: { show: false } },
      ],
      series: [
        {
          name: 'K', type: 'candlestick', data: ohlc,
          itemStyle: { color: '#e15b5b', color0: '#2fae7d', borderColor: '#e15b5b', borderColor0: '#2fae7d' },
          barMaxWidth: 7,
        },
        { name: 'MA5', type: 'line', data: ma('ma5'), symbol: 'none', smooth: false, lineStyle: { width: 1, color: '#d7a44f' } },
        { name: 'MA20', type: 'line', data: ma('ma20'), symbol: 'none', smooth: false, lineStyle: { width: 1, color: '#6d93c4' } },
        { name: 'MA60', type: 'line', data: ma('ma60'), symbol: 'none', smooth: false, lineStyle: { width: 1, color: '#7f9d92' } },
        {
          name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: vols,
          itemStyle: { color: 'rgba(225,91,91,.45)' }, barMaxWidth: 6,
        },
      ],
    };
    chart('klineChart').setOption(option, true);
  }

  function renderProjection(a) {
    const days = a.projection.days;
    const last = a.quote.last;
    const data = days.map((d) => [d.open, d.close, d.low, d.high]);
    const option = {
      animation: false,
      backgroundColor: 'transparent',
      textStyle: { fontFamily: 'Segoe UI, Microsoft YaHei, sans-serif' },
      grid: { left: 14, right: 62, top: 22, bottom: 26 },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: '#0c1219', borderColor: '#2a3542',
        textStyle: { color: '#d6dfe9', fontSize: 11 },
        formatter: (params) => {
          const i = params[0].dataIndex;
          const d = days[i];
          return `<div style="line-height:1.7">
            <div style="color:#6b7a8c">${esc(d.label)}</div>
            <div>开 ${fmt(d.open)}　收 ${fmt(d.close)} <span style="color:${d.pct >= 0 ? '#e15b5b' : '#2fae7d'}">${pct(d.pct)}</span></div>
            <div>高 ${fmt(d.high)}　低 ${fmt(d.low)}</div>
          </div>`;
        },
      },
      xAxis: { type: 'category', data: days.map((d) => d.label), ...AXIS, splitLine: { show: false } },
      yAxis: { scale: true, position: 'right', ...AXIS, splitNumber: 4 },
      series: [{
        type: 'candlestick',
        data,
        itemStyle: { color: '#e15b5b', color0: '#2fae7d', borderColor: '#e15b5b', borderColor0: '#2fae7d' },
        barMaxWidth: 22,
        label: {
          show: true, position: 'top', distance: 5, fontSize: 9, color: '#93a2b4',
          formatter: (p) => {
            const v = Array.isArray(p.value) ? p.value[1] : (p.data && p.data[1]);
            return fmt(v);
          },
        },
        markLine: {
          symbol: 'none', silent: true,
          lineStyle: { type: 'dashed', color: '#3d587a', width: 1 },
          label: { formatter: `现价 ${fmt(last)}`, color: '#6d93c4', fontSize: 9, position: 'insideStartTop' },
          data: [{ yAxis: last }],
        },
      }],
    };
    chart('projChart').setOption(option, true);
  }

  function renderProjectionTable(a) {
    const rows = a.projection.days.map((d) => `
      <tr>
        <td>${esc(d.label)}</td>
        <td>${fmt(d.open)}</td>
        <td>${fmt(d.high)}</td>
        <td>${fmt(d.low)}</td>
        <td>${fmt(d.close)}</td>
        <td class="${dirClass(d.pct)}">${pct(d.pct)}</td>
      </tr>`).join('');
    $('#projTable').innerHTML = `
      <thead><tr><th>交易日</th><th>开</th><th>高</th><th>低</th><th>收</th><th>涨跌</th></tr></thead>
      <tbody>${rows}</tbody>`;
  }

  function renderCone(a) {
    const c = a.cone;
    const p5 = c.p5, p95 = c.p95, p25 = c.p25, p75 = c.p75, med = c.median;
    const band90 = p95.map((v, i) => Math.max(0, v - p5[i]));
    const band70 = p75.map((v, i) => Math.max(0, v - p25[i]));
    const dist = a.distribution;

    const option = {
      animation: false,
      backgroundColor: 'transparent',
      textStyle: { fontFamily: 'Segoe UI, Microsoft YaHei, sans-serif' },
      grid: { left: 14, right: 66, top: 18, bottom: 26 },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: '#2b3846' } },
        backgroundColor: '#0c1219', borderColor: '#2a3542',
        textStyle: { color: '#d6dfe9', fontSize: 11 },
        formatter: (params) => {
          const i = params[0].dataIndex;
          return `<div style="line-height:1.7">
            <div style="color:#6b7a8c">${esc(c.days[i])}</div>
            <div>中位 ${fmt(med[i])}</div>
            <div style="color:#d7a44f">70% ${fmt(p25[i])} ~ ${fmt(p75[i])}</div>
            <div style="color:#e15b5b">90% ${fmt(p5[i])} ~ ${fmt(p95[i])}</div>
          </div>`;
        },
      },
      xAxis: { type: 'category', data: c.days, boundaryGap: false, ...AXIS, axisLabel: { ...AXIS.axisLabel, interval: 4 }, splitLine: { show: false } },
      yAxis: { scale: true, position: 'right', ...AXIS, splitNumber: 4 },
      series: [
        { name: 'P5fill', type: 'line', stack: 'b90', data: p5, symbol: 'none', lineStyle: { opacity: 0 }, areaStyle: { color: 'rgba(225,91,91,.055)' }, silent: true },
        { name: 'P95fill', type: 'line', stack: 'b90', data: band90, symbol: 'none', lineStyle: { opacity: 0 }, areaStyle: { color: 'rgba(225,91,91,.055)' }, silent: true },
        { name: 'P25fill', type: 'line', stack: 'b70', data: p25, symbol: 'none', lineStyle: { opacity: 0 }, areaStyle: { color: 'rgba(215,164,79,.10)' }, silent: true },
        { name: 'P75fill', type: 'line', stack: 'b70', data: band70, symbol: 'none', lineStyle: { opacity: 0 }, areaStyle: { color: 'rgba(215,164,79,.10)' }, silent: true },
        {
          name: 'P95', type: 'line', data: p95, symbol: 'none', silent: true,
          lineStyle: { color: 'rgba(225,91,91,.5)', width: 1 },
          endLabel: { show: true, color: '#a46060', fontSize: 9, formatter: (p) => `P95 ${fmt(p.value)}` },
        },
        {
          name: 'P5', type: 'line', data: p5, symbol: 'none', silent: true,
          lineStyle: { color: 'rgba(225,91,91,.5)', width: 1 },
          endLabel: { show: true, color: '#a46060', fontSize: 9, formatter: (p) => `P5 ${fmt(p.value)}` },
        },
        { name: 'P75', type: 'line', data: p75, symbol: 'none', silent: true, lineStyle: { color: 'rgba(215,164,79,.5)', width: 1 } },
        { name: 'P25', type: 'line', data: p25, symbol: 'none', silent: true, lineStyle: { color: 'rgba(215,164,79,.5)', width: 1 } },
        {
          name: '中位路径', type: 'line', data: med, symbol: 'none',
          lineStyle: { color: '#e6edf5', width: 1.2 },
          endLabel: { show: true, color: '#e6edf5', fontSize: 9, formatter: (p) => fmt(p.value) },
          markLine: {
            symbol: 'none', silent: true,
            lineStyle: { type: 'dashed', color: '#3d587a', width: 1 },
            label: { formatter: `现价 ${fmt(a.quote.last)}`, color: '#6d93c4', fontSize: 9, position: 'insideStartTop' },
            data: [{ yAxis: a.quote.last }],
          },
        },
      ],
    };
    chart('coneChart').setOption(option, true);

    const hint = $('.two-col .panel:nth-child(2) .panel-head .hint');
    if (hint) {
      hint.textContent = `P5 ${fmt(dist.p5)} · P50 ${fmt(dist.median20)} · P95 ${fmt(dist.p95)}`;
      hint.title = 'T+20 概率分布';
    }
  }

  /* ---------------- reasoning ---------------- */
  function renderReasoning(a) {
    els.reasoningList.innerHTML = a.reasoning.map((r) => `
      <li>
        <span class="idx">${String(r.n).padStart(2, '0')}</span>
        <div>
          <h3>${esc(r.title)}</h3>
          <p>${esc(r.text)}</p>
        </div>
      </li>`).join('');
    els.warnings.innerHTML = a.warnings.map((w) => `<p>${esc(w)}</p>`).join('');
    els.reasoningList.classList.remove('collapsed');
    $('#btnToggleReasoning').textContent = '收起';
  }

  function renderBacktest(a) {
    const box = $('#backtestBody');
    const b = a.backtest;
    if (!b) {
      box.innerHTML = '<div class="bt-empty">历史数据不足，暂时无法做滚动检验。</div>';
      return;
    }
    const pctOrDash = (v) => (v == null ? '—' : `${signed(v)}%`);
    const buckets = (b.buckets || []).map((x) => `
      <div class="bt-bucket">|分数| ${esc(x.range)}：命中
        <b>${x.hit_rate == null ? '—' : `${fmt(x.hit_rate, 1)}%`}</b>
        <span style="color:#7e8d9f">${x.ci_low == null ? '' : `（CI ${fmt(x.ci_low, 0)}–${fmt(x.ci_high, 0)}）`}</span>
        · 样本 <b>${x.n}</b>
        · 顺信号均值 <b class="${x.avg == null ? 'flat' : (x.avg > 0 ? 'up' : (x.avg < 0 ? 'down' : 'flat'))}">${pctOrDash(x.avg)}</b>
      </div>`).join('');

    box.innerHTML = `
      <div class="bt-stat">
        <label>${b.horizon} 日方向命中率</label>
        <b>${b.hit_rate == null ? '—' : `${fmt(b.hit_rate, 1)}%`}</b>
        <span>看多 ${b.long_hit_rate == null ? '—' : `${fmt(b.long_hit_rate, 1)}%`}（n=${b.long_n}）
          · 看空 ${b.short_hit_rate == null ? '—' : `${fmt(b.short_hit_rate, 1)}%`}（n=${b.short_n}）<br>
          基准上涨 ${fmt(b.base_up_rate, 1)}% / 下跌 ${fmt(b.base_down_rate, 1)}%</span>
      </div>
      <div class="bt-stat">
        <label>90% 区间覆盖率</label>
        <b>${fmt(b.coverage90, 1)}%</b>
        <span>名义值 90% · 越接近越可靠</span>
      </div>
      <div class="bt-stat">
        <label>70% 区间覆盖率</label>
        <b class="${b.coverage70 < 60 ? 'warn' : ''}">${fmt(b.coverage70, 1)}%</b>
        <span>名义值 70% · 低于 60% 说明带偏窄</span>
      </div>
      <div class="bt-stat">
        <label>看多 / 看空后 ${b.horizon} 日</label>
        <b class="small">${pctOrDash(b.avg_bull)} / ${pctOrDash(b.avg_bear)}</b>
        <span>样本内平均涨跌幅</span>
      </div>
      <div class="bt-buckets">${buckets}</div>
      <div class="bt-note">${esc(b.note)} 区间 ${esc(b.first_date)} ~ ${esc(b.last_date)}。
        看多命中 ${b.long_hit_rate == null ? '—' : `${fmt(b.long_hit_rate, 1)}%`} 对比基准上涨 ${fmt(b.base_up_rate, 1)}%，
        看空命中 ${b.short_hit_rate == null ? '—' : `${fmt(b.short_hit_rate, 1)}%`} 对比基准下跌 ${fmt(b.base_down_rate, 1)}%；
        两组都贴得近，说明当前样本没有明显方向优势。覆盖率低于名义值说明区间偏窄。
        ${b.small_sample ? ' 信号样本少于 20 次，统计意义有限。' : ''}</div>
    `;
    $('#backtestHint').textContent = `${b.horizon} 日 · ${b.samples} 个滚动样本`;
  }


  /* ---------------- cross-section backtest ---------------- */
  async function runBatch() {
    const btn = $('#btnBatchRun');
    const horizon = Number($('#batchHorizon').value) || 3;
    const cost = Number($('#batchCost').value);
    btn.disabled = true;
    btn.textContent = '运行中…';
    $('#batchSummary').innerHTML = '<div class="bt-empty">正在跑 8 个合约的样本外回测，约 5–10 秒…</div>';
    $('#batchTable').innerHTML = '';
    $('#batchEquityChart').style.display = 'none';
    $('#batchNote').textContent = '计算中…';
    try {
      const data = await api(`/api/backtest?horizon=${horizon}&cost_bps=${isFinite(cost) ? cost : 10}`);
      renderBatch(data);
    } catch (err) {
      $('#batchSummary').innerHTML = `<div class="bt-empty">回测失败：${esc(err.message)}</div>`;
      $('#batchNote').textContent = '';
    } finally {
      btn.disabled = false;
      btn.textContent = '运行';
    }
  }

  function renderBatch(d) {
    const tr = d.aggregate && d.aggregate.train;
    const te = d.aggregate && d.aggregate.test;
    if (!te) {
      $('#batchSummary').innerHTML = '<div class="bt-empty">样本不足，无法完成多合约回测。</div>';
      return;
    }
    const stat = (label, value, sub, cls = '') => `
      <div class="batch-stat">
        <label>${label}</label>
        <b class="${cls}">${value}</b>
        <span>${sub}</span>
      </div>`;
    $('#batchSummary').innerHTML = [
      stat('训练命中率', tr && tr.hit_rate != null ? `${fmt(tr.hit_rate, 1)}%` : '—',
        tr ? `n=${tr.n} · 95%CI ${fmt(tr.ci_low, 0)}–${fmt(tr.ci_high, 0)}%` : '样本不足'),
      stat('样本外命中率', te.hit_rate != null ? `${fmt(te.hit_rate, 1)}%` : '—',
        `n=${te.n} · 基准上/下 ${fmt(te.base_up_rate, 1)}/${fmt(te.base_down_rate, 1)}%`),
      stat('样本外净期望', te.net_avg != null ? `${signed(te.net_avg, 3)}%` : '—',
        `每笔；扣 ${fmt(d.params.cost_bps, 0)} bps · 毛 ${signed(te.gross_avg, 3)}%`,
        dirClass(te.net_avg)),
      stat('净胜率', te.net_win_rate != null ? `${fmt(te.net_win_rate, 1)}%` : '—',
        '扣成本后 >0 的比例'),
      stat('累计回撤', te.max_drawdown_pct != null ? `${fmt(te.max_drawdown_pct, 1)}%` : '—',
        `累计净收益回撤 · 90%覆盖 ${fmt(te.coverage90, 1)}%`),
    ].join('');

    const rows = (d.per_symbol || []).map((p) => {
      const t = p.test || {};
      const r = p.train || {};
      const err = p.error ? `<span class="flag">${esc(p.error)}</span>` : '';
      return `<tr>
        <td class="name">${esc(p.short)} · ${esc(p.name)}${err}</td>
        <td>${r.hit_rate == null ? '—' : `${fmt(r.hit_rate, 1)}%`}</td>
        <td>${t.hit_rate == null ? '—' : `${fmt(t.hit_rate, 1)}%`}</td>
        <td>${t.n == null ? '—' : t.n}</td>
        <td class="${dirClass(t.net_avg)}">${t.net_avg == null ? '—' : `${signed(t.net_avg, 3)}%`}</td>
        <td>${t.net_win_rate == null ? '—' : `${fmt(t.net_win_rate, 1)}%`}</td>
        <td>${t.max_drawdown_pct == null ? '—' : `${fmt(t.max_drawdown_pct, 1)}%`}</td>
        <td>${t.coverage90 == null ? '—' : `${fmt(t.coverage90, 1)}%`}</td>
      </tr>`;
    }).join('');
    $('#batchTable').innerHTML = `
      <thead><tr><th>合约</th><th>训练命中</th><th>样本外命中</th><th>样本外 n</th><th>净期望</th><th>净胜率</th><th>累计回撤</th><th>90%覆盖</th></tr></thead>
      <tbody>${rows}</tbody>`;

    const eq = (te.equity || []);
    if (eq.length > 1) {
      const el = $('#batchEquityChart');
      el.style.display = 'block';
      const ch = chart('batchEquityChart');
      ch.resize();
      ch.setOption({
        animation: false,
        backgroundColor: 'transparent',
        textStyle: { fontFamily: 'Segoe UI, Microsoft YaHei, sans-serif' },
        grid: { left: 14, right: 58, top: 18, bottom: 28 },
        tooltip: {
          trigger: 'axis', backgroundColor: '#0c1219', borderColor: '#2a3542',
          textStyle: { color: '#d6dfe9', fontSize: 11 },
          formatter: (ps) => {
            const p = ps[0];
            return `${esc(p.axisValue)}<br/>累计净收益 ${signed(p.value, 2)}%`;
          },
        },
        xAxis: {
          type: 'category', data: eq.map((x) => x.date), boundaryGap: false,
          axisLine: { lineStyle: { color: '#1a2430' } }, axisTick: { show: false },
          axisLabel: { color: '#7e8d9f', fontSize: 10, interval: Math.max(1, Math.ceil(eq.length / 6)) },
          splitLine: { show: false },
        },
        yAxis: {
          type: 'value', position: 'right', scale: true,
          axisLabel: { color: '#7e8d9f', fontSize: 10 },
          splitLine: { lineStyle: { color: '#111922' } },
        },
        series: [{
          type: 'line', data: eq.map((x) => x.cum_pct), symbol: 'none', smooth: false,
          lineStyle: { color: '#d7a44f', width: 1.2 },
          areaStyle: { color: 'rgba(215,164,79,.08)' },
          markLine: {
            symbol: 'none', silent: true,
            lineStyle: { type: 'dashed', color: '#3d587a', width: 1 },
            data: [{ yAxis: 0 }],
          },
        }],
      }, true);
    } else {
      $('#batchEquityChart').style.display = 'none';
    }

    const edge = (te.hit_rate != null && te.hit_rate > 52 && te.net_avg != null && te.net_avg > 0);
    $('#batchNote').textContent = `${d.note} 本次成本 ${fmt(d.params.cost_bps, 0)} bps；` +
      `样本外整体命中 ${te.hit_rate == null ? '—' : `${fmt(te.hit_rate, 1)}%`}，基准上涨 ${fmt(te.base_up_rate, 1)}% / 下跌 ${fmt(te.base_down_rate, 1)}%。` +
      (edge ? ' 样本外仍有正向净期望，但要看样本量和回撤，不能直接实盘。' : ' 样本外没有明显优势，别把它当稳定策略。');
  }


  /* ---------------- long-history research ---------------- */
  async function runResearch() {
    const btn = $('#btnResearchRun');
    const lookback = Number($('#researchLookback').value) || 60;
    const mode = $('#researchMode').value || 'xs_mom';
    const target = Number($('#researchTarget').value) || 10;
    const cost = Number($('#researchCost').value);
    btn.disabled = true;
    btn.textContent = '运行中…';
    $('#researchSummary').innerHTML = '<div class="bt-empty">正在加载 5–10 年历史并回测，约 3–10 秒…</div>';
    $('#researchYearly').innerHTML = '';
    $('#researchEquityChart').style.display = 'none';
    $('#researchNote').textContent = '计算中…';
    try {
      const data = await api(`/api/research?mode=${mode}&lookback=${lookback}&target_vol=${target}&cost_bps=${isFinite(cost) ? cost : 5}`);
      renderResearch(data);
      loadPaper();
    } catch (err) {
      $('#researchSummary').innerHTML = `<div class="bt-empty">策略回测失败：${esc(err.message)}</div>`;
      $('#researchNote').textContent = '';
    } finally {
      btn.disabled = false;
      btn.textContent = '运行';
    }
  }

  function renderResearch(d) {
    const a = d.metrics && d.metrics.all;
    const t = d.metrics && d.metrics.test;
    if (!a || !t) {
      $('#researchSummary').innerHTML = '<div class="bt-empty">有效数据不足，无法回测。</div>';
      return;
    }
    const stat = (label, value, sub, cls = '') => `
      <div class="batch-stat">
        <label>${label}</label>
        <b class="${cls}">${value}</b>
        <span>${sub}</span>
      </div>`;
    $('#researchSummary').innerHTML = [
      stat('全样本年化', `${fmt(a.ann_return_pct, 2)}%`, `波动 ${fmt(a.ann_vol_pct, 1)}% · ${a.days} 天`, dirClass(a.ann_return_pct)),
      stat('全样本 Sharpe', a.sharpe == null ? '—' : fmt(a.sharpe, 2), '年化收益 / 年化波动', dirClass(a.sharpe)),
      stat('最大回撤', `${fmt(a.max_drawdown_pct, 1)}%`, `Calmar ${a.calmar == null ? '—' : fmt(a.calmar, 2)}`),
      stat('样本外年化', `${fmt(t.ann_return_pct, 2)}%`, `后 ${fmt((1 - d.params.split) * 100, 0)}% · ${t.days} 天`, dirClass(t.ann_return_pct)),
      stat('样本外 Sharpe', t.sharpe == null ? '—' : fmt(t.sharpe, 2), `收益 ${fmt(t.total_return_pct, 1)}%`, dirClass(t.sharpe)),
      stat('平均杠杆 / 胜率', `${fmt(d.avg_exposure, 2)}×`, `日胜率 ${fmt(a.win_rate_pct, 1)}% · 换手 ${fmt(d.avg_turnover, 2)}`),
    ].join('');

    const latest = d.latest || {};
    const weights = Object.entries(latest.weights || {});
    const nameOf = (code) => {
      const inst = (state.meta && state.meta.instruments || []).find((x) => x.code === code);
      return inst ? inst.short : code;
    };
    const items = weights
      .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
      .map(([code, w]) => `<span class="latest-item ${w > 0 ? 'long' : 'short'}">
        ${esc(nameOf(code))} <b class="${w > 0 ? 'up' : 'down'}">${w > 0 ? '多' : '空'} ${fmt(Math.abs(w) * 100, 1)}%</b>
      </span>`).join('');
    const rcEntries = Object.entries(latest.risk_contrib || {}).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
    const maxRc = latest.max_risk_contrib;
    const riskWarn = (maxRc != null && maxRc >= 0.45 && rcEntries.length)
      ? `<span class="risk-warn">风险集中：${esc(nameOf(rcEntries[0][0]))} 占组合风险 ${fmt(maxRc * 100, 0)}%</span>`
      : '';
    const netExp = latest.net_exposure == null ? '' : ` · 净敞口 ${fmt(latest.net_exposure * 100, 0)}%`;
    $('#researchLatest').innerHTML = latest.date
      ? `<div class="latest-head">今日目标仓位 <b>${esc(latest.date)}</b><span>总名义 ${fmt((latest.gross || 0) * 100, 0)}%${netExp}</span></div>
         <div class="latest-items">${items || '<span class="latest-note">当前空仓</span>'}</div>
         <div class="latest-note">按收盘信号计算，下一交易日执行；名义权重，不构成投资建议。${riskWarn}</div>`
      : '';

    const eq = d.equity || [];
    if (eq.length > 1) {
      const el = $('#researchEquityChart');
      el.style.display = 'block';
      const ch = chart('researchEquityChart');
      ch.resize();
      ch.setOption({
        animation: false,
        backgroundColor: 'transparent',
        textStyle: { fontFamily: 'Segoe UI, Microsoft YaHei, sans-serif' },
        grid: { left: 14, right: 58, top: 18, bottom: 28 },
        tooltip: {
          trigger: 'axis', backgroundColor: '#0c1219', borderColor: '#2a3542',
          textStyle: { color: '#d6dfe9', fontSize: 11 },
          formatter: (ps) => `${esc(ps[0].axisValue)}<br/>净值 ${fmt(ps[0].value, 3)}`,
        },
        xAxis: {
          type: 'category', data: eq.map((x) => x.date), boundaryGap: false,
          axisLine: { lineStyle: { color: '#1a2430' } }, axisTick: { show: false },
          axisLabel: { color: '#7e8d9f', fontSize: 10, interval: Math.max(1, Math.ceil(eq.length / 6)) },
          splitLine: { show: false },
        },
        yAxis: {
          type: 'value', position: 'right', scale: true,
          axisLabel: { color: '#7e8d9f', fontSize: 10 },
          splitLine: { lineStyle: { color: '#111922' } },
        },
        series: [{
          type: 'line', data: eq.map((x) => x.value), symbol: 'none', smooth: false,
          lineStyle: { color: '#d7a44f', width: 1.3 },
          areaStyle: { color: 'rgba(215,164,79,.07)' },
          markLine: {
            symbol: 'none', silent: true,
            lineStyle: { type: 'dashed', color: '#3d587a', width: 1 },
            data: [{ yAxis: 1.0 }],
          },
        }],
      }, true);
    } else {
      $('#researchEquityChart').style.display = 'none';
    }

    $('#researchYearly').innerHTML = Object.entries(d.yearly || {}).map(([year, pct]) => `
      <div class="year-cell">
        <label>${esc(year)}</label>
        <b class="${dirClass(pct)}">${signed(pct, 1)}%</b>
      </div>`).join('');

    const verdict = (a.sharpe != null && a.sharpe >= 1 && t.sharpe != null && t.sharpe >= 0.8)
      ? '达到研究候选门槛，但仍需纸面和小资金验证。'
      : (t.sharpe != null && t.sharpe >= 0.5
        ? '有一定研究价值，但还称不上优秀策略。'
        : '未达到优秀策略门槛，只能当研究基线，不建议直接实盘。');
    const modeLabel = d.params.mode === 'xs_mom' ? '横截面12月动量'
      : (d.params.mode === 'ensemble' ? '多周期组合' : d.params.mode);
    const horizonText = d.params.horizons
      ? `回看 ${d.params.horizons.join('/')} 日`
      : `回看 ${d.params.lookback} 日`;
    const concentration = d.params.mode === 'xs_mom'
      ? ' 注意：2025 年收益高度集中于黄金趋势，2018 年为负收益，不能把回测当承诺。'
      : '';
    $('#researchNote').textContent =
      `${d.note} ${d.data_note} 数据 ${d.data.first} ~ ${d.data.last}，回测 ${d.data.backtest_days || d.data.days} 个交易日；` +
      `模式 ${modeLabel}，${horizonText}，目标波动 ${fmt(d.params.target_vol_pct, 0)}%，成本 ${fmt(d.params.cost_bps, 0)} bps 单边。` +
      ` 结论：${verdict}${concentration}`;
  }


  async function runRobustness() {
    const btn = $('#btnResearchRobust');
    const cost = Number($('#researchCost').value);
    const mode = $('#researchMode').value || 'xs_mom';
    btn.disabled = true;
    btn.textContent = '检查中…';
    $('#researchRobustTable').innerHTML = `<tbody><tr><td class="txt">${mode === 'xs_mom' ? '正在跑 220/240/260 与邻近参数…' : '正在跑 20/40/60/120 日四组参数…'}</td></tr></tbody>`;
    try {
      const d = await api(`/api/research/robustness?cost_bps=${isFinite(cost) ? cost : 5}&mode=${mode}`);
      const rows = (d.lookbacks || []).map((x) => {
        if (x.error) return `<tr><td>${x.lookback}</td><td class="txt" colspan="5">${esc(x.error)}</td></tr>`;
        const a = x.all || {}, t = x.test || {};
        return `<tr>
          <td>${x.lookback} 日</td>
          <td>${fmt(a.ann_return_pct, 2)}%</td>
          <td>${a.sharpe == null ? '—' : fmt(a.sharpe, 2)}</td>
          <td class="${dirClass(t.ann_return_pct)}">${fmt(t.ann_return_pct, 2)}%</td>
          <td class="${dirClass(t.sharpe)}">${t.sharpe == null ? '—' : fmt(t.sharpe, 2)}</td>
          <td>${fmt(a.max_drawdown_pct, 1)}%</td>
        </tr>`;
      }).join('');
      $('#researchRobustTable').innerHTML = `
        <thead><tr><th>回看期</th><th>全样本年化</th><th>全样本 Sharpe</th><th>样本外年化</th><th>样本外 Sharpe</th><th>最大回撤</th></tr></thead>
        <tbody>${rows}</tbody>`;
      const valid = (d.lookbacks || []).filter((x) => x.test && x.test.sharpe != null);
      const stable = valid.filter((x) => x.test.sharpe >= 0.5).length;
      if (d.params && d.params.mode === 'ensemble') {
        $('#researchNote').textContent = `稳健性：${d.note} 仍需看成本和回撤，不能直接实盘。`;
      } else {
        $('#researchNote').textContent = `稳健性：${d.note} 四组参数中样本外 Sharpe≥0.5 的有 ${stable} 组；` +
          (stable === 0 ? '没有稳定参数区域，不能按最佳参数挑。' : '仍需看成本和回撤，不能直接实盘。');
      }
    } catch (err) {
      $('#researchRobustTable').innerHTML = `<tbody><tr><td class="txt">稳健性检查失败：${esc(err.message)}</td></tr></tbody>`;
    } finally {
      btn.disabled = false;
      btn.textContent = '稳健性';
    }
  }


  async function loadPaper() {
    const strip = $('#paperStrip');
    if (!strip) return;
    try {
      const d = await api('/api/paper?cost_bps=5');
      const modeName = d && d.mode === 'xs_mom' ? 'XSMOM' : (d && d.mode === 'ensemble' ? 'ENSEMBLE' : '策略');
      if (!d || !d.days) {
        strip.innerHTML = d && d.latest
          ? `<label>策略跟踪 · ${modeName}</label><span>已记录 ${esc(d.latest.date)} 目标仓位，等待下一交易日结算。</span>`
          : '<label>策略跟踪</label><span>运行一次「策略研究」后开始记录目标仓位。</span>';
        return;
      }
      const cls = dirClass(d.cum_return_pct);
      strip.innerHTML = `
        <label>策略跟踪 · ${modeName}</label>
        <span><b>${d.days}</b> 个交易日</span>
        <span>累计 <b class="${cls}">${signed(d.cum_return_pct)}%</b></span>
        <span>年化 <b class="${dirClass(d.ann_return_pct)}">${signed(d.ann_return_pct)}%</b></span>
        <span>Sharpe <b>${d.sharpe == null ? '—' : fmt(d.sharpe, 2)}</b></span>
        <span>回撤 <b>${fmt(d.max_drawdown_pct, 1)}%</b></span>
        <span class="paper-note">至 ${esc(d.last)} · ${esc(d.note || '')}</span>`;
    } catch (err) {
      strip.innerHTML = `<label>策略跟踪</label><span>读取失败：${esc(err.message)}</span>`;
    }
  }

  async function updateData() {
    const btn = $('#btnDataUpdate');
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '更新中…';
    try {
      const res = await api('/api/data/update', { method: 'POST', body: '{}' });
      if (!res.ok) {
        toast(`数据更新失败：${res.reason || res.error || '未知错误'}`);
      } else {
        toast('当日交易所数据已更新，策略目标已记录');
        await runResearch();
        await loadPaper();
      }
    } catch (err) {
      toast(`数据更新失败：${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  /* ---------------- tape ---------------- */
  async function loadTape(silent = false) {
    try {
      const data = await api('/api/quotes?codes=IM0,IF0,IC0,IH0,SC0,RB0', { silent });
      if (els.tapeStamp) {
        const stamp = data.quote_time || '';
        els.tapeStamp.textContent = stamp ? `行情 ${stamp.slice(11) || stamp}` : '行情 —';
        els.tapeStamp.title = stamp ? `新浪主力连续 · ${stamp} · 行情条每 10 秒刷新` : '行情源时间未知';
      }
      els.tape.innerHTML = data.items.map((i) => `
        <div class="tape-item ${i.code === state.symbol ? 'active' : ''}" data-code="${i.code}">
          <span class="tape-name">${esc(i.short)} · ${esc(i.name)}</span>
          <span class="tape-row">
            <span class="tape-price">${fmt(i.last)}</span>
            <span class="tape-pct ${dirClass(i.change_pct)}">${pct(i.change_pct)}</span>
          </span>
        </div>`).join('');
    } catch (e) {
      /* tape is decorative; ignore */
    }
  }

  /* ---------------- ETF monitor ---------------- */
  async function loadETF() {
    try {
      const data = await api('/api/etf');
      renderETF(data);
    } catch (err) {
      const el = $('#etfSummary');
      if (el) el.textContent = `ETF 数据加载失败：${err.message}`;
    }
  }

  function renderETF(d) {
    const cls = d.signal.includes('疑似') ? 'hot' : (d.signal.includes('放量') ? 'warm' : 'normal');
    const c = d.core;
    const amt = (v) => v == null ? '—' : `${fmt(v, 1)} 亿`;
    const ratio = (v) => v == null ? '—' : `${fmt(v, 2)}×`;
    const quoteTimes = (d.rows || []).map((r) => r.time).filter(Boolean).sort();
    const quoteTime = quoteTimes[quoteTimes.length - 1] || (d.as_of || '').slice(11);
    const quoteLabel = d.data_state === 'prev_close' ? `昨收 ${quoteTime}` : `行情 ${quoteTime}`;
    $('#etfSummary').innerHTML = `
      <span class="etf-signal ${cls}">${esc(d.signal)}</span>
      ${d.national_team ? `<span class="etf-national">国家队信号${d.share_confirm ? ' · 份额确认' : (c.hs300_share_chg_pct == null ? ' · 份额待记录' : ' · 份额未确认')}</span>` : ''}
      <span>300ETF 合计 <b>${amt(c.hs300_amount_yi)}</b></span>
      <span>300ETF 量能 <b>${ratio(c.hs300_ratio)}</b></span>
      <span>300ETF 份额 <b>${c.hs300_shares_yi == null ? '—' : `${fmt(c.hs300_shares_yi, 1)} 亿份`}</b></span>
      <span>份额变化 <b class="${c.hs300_share_chg_pct == null ? 'flat' : dirClass(c.hs300_share_chg_pct)}">${d.data_state === 'prev_close' ? '—' : (c.hs300_share_chg_pct == null ? '首日记录' : pct(c.hs300_share_chg_pct))}</b></span>
      <span>核心宽基 <b>${amt(c.amount_yi)}</b></span>
      <span>同步放量 <b>${c.breadth} 只</b></span>
      <span>平均涨跌 <b class="${dirClass(c.avg_pct)}">${pct(c.avg_pct)}</b></span>
      <span class="etf-session">${esc(d.session)} · ${esc(quoteLabel)} · 进度 ${fmt(d.progress_pct, 0)}%</span>`;
    $('#etfAsOf').textContent = `${d.session} · ${quoteLabel} · ${d.sensitivity || '保守'} · ${d.data_state === 'prev_close' ? '昨收' : (d.baseline === 'intraday' ? '分时基准' : (d.baseline === 'none' ? '无基准' : '线性基准'))}`;

    const rows = (d.rows || []).map((r) => {
      const st = r.status === '显著放量' ? 'hot' : ((r.status === '明显放量' || r.status === '温和放量') ? 'warm' : 'normal');
      return `<tr class="${st === 'hot' ? 'hot' : ''}">
        <td class="name">${r.core ? '<i class="core-dot"></i>' : ''}${esc(r.short)}${r.flag ? `<span class="flag">${esc(r.flag)}</span>` : ''}</td>
        <td>${esc(r.index)}</td>
        <td>${fmt(r.price, 3)}</td>
        <td class="${dirClass(r.pct)}">${pct(r.pct)}</td>
        <td>${amt(r.amount_yi)}</td>
        <td>${r.shares_yi == null ? '—' : `${fmt(r.shares_yi, 1)} 亿份`}</td>
        <td class="${r.share_chg_pct == null ? 'flat' : dirClass(r.share_chg_pct)}">${r.share_chg_pct == null ? '—' : pct(r.share_chg_pct)}</td>
        <td>${r.pace ? `${fmt(r.pace, 2)}×` : '—'}</td>
        <td>${fmt(r.avg_amount_yi, 1)} 亿</td>
        <td><span class="status ${st}">${esc(r.status)}</span></td>
      </tr>`;
    }).join('');

    $('#etfTable').innerHTML = `
      <thead><tr><th>ETF</th><th>指数</th><th>${d.data_state === 'prev_close' ? '昨收' : '现价'}</th><th>涨跌</th><th>成交额</th><th>份额</th><th>份额变化</th><th>量能倍数</th><th>20日均额</th><th>状态</th></tr></thead>
      <tbody>${rows || '<tr><td class="txt" colspan="10">暂无数据</td></tr>'}</tbody>`;
    const baselineNote = d.data_state === 'prev_close'
      ? '盘前/休市，暂不计算量能倍数；价格显示最近收盘，份额为最新记录。'
      : (d.baseline === 'intraday'
        ? '量能倍数按近 5 日同一时刻的分时基准折算。'
        : '分时基准暂不可用，当前按交易时间线性折算。');
    $('#etfNote').textContent = `${d.disclaimer} ${d.share_note || ''} ${baselineNote} 历史成交额按日成交量×收盘价估算。`;
  }

  /* ---------------- news ---------------- */
  async function loadNews() {
    try {
      const data = await api('/api/news?limit=40');
      state.news = data.items || [];
      els.newsStamp.textContent = `更新 ${data.fetched_at}`;
      els.newsSource.textContent = `${data.source || '金十数据'} · flash-api`;
      renderNews();
    } catch (err) {
      els.newsList.innerHTML = `<div class="news-empty">快讯加载失败：${esc(err.message)}</div>`;
    }
  }

  async function loadMoreNews() {
    if (!state.news.length || !els.btnNewsMore) return;
    const btn = els.btnNewsMore;
    const oldest = state.news[state.news.length - 1]?.time;
    if (!oldest) return;
    const list = els.newsList;
    const keep = list.scrollHeight - list.scrollTop;
    btn.disabled = true;
    btn.textContent = '加载中…';
    try {
      const data = await api(`/api/news?limit=40&max_time=${encodeURIComponent(oldest)}`);
      const seen = new Set(state.news.map((n) => n.id || `${n.time}|${n.content}`));
      const fresh = (data.items || []).filter((n) => !seen.has(n.id || `${n.time}|${n.content}`));
      if (!fresh.length) {
        toast('没有更早的快讯了');
        return;
      }
      state.news = state.news.concat(fresh);
      renderNews();
      list.scrollTop = Math.max(0, list.scrollHeight - keep);
    } catch (err) {
      toast(`加载更多失败：${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = '加载更多';
    }
  }

  function renderNews() {
    if (!state.news.length) {
      els.newsList.innerHTML = `<div class="news-empty">暂无快讯</div>`;
      return;
    }
    els.newsList.innerHTML = state.news.map((n, i) => {
      const { title, body } = newsTitle(n.content);
      const time = (n.time || '').slice(11, 16);
      const seen = new Set();
      return `
        <div class="news-item ${n.important ? 'important' : ''}" data-news="${i}">
          <div class="news-time">${esc(time)}${n.important ? '<span class="flag">重要</span>' : ''}<span>${esc(n.source || '')}</span></div>
          <div class="news-text">
            ${title ? `<div class="news-title">${highlightNews(title, seen)}</div>` : ''}
            ${body ? `<div class="news-body">${highlightNews(body, seen)}</div>` : ''}
          </div>
          <button class="mini" data-analyze="${i}">AI 解读</button>
        </div>`;
    }).join('');
  }

  async function openNews(item) {
    openModal('newsModal');
    $('#alertCard').classList.remove('show');
    const modalTitle = $('#newsModal .modal-head h3');
    if (modalTitle) modalTitle.textContent = '消息面判读';
    const body = $('#newsModalBody');
    body.innerHTML = `<div class="loading-card">正在判读快讯…<div class="bar"><i></i></div></div>`;
    try {
      const res = await api('/api/news/analyze', {
        method: 'POST',
        body: JSON.stringify({ text: item.content }),
      });
      renderNewsImpact(res, item);
      if (res.error) toast(`模型调用失败，已回退规则：${res.error}`);
    } catch (err) {
      body.innerHTML = `<div class="impact-empty">判读失败：${esc(err.message)}<br><br>
        <button class="btn" onclick="this.closest('.modal').classList.remove('open')">关闭</button></div>`;
    }
  }

  function localStamp() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  function sampleNews() {
    return {
      content: '【美媒：特朗普考虑在中期选举后对伊朗采取军事行动】金十数据10月29日讯，据美国财经媒体Sem report报道，美国总统特朗普正在认真考虑在中期选举后对伊朗采取军事行动，同时保留外交谈判选项。',
      time: localStamp(),
      source: '示例',
      important: 1,
    };
  }

  async function showAlert(item) {
    const card = $('#alertCard');
    card.className = 'alert-card show';
    card.innerHTML = `
      <div class="ac-head">
        <span class="ac-kicker"><i></i>正在判读</span>
        <span class="ac-time">${esc((item.time || '').slice(11, 16))}</span>
        <button class="ac-close" data-close-alert>×</button>
      </div>
      <div class="ac-loading">正在读取快讯并调用模型…<div class="bar"><i></i></div></div>`;
    try {
      const res = await api('/api/news/analyze', {
        method: 'POST',
        body: JSON.stringify({ text: item.content }),
      });
      state.alertData = { item, res };
      renderAlertCard(item, res);
    } catch (err) {
      card.innerHTML = `
        <div class="ac-head">
          <span class="ac-kicker" style="color:var(--up)"><i></i>判读失败</span>
          <button class="ac-close" data-close-alert>×</button>
        </div>
        <div class="ac-loading">${esc(err.message)}</div>`;
    }
  }

  function renderAlertCard(item, res) {
    const card = $('#alertCard');
    const items = res.items || [];
    const top = items.slice().sort((a, b) => (b.strength || 0) - (a.strength || 0))[0];
    const dir = top ? top.direction : '中性';
    const cls = dir === '利多' ? '' : (dir === '利空' ? 'bear' : 'neutral');
    const { title } = newsTitle(item.content);
    const strength = res.impact_strength || 0;
    const rows = items.slice(0, 6).map((i) => `
      <div class="ac-row">
        <span class="name">${esc(i.name)}</span>
        <span class="dir ${i.direction === '利多' ? 'up' : (i.direction === '利空' ? 'down' : 'flat')}">${esc(i.direction)}</span>
        <span class="star">${'★'.repeat(Math.max(0, Math.min(5, i.strength || 0)))}</span>
        <span class="px ${dirClass(i.change_pct)}">${i.change_pct == null ? '—' : pct(i.change_pct)}</span>
      </div>`).join('');
    const brief = top && top.reason
      ? `<div class="ac-brief"><span>驱动逻辑</span>${esc(res.trigger || '')}：${esc(top.reason)}</div>` : '';

    card.className = `alert-card show ${cls}`;
    card.innerHTML = `
      <div class="ac-head">
        <span class="ac-kicker"><i></i>${dir === '利多' ? '重大利多提醒' : (dir === '利空' ? '重大利空提醒' : '消息面提醒')}</span>
        <span class="ac-time">${esc((item.time || '').slice(11, 16))}</span>
        <button class="ac-close" data-close-alert>×</button>
      </div>
      <div class="ac-body">
        <h4>${esc(title || item.content.slice(0, 40))}</h4>
        <div class="ac-meta">
          <span>影响 ${items.length} 个品种</span>
          <span>强度 ${strength}/5</span>
          <span>${esc(res.trigger || '—')}</span>
          <span>${res.mode === 'llm' ? '大模型判读' : '本地规则'}</span>
        </div>
        <div class="ac-list">${rows || '<div class="ac-loading">未识别到直接相关品种</div>'}</div>
        ${brief}
      </div>
      <div class="ac-actions">
        <button class="btn" data-close-alert>关闭</button>
        <button class="btn primary" data-open-full>查看完整判读</button>
      </div>`;
  }

  function renderNewsImpact(res, item) {
    const body = $('#newsModalBody');
    const items = res.items || [];
    const top = items.slice().sort((a, b) => (b.strength || 0) - (a.strength || 0))[0];
    const { title, body: text } = newsTitle(item.content);
    const dir = top ? top.direction : '中性';
    const dirCls = dir === '利多' ? 'bull' : (dir === '利空' ? 'bear' : 'neutral');
    const strength = res.impact_strength || (top && top.strength) || 0;
    const modeLabel = res.mode === 'llm' ? '大模型判读' : '本地规则';
    const modalTitle = $('#newsModal .modal-head h3');
    if (modalTitle) {
      modalTitle.textContent = dir === '利多' ? '重大利多提醒' : (dir === '利空' ? '重大利空提醒' : '消息面判读');
    }

    let impactRows = '';
    if (items.length) {
      impactRows = items.map((i) => `
        <tr>
          <td class="name">${esc(i.name)} <span style="color:#7e8d9f">${esc(i.code)}</span></td>
          <td class="${i.direction === '利多' ? 'dir-bull' : (i.direction === '利空' ? 'dir-bear' : 'dir-neutral')}">${esc(i.direction)}</td>
          <td>${stars(i.strength)}</td>
          <td>${i.last == null ? '—' : fmt(i.last)}</td>
          <td class="${dirClass(i.change_pct)}">${i.change_pct == null ? '—' : pct(i.change_pct)}</td>
          <td class="${dirClass(i.change_pct)}">${esc(i.trend || '—')}</td>
        </tr>`).join('');
    }

    const section = (cls, titleText, content) => `
      <div class="section ${cls}"><h5>${titleText}</h5><p>${content}</p></div>`;

    const sections = top && top.ok ? [
      section(dirCls, '驱动逻辑',
        `${esc(res.trigger || '—')}：${esc(top.reason || '—')}。消息强度 ${strength}/5（${strength >= 4 ? '交易级，盘面通常一步到位' : '日内参考级，需要盘面配合确认'}）。`),
      section('', '供需与库存', esc(top.supply)),
      section('', '量仓与资金', esc(top.funds)),
      section('', '走势研判', esc(top.trend_text)),
      section('', '关键价位',
        `上方压力 ${esc(top.levels.resistance)}；下方支撑 ${esc(top.levels.support)}。按 ATR ${fmt(top.levels.atr)} 计算，日内 ±${fmt((top.levels.atr / Math.max(top.last, 1)) * 100, 2)}% 都算正常波动，别把噪音当破位。`),
    ].join('') : '';

    const sources = (res.sources || []).map((s) => `
      <li><a href="${esc(s.link)}" target="_blank" rel="noopener noreferrer">${esc(s.name)}</a></li>`).join('');

    body.innerHTML = `
      <div class="impact-top">
        <span class="impact-pill ${dirCls}">${esc(dir)}</span>
        <div class="impact-meta">
          <h4>${esc(title || '消息面判读')}</h4>
          <div class="sub">
            <span>${stars(strength)} <span style="color:#6b7a8c">强度 ${strength}/5</span></span>
            <span>触发 ${esc(res.trigger || '—')}</span>
            <span style="color:#7e8d9f">${esc(modeLabel)} · ${esc(res.generated_at || '')}</span>
          </div>
        </div>
      </div>
      <p class="news-quote">${esc(item.content)}</p>
      <div class="impact-title"><h5>商品影响 / 品种映射</h5><span class="mode">${items.length} 个品种</span></div>
      ${items.length ? `<table class="data-table impact-table">
        <thead><tr><th>品种</th><th>方向</th><th>权重</th><th>最新</th><th>涨跌</th><th>强弱</th></tr></thead>
        <tbody>${impactRows}</tbody>
      </table>` : `<div class="impact-empty">${esc(res.summary || '未识别到直接相关品种，仅作资讯记录。')}</div>`}
      ${sections}
      <div class="section"><h5>数据与来源</h5>
        <ul class="source-list">${sources || '<li>金十数据</li>'}</ul>
      </div>
      <div class="disclaimer">${esc(res.disclaimer || '')}${res.note ? `<br>${esc(res.note)}` : ''}</div>
    `;
  }

  /* ---------------- alerts / SSE ---------------- */
  function setBadge(n) {
    const badge = els.alertBadge;
    if (!badge) return;
    badge.hidden = n <= 0;
    badge.textContent = n > 99 ? '99+' : String(n);
  }

  function updateAlertsCount() {
    const el = document.getElementById('alertsCount');
    if (!el) return;
    if (state.unread > 0) {
      const shown = state.alerts.length;
      el.textContent = `${state.unread} 条未读` + (shown && state.unread > shown ? ` · 显示最近 ${shown} 条` : '');
    } else {
      el.textContent = state.alerts.length ? '本机已读' : '';
    }
  }

  async function loadAlertHistory() {
    try {
      const data = await api('/api/alerts?limit=200');
      state.alerts = data.items || [];
      // The read cursor stays in this browser only.  The server counts rows
      // newer than it without persisting who read what.
      let unread = state.alerts.filter((a) => a.id > state.readAlertId).length;
      try {
        const u = await api(`/api/alerts/unread?after_id=${Number(state.readAlertId) || 0}`);
        const n = Number(u.count);
        if (Number.isFinite(n)) unread = n;
      } catch (err) {
        /* keep the local fallback if the count endpoint is unavailable */
      }
      state.unread = unread;
      state.alertUnreadCount = unread;
      setBadge(unread);
      updateAlertsCount();
    } catch (err) {
      state.alerts = [];
      state.unread = 0;
      setBadge(0);
      updateAlertsCount();
    }
  }

  function connectAlerts() {
    if (!window.EventSource) return;
    if (state.es) state.es.close();
    const es = new EventSource('/api/alerts/stream');
    state.es = es;
    es.onmessage = (e) => {
      try {
        handleAlertEvent(JSON.parse(e.data));
      } catch (err) {
        /* ignore malformed event */
      }
    };
  }

  function handleAlertEvent(event) {
    if (!event || !event.id) return;
    const isNew = !state.alerts.some((a) => a.id === event.id);
    if (isNew) state.alerts.unshift(event);
    if (isNew && event.id > state.readAlertId) {
      state.unread += 1;
      setBadge(state.unread);
      updateAlertsCount();
    }
    if (event.kind === 'news' && event.payload) {
      const item = {
        content: event.content,
        time: event.ts,
        source: event.source || '金十数据',
        important: 1,
      };
      state.alertData = { item, res: event.payload };
      renderAlertCard(item, event.payload);
    } else {
      renderSystemAlert(event);
      if (event.kind === 'etf') loadETF();
    }
    notifyBrowser(event);
    if ($('#alertsModal').classList.contains('open')) renderAlertsHistory();
  }

  function renderSystemAlert(event) {
    const card = $('#alertCard');
    const isEtf = event.kind === 'etf';
    state.alertData = null;
    card.className = `alert-card show ${isEtf ? 'etf' : 'close'}`;
    card.innerHTML = `
      <div class="ac-head">
        <span class="ac-kicker"><i></i>${esc(event.title || '提醒')}</span>
        <span class="ac-time">${esc((event.ts || '').slice(11, 16))}</span>
        <button class="ac-close" data-close-alert>×</button>
      </div>
      <div class="ac-system">${esc(event.content || '')}</div>
      <div class="ac-actions">
        <button class="btn" data-close-alert>关闭</button>
        <button class="btn primary" ${isEtf ? 'data-scroll-etf' : 'data-scroll-top'}>${isEtf ? '查看 ETF 面板' : '回到行情'}</button>
      </div>`;
  }

  function renderAlertsHistory() {
    if (!state.alerts.length) {
      els.alertsBody.innerHTML = '<div class="alerts-empty">暂无提醒。系统会自动推送快讯和收盘提示。</div>';
      return;
    }
    els.alertsBody.innerHTML = state.alerts.map((a) => {
      const dir = a.direction === '利多' ? 'up' : (a.direction === '利空' ? 'down' : 'flat');
      const kindLabel = a.kind === 'news' ? '快讯' : (a.kind === 'etf' ? 'ETF' : '收盘');
      const kindCls = a.kind === 'news' ? 'news' : (a.kind === 'etf' ? 'etf' : 'close');
      return `
        <div class="alert-row" data-alert-id="${a.id}" title="${esc(a.title || '')}">
          <span class="t">${esc((a.ts || '').slice(5, 16))}</span>
          <span class="k ${kindCls}">${kindLabel}</span>
          <span class="title">${esc(a.title || '')}</span>
          <span class="dir ${dir}">${esc(a.direction || '')}</span>
        </div>`;
    }).join('') + '<div class="alerts-empty" style="padding:12px 0 0;font-size:9.5px">点击快讯提醒可重新打开完整判读</div>';
  }

  async function openAlertsModal() {
    if (!state.alerts.length) await loadAlertHistory();
    let latest = state.readAlertId;
    state.alerts.forEach((a) => { if (a.id > latest) latest = a.id; });
    state.readAlertId = latest;
    localStorage.setItem('qihuo.readAlertId', String(latest));
    state.unread = 0;
    setBadge(0);
    updateAlertsCount();
    $('#alertCard').classList.remove('show');
    renderAlertsHistory();
    updateNotifyState();
    openModal('alertsModal');
  }

  function updateNotifyState() {
    const el = els.notifyState;
    const btn = $('#btnNotifyPermission');
    if (!el || !btn) return;
    if (!('Notification' in window)) {
      el.textContent = '当前浏览器不支持桌面通知';
      el.className = 'test-result fail';
      btn.disabled = true;
      return;
    }
    if (Notification.permission === 'granted') {
      el.textContent = '浏览器通知已开启';
      el.className = 'test-result ok';
      btn.textContent = '发送测试通知';
    } else if (Notification.permission === 'denied') {
      el.textContent = '通知被浏览器拦截，请在站点设置里允许';
      el.className = 'test-result fail';
      btn.textContent = '无法开启';
    } else {
      el.textContent = '开启后，页面在后台也能收到提醒';
      el.className = 'test-result';
      btn.textContent = '开启浏览器通知';
    }
  }

  async function askNotify() {
    if (!('Notification' in window)) {
      toast('当前浏览器不支持桌面通知');
      return;
    }
    if (Notification.permission === 'granted') {
      new Notification('期货研判终端', { body: '测试通知：通道正常。' });
      return;
    }
    const permission = await Notification.requestPermission();
    updateNotifyState();
    if (permission === 'granted') {
      new Notification('期货研判终端', { body: '浏览器通知已开启。' });
      toast('浏览器通知已开启');
    } else if (permission === 'denied') {
      toast('通知被拒绝，可在浏览器站点设置里重新允许');
    }
  }

  function notifyBrowser(event) {
    if (!document.hidden) return;
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    try {
      new Notification(event.title || '期货提醒', {
        body: (event.content || '').slice(0, 140),
        tag: `qihuo-${event.id}`,
      });
    } catch (err) {
      /* ignore */
    }
  }

  /* ---------------- calendar ---------------- */
  async function loadCalendar() {
    try {
      const data = await api('/api/calendar');
      state.calendar = data.items || [];
      els.calendarNote.textContent = data.note || '';
      const rows = state.calendar.map((e) => `
        <tr>
          <td>${esc(e.date)}</td>
          <td>${esc(e.weekday)}</td>
          <td class="txt">${esc(e.title)}</td>
          <td class="txt">${esc(e.time)}</td>
          <td class="txt">${esc(e.source)}</td>
          <td class="stars">${'★'.repeat(e.stars)}</td>
        </tr>`).join('');
      els.calendarTable.innerHTML = `
        <thead><tr><th>日期</th><th>星期</th><th>事件</th><th>时间</th><th>来源</th><th>重要性</th></tr></thead>
        <tbody>${rows}</tbody>`;
    } catch (err) {
      els.calendarTable.innerHTML = `<tbody><tr><td class="txt">日历加载失败：${esc(err.message)}</td></tr></tbody>`;
    }
  }

  /* ---------------- settings ---------------- */
  function openSettings() {
    const s = (state.meta && state.meta.settings) || {};
    const llm = s.llm || {};
    $('#setBaseUrl').value = llm.base_url || '';
    $('#setModel').value = llm.model || '';
    $('#setKey').value = '';
    $('#setTemp').value = llm.temperature != null ? llm.temperature : 0.2;
    $('#keyHint').innerHTML = llm.has_key
      ? `已保存 ${esc(llm.key_hint)} · <button class="link-btn" id="btnClearKey" type="button">清除</button>`
      : 'Key 只保存在本机 config.json';
    $('#testResult').textContent = '';
    $('#testResult').className = 'test-result';

    const al = s.alerts || {};
    $('#setNewsAlerts').checked = al.news_enabled !== false;
    $('#setCloseAlerts').checked = al.close_enabled !== false;
    $('#setEtfAlerts').checked = al.etf_enabled !== false;
    $('#setAutoLLM').checked = al.auto_llm !== false;
    $('#setMinStrength').value = String(al.min_strength ?? 3);
    $('#setEtfSensitivity').value = al.etf_sensitivity || '保守';
    $('#setHolidays').value = (al.holidays || []).join(',');
    $('#setWebhookType').value = al.webhook_type || '企业微信';
    $('#setWebhookUrl').value = '';
    $('#setWebhookUrl').placeholder = al.has_webhook
      ? `已配置：${al.webhook_hint}（留空保留）`
      : '企业微信/钉钉/飞书机器人地址';
    $('#setIngestToken').value = al.ingest_token || '';
    $('#webhookResult').textContent = '';
    $('#webhookResult').className = 'test-result';

    const chips = $('#providerChips');
    chips.innerHTML = (s.providers || []).map((p, i) => `
      <button class="chip ${llm.provider === p.name ? 'active' : ''}" type="button"
        data-provider="${esc(p.name)}" data-base="${esc(p.base_url)}" data-model="${esc(p.model)}"
        title="${esc(p.note)}">${esc(p.name)}</button>`).join('');
    openModal('settingsModal');
  }

  function collectSettings() {
    const hook = $('#setWebhookUrl').value.trim();
    const alerts = {
      news_enabled: $('#setNewsAlerts').checked,
      close_enabled: $('#setCloseAlerts').checked,
      etf_enabled: $('#setEtfAlerts').checked,
      auto_llm: $('#setAutoLLM').checked,
      min_strength: Number.isFinite(parseInt($('#setMinStrength').value, 10)) ? parseInt($('#setMinStrength').value, 10) : 3,
      etf_sensitivity: $('#setEtfSensitivity').value,
      holidays: $('#setHolidays').value.split(',').map((x) => x.trim()).filter(Boolean),
      webhook_type: $('#setWebhookType').value,
    };
    if (hook) alerts.webhook_url = hook;
    return {
      llm: {
        provider: ($('#providerChips .chip.active') || {}).dataset?.provider || '',
        base_url: $('#setBaseUrl').value.trim(),
        model: $('#setModel').value.trim(),
        temperature: parseFloat($('#setTemp').value) || 0.2,
        ...(($('#setKey').value.trim()) ? { api_key: $('#setKey').value.trim() } : {}),
      },
      alerts,
    };
  }

  async function saveSettings(silent = false) {
    const payload = collectSettings();
    try {
      const s = await api('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
      if (state.meta) {
        state.meta.settings = s;
        state.meta.llm_ready = !!(s.llm && s.llm.has_key);
      }
      setMode();
      if (!silent) {
        toast('设置已保存');
        closeModal('settingsModal');
      }
      return true;
    } catch (err) {
      if (!silent) toast(`保存失败：${err.message}`);
      return false;
    }
  }

  /* ---------------- modals ---------------- */
  function openModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.add('open');
    el.setAttribute('aria-hidden', 'false');
    document.documentElement.style.overflow = 'hidden';
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.remove('open');
    el.setAttribute('aria-hidden', 'true');
    if (!document.querySelector('.modal.open')) {
      document.documentElement.style.overflow = '';
    }
  }

  /* ---------------- events ---------------- */
  function bindEvents() {
    els.symbolSelect.addEventListener('change', (e) => switchSymbol(e.target.value));

    $('#btnRefresh').addEventListener('click', () => {
      loadAnalysis();
      loadTape();
      toast('已刷新');
    });

    $('#btnApply').addEventListener('click', () => {
      saveInputs();
      loadAnalysis();
    });

    $('#horizonSelect').addEventListener('change', (e) => {
      state.horizon = Number(e.target.value) || 3;
      localStorage.setItem('qihuo.horizon', String(state.horizon));
      loadAnalysis();
    });

    els.retailInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { saveInputs(); loadAnalysis(); }
    });
    els.noteInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { saveInputs(); loadAnalysis(); }
    });

    $('#btnToggleReasoning').addEventListener('click', () => {
      const list = els.reasoningList;
      const collapsed = list.classList.toggle('collapsed');
      $('#btnToggleReasoning').textContent = collapsed ? '展开全部' : '收起';
    });

    $('#btnSettings').addEventListener('click', openSettings);

    $('#btnNewsRefresh').addEventListener('click', loadNews);
    if ($('#btnNewsMore')) $('#btnNewsMore').addEventListener('click', loadMoreNews);
    $('#btnEtfRefresh').addEventListener('click', loadETF);
    $('#btnBatchRun').addEventListener('click', runBatch);
    $('#btnResearchRun').addEventListener('click', runResearch);
    $('#btnResearchRobust').addEventListener('click', runRobustness);
    $('#btnDataUpdate').addEventListener('click', updateData);

    const syncResearchMode = () => {
      const mode = $('#researchMode').value;
      const lookback = $('#researchLookback');
      lookback.disabled = mode === 'ensemble' || mode === 'xs_mom';
      lookback.style.display = mode === 'xs_mom' ? 'none' : '';
    };
    $('#researchMode').addEventListener('change', syncResearchMode);
    syncResearchMode();

    const openSampleNews = () => openNews(sampleNews());
    $('#btnNewsSample').addEventListener('click', openSampleNews);
    $('#btnNewsDemo').addEventListener('click', openSampleNews);
    $('#btnAlertDemo').addEventListener('click', () => showAlert(sampleNews()));
    $('#alertCard').addEventListener('click', (e) => {
      if (e.target.closest('[data-close-alert]')) {
        $('#alertCard').classList.remove('show');
        return;
      }
      if (e.target.closest('[data-scroll-top]')) {
        $('#alertCard').classList.remove('show');
        window.scrollTo({ top: 0, behavior: 'smooth' });
        return;
      }
      if (e.target.closest('[data-scroll-etf]')) {
        $('#alertCard').classList.remove('show');
        const el = document.getElementById('etfPanel');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        return;
      }
      if (e.target.closest('[data-open-full]')) {
        const data = state.alertData;
        if (!data) return;
        $('#alertCard').classList.remove('show');
        openModal('newsModal');
        renderNewsImpact(data.res, data.item);
      }
    });

    $('#btnAlerts').addEventListener('click', openAlertsModal);
    $('#btnNotifyPermission').addEventListener('click', askNotify);
    $('#alertsBody').addEventListener('click', (e) => {
      const row = e.target.closest('[data-alert-id]');
      if (!row) return;
      const alert = state.alerts.find((a) => a.id === Number(row.dataset.alertId));
      if (!alert) return;
      closeModal('alertsModal');
      if (alert.kind === 'news' && alert.payload) {
        const item = { content: alert.content, time: alert.ts, source: '提醒中心', important: 1 };
        state.alertData = { item, res: alert.payload };
        openModal('newsModal');
        renderNewsImpact(alert.payload, item);
      } else {
        renderSystemAlert(alert);
      }
    });

    $('#newsList').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-analyze]');
      const itemEl = e.target.closest('[data-news]');
      if (!itemEl) return;
      const idx = Number((btn || itemEl).dataset.analyze ?? itemEl.dataset.news);
      const item = state.news[idx];
      if (item) openNews(item);
    });

    els.tape.addEventListener('click', (e) => {
      const el = e.target.closest('[data-code]');
      if (el) switchSymbol(el.dataset.code);
    });

    $('#providerChips').addEventListener('click', (e) => {
      const chip = e.target.closest('.chip');
      if (!chip) return;
      $$('#providerChips .chip').forEach((c) => c.classList.remove('active'));
      chip.classList.add('active');
      if (chip.dataset.base) $('#setBaseUrl').value = chip.dataset.base;
      if (chip.dataset.model) $('#setModel').value = chip.dataset.model;
      $('#setModel').placeholder = chip.dataset.model ? '' : '填写推理接入点 ID';
    });

    $('#keyHint').addEventListener('click', async (e) => {
      if (!e.target.closest('#btnClearKey')) return;
      try {
        const s = await api('/api/settings', { method: 'POST', body: JSON.stringify({ llm: { api_key: '__clear__' } }) });
        if (state.meta) {
          state.meta.settings = s;
          state.meta.llm_ready = false;
        }
        setMode();
        $('#keyHint').textContent = '已清除。未配置 Key 时使用本地规则判读。';
        toast('API Key 已清除');
      } catch (err) {
        toast(`清除失败：${err.message}`);
      }
    });

    $('#btnSaveSettings').addEventListener('click', () => saveSettings(false));

    $('#btnGenToken').addEventListener('click', async () => {
      try {
        const res = await api('/api/alerts/token', { method: 'POST', body: '{}' });
        $('#setIngestToken').value = res.token || '';
        if (state.meta && state.meta.settings && state.meta.settings.alerts) {
          state.meta.settings.alerts.ingest_token = res.token || '';
        }
        toast('接入 Token 已生成');
      } catch (err) {
        toast(`生成失败：${err.message}`);
      }
    });

    $('#setIngestToken').addEventListener('click', (e) => e.target.select());

    $('#btnTestWebhook').addEventListener('click', async () => {
      const box = $('#webhookResult');
      box.className = 'test-result';
      box.textContent = '保存配置并测试…';
      const saved = await saveSettings(true);
      if (!saved) {
        box.textContent = '配置保存失败';
        box.classList.add('fail');
        return;
      }
      try {
        const res = await api('/api/alerts/test-webhook', { method: 'POST', body: '{}' });
        if (res.ok) {
          box.textContent = 'Webhook 发送成功';
          box.classList.add('ok');
        } else {
          box.textContent = `Webhook 失败：${res.error || '未知错误'}`;
          box.classList.add('fail');
        }
      } catch (err) {
        box.textContent = `Webhook 失败：${err.message}`;
        box.classList.add('fail');
      }
    });

    $('#btnTestClose').addEventListener('click', async () => {
      try {
        const res = await api('/api/alerts/test-close', { method: 'POST', body: '{}' });
        closeModal('settingsModal');
        if (res.alert) renderSystemAlert(res.alert);
        toast('已发送测试收盘提示');
      } catch (err) {
        toast(`测试收盘失败：${err.message}`);
      }
    });

    $('#btnTestEtf').addEventListener('click', async () => {
      try {
        const res = await api('/api/alerts/test-etf', { method: 'POST', body: '{}' });
        closeModal('settingsModal');
        if (res.alert) renderSystemAlert(res.alert);
        toast('已生成 ETF 提醒示例');
      } catch (err) {
        toast(`测试 ETF 失败：${err.message}`);
      }
    });

    $('#btnTest').addEventListener('click', async () => {
      const box = $('#testResult');
      box.className = 'test-result';
      box.textContent = '保存配置并测试中…';
      const ok = await saveSettings(true);
      if (!ok) { box.textContent = '配置保存失败'; box.classList.add('fail'); return; }
      if (!((state.meta.settings.llm || {}).has_key)) {
        box.textContent = '尚未填写 API Key';
        box.classList.add('fail');
        return;
      }
      try {
        const res = await api('/api/settings/test', { method: 'POST', body: '{}' });
        if (res.ok) {
          box.textContent = `连接正常：${res.reply || 'OK'}`;
          box.classList.add('ok');
        } else {
          box.textContent = `连接失败：${res.error || '未知错误'}`;
          box.classList.add('fail');
        }
      } catch (err) {
        box.textContent = `连接失败：${err.message}`;
        box.classList.add('fail');
      }
    });

    $$('.modal').forEach((modal) => {
      modal.addEventListener('click', (e) => {
        if (e.target === modal) closeModal(modal.id);
      });
      const closeBtn = modal.querySelector('.modal-close');
      if (closeBtn) closeBtn.addEventListener('click', () => closeModal(modal.id));
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        $$('.modal.open').forEach((m) => closeModal(m.id));
        const card = $('#alertCard');
        if (card) card.classList.remove('show');
      }
    });

    els.autoRefresh.addEventListener('change', () => {
      clearInterval(state.autoTimer);
      state.autoTimer = null;
      if (els.autoRefresh.checked) {
        state.autoTimer = setInterval(() => {
          loadTape();
          loadAnalysis(true);
        }, 60000);
      }
    });

    let resizeTimer = null;
    window.addEventListener('resize', () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        Object.values(state.charts).forEach((c) => c.resize());
      }, 160);
    });

    const navLinks = $$('.section-nav a');
    let navPreferred = null;
    let navClickUntil = 0;
    const setActiveNav = (active) => {
      navLinks.forEach((a) => a.classList.toggle('active', a === active));
    };
    const updateNav = () => {
      if (performance.now() < navClickUntil) {
        const clicked = navLinks.find((a) => a.getAttribute('href') === navPreferred);
        if (clicked) {
          setActiveNav(clicked);
          return;
        }
      }
      const y = window.scrollY + 120;
      let active = navLinks[0];
      let bestTop = -Infinity;
      navLinks.forEach((a) => {
        const el = document.querySelector(a.getAttribute('href'));
        if (!el) return;
        const top = el.getBoundingClientRect().top + window.scrollY;
        if (top > y) return;
        if (top > bestTop + 2) {
          bestTop = top;
          active = a;
        } else if (Math.abs(top - bestTop) <= 2 && a.getAttribute('href') === navPreferred) {
          active = a;
        }
      });
      setActiveNav(active);
    };
    navLinks.forEach((a) => {
      a.addEventListener('click', (e) => {
        const href = a.getAttribute('href');
        const target = document.querySelector(href);
        if (target) {
          e.preventDefault();
          navPreferred = href;
          navClickUntil = performance.now() + 1000;
          setActiveNav(a);
          history.pushState(null, '', href);
          const targetTop = target.getBoundingClientRect().top + window.scrollY - 100;
          target.scrollIntoView({ behavior: 'smooth', block: 'start' });
          // Some embedded browsers suppress smooth scrolling.  If the page
          // did not move, jump directly so the clicked section is really shown.
          setTimeout(() => {
            if (Math.abs(window.scrollY - targetTop) > 24) {
              const prev = document.documentElement.style.scrollBehavior;
              document.documentElement.style.scrollBehavior = 'auto';
              document.scrollingElement.scrollTop = targetTop;
              document.documentElement.style.scrollBehavior = prev;
            }
          }, 500);
        }
      });
    });
    window.addEventListener('scroll', updateNav, { passive: true });
    updateNav();
  }
})();
