// ============================================================================
// VARIÁVEIS GLOBAIS
// ============================================================================
window.tvChart           = window.tvChart       || null;
window.candleSeries      = window.candleSeries  || null;
window.ema20Series       = window.ema20Series   || null;
window.bbUpperSeries     = window.bbUpperSeries || null;
window.bbLowerSeries     = window.bbLowerSeries || null;
window.pnlChart          = window.pnlChart      || null;
window.prevPrice         = window.prevPrice     || null;
window.candles           = window.candles       || [];
window.chartType         = window.chartType     || 'candle'; // 'candle' | 'line'
window.tp1Line           = null;
window.tp2Line           = null;
window.stopLine          = null;
window.activeTradeLevels = null;

// ============================================================================
// API BASE URL
// window.location.port é truthy quando há porta (dev local) → URL relativa.
// Em produção sem porta explícita → endereço absoluto.
// ============================================================================
const API = window.location.port ? '' : 'http://localhost:5000';

// ============================================================================
// MARKET BAR
// ============================================================================
const _miCache = { data: null, fetchedAt: 0 };

async function fetchMarketBar() {
    const now = Date.now();
    if (_miCache.data && now - _miCache.fetchedAt < 30_000) {
        renderMarketBar(_miCache.data);
        return;
    }
    try {
        const res  = await fetch(`${API}/api/market`);
        const data = await res.json();
        _miCache.data      = data;
        _miCache.fetchedAt = Date.now();
        renderMarketBar(data);
    } catch (e) { console.warn("[MarketBar] erro:", e); }
}

function renderMarketBar(mi) {
    const set = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = (val != null && val !== "") ? val : "--";
    };
    set("orderbookPressure", mi.buy_pressure  != null ? `${mi.buy_pressure}%`                               : null);
    set("fearGreed",         mi.fear_greed);
    set("whaleActivity",     mi.whale_activity);
    set("trendStatus",       mi.trend);
    set("volumeRatio",       mi.volume_ratio  != null ? `${parseFloat(mi.volume_ratio).toFixed(2)}x`        : null);
    set("momentumStatus",    mi.momentum);
}

// ============================================================================
// NAVEGAÇÃO POR ABAS
// ============================================================================
function switchTab(event, tabId) {
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active-content'));
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    const targetTab = document.getElementById(tabId);
    if (targetTab) {
        targetTab.classList.add('active-content');
        event.currentTarget.classList.add('active');
    }
    if (tabId === 'tab-dashboard') {
        const chartEl = document.getElementById('tvChart');
        if (chartEl && window.chartInstance && typeof window.chartInstance.applyOptions === 'function') {
            try { window.chartInstance.applyOptions({ width: chartEl.clientWidth, height: chartEl.clientHeight }); }
            catch (e) { console.warn("Erro ao ajustar gráfico:", e); }
        }
    }
    if (tabId === 'tab-history') {
        setTimeout(() => buildPnlChart(window._lastHistory || []), 60);
    }
}

// ============================================================================
// GRÁFICO — TOGGLE CANDLE / LINHA
// ============================================================================
function initChart() {
    const el = document.getElementById("tvChart");
    if (!el || window.chartInstance) return;

    window.chartInstance = LightweightCharts.createChart(el, {
        width:  el.clientWidth  || 800,
        height: el.clientHeight || 600,
        layout: { background: { type: "solid", color: "#0d1320" }, textColor: "#d1d4dc" },
        grid:   { vertLines: { color: "#1e2633" }, horzLines: { color: "#1e2633" } },
        crosshair: {
            mode: LightweightCharts.CrosshairMode.Normal,
            vertLine: { color: '#00d4ff', labelBackgroundColor: '#0d1320' },
            horzLine: { color: '#00d4ff', labelBackgroundColor: '#0d1320' },
        },
        rightPriceScale: { borderColor: '#1e2633' },
        timeScale:       { borderColor: '#1e2633', timeVisible: true, secondsVisible: false },
    });

    _createMainSeries();
    window.ema20Series   = window.chartInstance.addLineSeries({ color: "#f0a500", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    window.bbUpperSeries = window.chartInstance.addLineSeries({ color: "rgba(74,144,217,.5)", lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false });
    window.bbLowerSeries = window.chartInstance.addLineSeries({ color: "rgba(74,144,217,.5)", lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false });

    new ResizeObserver(entries => {
        const { width, height } = entries[0].contentRect;
        window.chartInstance.applyOptions({ width, height });
    }).observe(el);

    window.chartInstance.timeScale().fitContent();
    _renderToggleBtn();
}

function _createMainSeries() {
    if (window.chartType === 'line') {
        window.candleSeries = window.chartInstance.addLineSeries({
            color: '#00d4ff', lineWidth: 2,
            crosshairMarkerVisible: true, crosshairMarkerRadius: 4,
            priceLineColor: '#00d4ff', lastValueVisible: true,
        });
    } else {
        window.candleSeries = window.chartInstance.addCandlestickSeries({
            upColor: '#00ff88', downColor: '#ff3e6c',
            borderUpColor: '#00ff88', borderDownColor: '#ff3e6c',
            wickUpColor: '#00ff88', wickDownColor: '#ff3e6c',
        });
    }
}

function toggleChartType() {
    if (!window.chartInstance) return;
    if (window.candleSeries) {
        try { window.chartInstance.removeSeries(window.candleSeries); } catch(e) {}
        window.candleSeries = null;
    }
    window.chartType = window.chartType === 'candle' ? 'line' : 'candle';
    _createMainSeries();
    _renderToggleBtn();
    // drawTradeLevels chamado dentro de updateChart, depois de setData
    if (window.candles && window.candles.length) {
        updateChart(window.candles, window._lastHistory || []);
    }
}

function _renderToggleBtn() {
    const isCandle = window.chartType === 'candle';
    let btn = document.getElementById('chartToggleBtn');
    if (!btn) {
        btn = document.createElement('button');
        btn.id = 'chartToggleBtn';
        btn.onclick = toggleChartType;
        btn.style.cssText = `
            background:transparent; border:1px solid var(--border,#1e2d45);
            border-radius:4px; color:var(--text2,#5a7090); font-size:10px;
            font-weight:700; padding:3px 9px; cursor:pointer; letter-spacing:1px;
            transition:all .2s; margin-left:8px;
        `;
        btn.onmouseenter = () => { btn.style.color = 'var(--cyan,#00d4ff)'; btn.style.borderColor = 'var(--cyan,#00d4ff)'; };
        btn.onmouseleave = () => { btn.style.color = 'var(--text2,#5a7090)'; btn.style.borderColor = 'var(--border,#1e2d45)'; };
        const chartHdr = document.querySelector('.chart-card .card-header, .chart-card .card-title, #tvChart')
            ?.parentElement?.querySelector('[class*="header"], [class*="title"]');
        if (chartHdr) chartHdr.appendChild(btn);
        else {
            const tvEl = document.getElementById('tvChart');
            if (tvEl?.parentElement) tvEl.parentElement.insertBefore(btn, tvEl);
        }
    }
    btn.textContent = isCandle ? '📈 Linha' : '🕯️ Candle';
    btn.title = isCandle ? 'Mudar para gráfico de linha' : 'Mudar para gráfico de velas';
}

// ============================================================================
// INDICADORES TÉCNICOS (client-side para o gráfico)
// ============================================================================
function calcEMA(data, period) {
    if (!data || data.length === 0) return [];
    const k = 2 / (period + 1);
    let ema = data[0].value;
    return data.map((p, i) => {
        ema = i === 0 ? p.value : p.value * k + ema * (1 - k);
        return { time: p.time, value: parseFloat(ema.toFixed(4)) };
    });
}

function calcBB(data, period = 20) {
    const upper = [], lower = [];
    for (let i = 0; i < data.length; i++) {
        if (i < period - 1) continue;
        const win  = data.slice(i - period + 1, i + 1).map(p => p.value);
        const mean = win.reduce((a, b) => a + b, 0) / period;
        const std  = Math.sqrt(win.reduce((a, b) => a + (b - mean) ** 2, 0) / period);
        upper.push({ time: data[i].time, value: parseFloat((mean + 2 * std).toFixed(4)) });
        lower.push({ time: data[i].time, value: parseFloat((mean - 2 * std).toFixed(4)) });
    }
    return { upper, lower };
}

// ============================================================================
// MARCADORES BUY/SELL
// ============================================================================
function buildMarkers(history, candleData) {
    if (!history || !history.length || !candleData || !candleData.length) return [];
    const minT = candleData[0].t || 0;
    const maxT = candleData[candleData.length - 1].t || Infinity;
    const snap  = (ts) => Math.floor(Math.floor(new Date(ts + ' UTC').getTime() / 1000) / 300) * 300;
    const markers = [], seen = new Set();
    history.forEach(r => {
        const side = (r.Side || '').toUpperCase();
        if (side !== 'BUY' && side !== 'SELL') return;
        const t = snap(r.Timestamp || '');
        if (!t || t < minT || t > maxT) return;
        const key = `${side}-${t}`;
        if (seen.has(key)) return;
        seen.add(key);
        const price    = parseFloat(r.Price || 0);
        const pnlUsd   = r['PnL$'] ? parseFloat(r['PnL$'].replace('+', '')) : null;
        const isBuy    = side === 'BUY';
        const pnlLabel = pnlUsd !== null ? ` ${pnlUsd >= 0 ? '+' : ''}$${pnlUsd.toFixed(2)}` : '';
        markers.push({
            time: t, position: isBuy ? 'belowBar' : 'aboveBar',
            color: isBuy ? '#00ff88' : '#ff3e6c', shape: isBuy ? 'arrowUp' : 'arrowDown',
            text: isBuy
                ? `BUY $${price.toFixed(2)}`
                : `SELL $${price.toFixed(2)}${pnlLabel} [${r.Reason || ''}]`,
            size: 1,
        });
    });
    return markers.sort((a, b) => a.time - b.time);
}

// ============================================================================
// NÍVEIS DE TRADE (TP / STOP)
// ============================================================================
function clearTradeLevels() {
    if (!window.candleSeries) return;
    try {
        if (window.tp1Line)  window.candleSeries.removePriceLine(window.tp1Line);
        if (window.tp2Line)  window.candleSeries.removePriceLine(window.tp2Line);
        if (window.stopLine) window.candleSeries.removePriceLine(window.stopLine);
    } catch (e) {}
    window.tp1Line = window.tp2Line = window.stopLine = null;
}

function drawTradeLevels() {
    if (!window.activeTradeLevels || !window.candleSeries) return;
    clearTradeLevels();
    const lv = window.activeTradeLevels;
    window.tp1Line = window.candleSeries.createPriceLine({
        price: lv.tp1,  title: 'TP1',  lineWidth: 1, color: 'rgba(0,255,136,0.7)', axisLabelVisible: true,
    });
    window.tp2Line = window.candleSeries.createPriceLine({
        price: lv.tp2,  title: 'TP2',  lineWidth: 1, color: 'rgba(0,255,136,0.4)', axisLabelVisible: true,
    });
    window.stopLine = window.candleSeries.createPriceLine({
        price: lv.stop, title: 'STOP', lineWidth: 1, color: 'rgba(255,62,108,0.7)', axisLabelVisible: true,
    });
}

function updateChart(data, history) {
    if (!data || data.length === 0) return;
    if (!window.chartInstance) initChart();
    const lineData  = data.map(c => ({ time: c.t, value: c.c }));
    const ema20Data = calcEMA(lineData, 20);
    const { upper, lower } = calcBB(lineData, 20);
    if (window.candleSeries) {
        window.candleSeries.setData(
            window.chartType === 'candle'
                ? data.map(c => ({ time: c.t, open: c.o, high: c.h, low: c.l, close: c.c }))
                : lineData
        );
        window.candleSeries.setMarkers(buildMarkers(history || [], data));
    }
    if (window.ema20Series)   window.ema20Series.setData(ema20Data);
    if (window.bbUpperSeries) window.bbUpperSeries.setData(upper);
    if (window.bbLowerSeries) window.bbLowerSeries.setData(lower);
    drawTradeLevels(); // sempre após setData
    window.chartInstance.timeScale().fitContent();
}

// ============================================================================
// PnL BAR CHART
// ============================================================================
function buildPnlChart(history) {
    const canvas = document.getElementById('pnlCanvas');
    if (!canvas) return;
    const sells  = history.filter(r => r.Side === 'SELL').slice(-20);
    const labels = sells.map(r => r.Timestamp ? r.Timestamp.slice(11, 16) : '');
    const vals   = sells.map(r => parseFloat((r['PnL$'] || '0').replace('+', '')) || 0);
    const colors = vals.map(v => v >= 0 ? 'rgba(0,255,136,0.7)' : 'rgba(255,62,108,0.7)');
    if (window.pnlChart) window.pnlChart.destroy();
    window.pnlChart = new Chart(canvas, {
        type: 'bar',
        data: { labels, datasets: [{ data: vals, backgroundColor: colors, borderWidth: 0 }] },
        options: {
            responsive: true, maintainAspectRatio: false,
            plugins: { legend: { display: false } },
            scales: {
                x: { ticks: { color: '#5a7090', font: { size: 9 }, maxRotation: 0 }, grid: { color: 'rgba(30,45,69,0.15)' } },
                y: { ticks: { color: '#5a7090', font: { size: 9 } },                 grid: { color: 'rgba(30,45,69,0.15)' } },
            },
        },
    });
}

// ============================================================================
// FORMATADORES
// ============================================================================
function fmt(v, decimals = 2, prefix = '') {
    if (v === null || v === undefined) return '—';
    return `${prefix}${v >= 0 ? '+' : ''}${v.toFixed(decimals)}`;
}
function fmtUsd(v) {
    if (v === null || v === undefined) return '—';
    return `${v >= 0 ? '+' : '-'}$${Math.abs(v).toFixed(2)}`;
}
function setColor(el, val) {
    if (!el) return;
    el.classList.remove('pos', 'neg', 'glow-yellow');
    if (val > 0)      el.classList.add('pos');
    else if (val < 0) el.classList.add('neg');
}
function dot(id, on) {
    const el = document.getElementById(id); if (!el) return;
    el.classList.toggle('dot-on',  !!on);
    el.classList.toggle('dot-off', !on);
}

// ============================================================================
// FUNÇÕES DE SINAL — fora do updateUI para reutilização e testabilidade
// ============================================================================

/**
 * Calcula o score híbrido 0–100.
 * BUG CORRIGIDO: bloco de penalidades existia duplicado no código original,
 * causando dupla aplicação. Agora está centralizado aqui, chamado uma só vez.
 */
function calcScoreHibrido(rawScore, ind, data) {
    let score = (rawScore ?? 0) * 10;

    // Bônus
    if (data.impulse)                 score += 15;
    if ((ind.macd_hist ?? 0) > 0)    score += 15;
    if (data.structure === 'bullish') score += 10;
    if ((ind.rsi ?? 100) < 45)       score += 10;

    // Penalidades (aplicadas UMA única vez)
    const isTrendSafe      = (data.price ?? 0) > (ind.ema200 ?? 0);
    const isVolatilitySafe = (ind.atr_pct ?? 0) > 0.1 && (ind.atr_pct ?? 0) < 2.0;

    if (!isTrendSafe)      score *= 0.5;
    if (!isVolatilitySafe) score -= 30;

    return Math.max(0, Math.min(100, score));
}

/**
 * Determina o sinal de entrada: 'ENTRY_READY' | 'WAIT' | 'NO_TRADE'
 * BUG CORRIGIDO: isEntryReady era usada em updateUI sem ser declarada → ReferenceError.
 * Agora retornada por essa função e usada onde necessário.
 */
function calcSignal(rawScore, ind, data) {
    const macdBull   = (ind.macd_hist ?? 0) > 0 && (ind.macd ?? 0) > (ind.macd_signal ?? 0);
    const rsiOk      = (ind.rsi ?? 0) >= 30 && (ind.rsi ?? 0) <= 55;
    const entryReady = rawScore >= 3.5 && data.impulse && macdBull && rsiOk && data.structure === 'bullish';
    if (entryReady)      return 'ENTRY_READY';
    if (rawScore >= 2.5) return 'WAIT';
    return 'NO_TRADE';
}

/** Renderiza os valores MACD no painel. */
function renderMACD(ind) {
    const setEl = (id, val, cls) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = val ?? '—';
        if (cls) el.className = 'ind-val ' + cls;
    };
    const hist    = ind.macd_hist ?? 0;
    const histCls = hist > 0 ? 'pos' : hist < 0 ? 'neg' : '';
    setEl('macdVal',       ind.macd        != null ? ind.macd.toFixed(4)        : '—');
    setEl('macdSignalVal', ind.macd_signal != null ? ind.macd_signal.toFixed(4) : '—');
    setEl('macdHistVal',   ind.macd_hist   != null ? hist.toFixed(4)            : '—', histCls);
}

// ============================================================================
// ATUALIZAÇÃO DA UI
// ============================================================================
function updateUI(data) {
    const price  = data.price || 0;
    const ind    = data.indicators || {};
    const s      = data.stats || {};
    const rev    = data.reversal_score || { score: 0, max: 5, reasons: [] };
    const rawScore = rev.score ?? 0;

    const set = (id, txt, val) => {
        const el = document.getElementById(id);
        if (el) { el.textContent = txt; if (val !== undefined) setColor(el, val); }
    };

    // ── Preço no header ───────────────────────────────────────────────────────
    const hPrice  = document.getElementById('hPrice');
    const hChange = document.getElementById('hChange');
    if (hPrice) hPrice.textContent = price ? `$${price.toFixed(2)}` : '—';
    if (window.prevPrice && price && hChange) {
        const chg = ((price - window.prevPrice) / window.prevPrice) * 100;
        hChange.textContent = `${chg >= 0 ? '+' : ''}${chg.toFixed(3)}%`;
        hChange.className = 'eth-change ' + (chg >= 0 ? 'pos' : 'neg');
    }
    window.prevPrice = price;

    // ── Ticker 24h (dados do /api/state → data.market) ────────────────────────
    if (data.market) {
        const m = data.market;
        const tChange = document.getElementById('tickerChange');
        if (tChange) {
            const chg = m.change_24h ?? 0;
            tChange.textContent = `${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%`;
            tChange.style.color = chg >= 0 ? 'var(--green)' : 'var(--red)';
        }
        const tIndex = document.getElementById('tickerIndex');
        if (tIndex) tIndex.textContent = m.index_price
            ? `$${m.index_price.toLocaleString('en-US', { minimumFractionDigits: 2 })}` : '--';
        const tHigh = document.getElementById('tickerHigh');
        if (tHigh) tHigh.textContent = m.high_24h
            ? `$${m.high_24h.toLocaleString('en-US', { minimumFractionDigits: 2 })}` : '--';
        const tLow = document.getElementById('tickerLow');
        if (tLow) tLow.textContent = m.low_24h
            ? `$${m.low_24h.toLocaleString('en-US', { minimumFractionDigits: 2 })}` : '--';
        const tVol = document.getElementById('tickerVol');
        if (tVol) tVol.textContent = m.vol_eth ? `${m.vol_eth}K` : '--';
    }

    // ── Stats gerais ──────────────────────────────────────────────────────────
    set('hToday',      fmtUsd(s.today_pnl_usd), s.today_pnl_usd);
    set('hMonth',      fmtUsd(s.month_pnl_usd), s.month_pnl_usd);
    set('hTotal',      fmtUsd(s.total_pnl_usd), s.total_pnl_usd);
    set('hBalance',    `$${(data.balance || 0).toFixed(2)}`);
    set('todayPnl',    fmtUsd(s.today_pnl_usd), s.today_pnl_usd);
    set('wins',        s.wins         ?? '—');
    set('losses',      s.losses       ?? '—');
    set('totalTrades', s.total_trades ?? '—');
    set('winRate',     s.win_rate != null ? `${s.win_rate}%` : '—');

    const wrBarEl = document.getElementById('wrBar');
    if (wrBarEl) wrBarEl.style.width = `${s.win_rate || 0}%`;

    const bal = data.balance || 0;
    set('balance', `$${bal.toFixed(2)}`);
    const sRiskEl    = document.getElementById('s_risk');
    const capTradeEl = document.getElementById('capTrade');
    if (capTradeEl && sRiskEl)
        capTradeEl.textContent = `$${(bal * parseFloat(sRiskEl.value) / 100).toFixed(2)}`;

    // ── Badge LIVE/DEMO ───────────────────────────────────────────────────────
    const badge   = document.getElementById('modeBadge');
    const connDot = document.getElementById('connDot');
    if (badge && connDot) {
        if (data.demo_mode) {
            badge.textContent = 'DEMO'; badge.className = 'demo-badge';
            connDot.className = 'conn-dot conn-off';
        } else {
            badge.textContent = 'LIVE'; badge.className = 'live-badge';
            connDot.className = 'conn-dot conn-on';
        }
    }
    const lastUpdEl = document.getElementById('lastUpd');
    if (data.last_updated && lastUpdEl)
        lastUpdEl.textContent = `atualizado: ${new Date(data.last_updated).toLocaleTimeString('pt-BR')}`;

    // ── Posições abertas ──────────────────────────────────────────────────────
    const positions = data.positions || {};
    const posKeys   = Object.keys(positions);
    const firstPos  = Object.values(positions)[0];

    if (firstPos) {
        window.activeTradeLevels = {
            tp1:  firstPos.buy_price * 1.01,
            tp2:  firstPos.buy_price * 1.02,
            stop: firstPos.stop_price,
        };
    } else {
        window.activeTradeLevels = null;
        clearTradeLevels();
    }

    set('posCount', posKeys.length);
    const posContainer = document.getElementById('posContainer');
    if (posContainer) {
        posContainer.innerHTML = posKeys.length === 0
            ? '<div class="pos-empty"><i class="bi bi-inbox" style="font-size:20px;display:block;margin-bottom:6px;"></i>Sem posição aberta</div>'
            : posKeys.map(sym => {
                const p        = positions[sym];
                const pnlPct   = p.pnl_pct || 0;
                const pnlUsd   = p.pnl_usd || 0;
                const isPos    = pnlPct >= 0;
                const bp       = p.buy_price || 0;
                const cp       = p.current_price || bp;
                const progress = Math.min(100, Math.max(0, ((pnlPct + 1.5) / 3) * 100));
                return `<div class="pos-card">
                  <div class="d-flex justify-content-between align-items-center mb-2">
                    <span class="pos-symbol">${sym}
                      ${p.trailing_active ? '<span class="ms-1" style="font-size:8px;color:var(--cyan);border:1px solid var(--cyan);padding:1px 5px;border-radius:3px;">TRAIL</span>' : ''}
                      ${p.tp_partial_done ? '<span class="ms-1" style="font-size:8px;color:var(--yellow);border:1px solid rgba(255,209,102,.3);padding:1px 5px;border-radius:3px;">TP✓</span>' : ''}
                    </span>
                    <span class="pos-pnl ${isPos ? 'pos' : 'neg'}">${isPos?'+':''}${pnlPct.toFixed(2)}%</span>
                  </div>
                  <div class="d-flex justify-content-between mb-1" style="font-size:10px;color:var(--text-dim);">
                    <span>Entrada: <b style="color:var(--text)">$${bp.toFixed(2)}</b></span>
                    <span>Atual: <b style="color:var(--text)">$${cp.toFixed(2)}</b></span>
                  </div>
                  <div class="d-flex justify-content-between mb-2" style="font-size:10px;color:var(--text-dim);">
                    <span>Stop: <b style="color:var(--red)">$${(p.stop_price||0).toFixed(2)}</b></span>
                    <span>Qty: <b style="color:var(--text)">${(p.quantity||0).toFixed(5)} ETH</b></span>
                  </div>
                  <div style="height:3px;background:var(--border);border-radius:2px;overflow:hidden;">
                    <div style="height:100%;width:${progress}%;background:${isPos?'var(--green)':'var(--red)'};border-radius:2px;transition:width .5s;"></div>
                  </div>
                </div>`;
            }).join('');
    }

    // ── Indicadores técnicos ──────────────────────────────────────────────────
    set('ema20Val',  ind.ema20  ? `$${ind.ema20.toFixed(2)}`  : '—');
    set('ema50Val',  ind.ema50  ? `$${ind.ema50.toFixed(2)}`  : '—');
    set('ema200Val', ind.ema200 ? `$${ind.ema200.toFixed(2)}` : '—');
    const e50El  = document.getElementById('ema50Val');
    const e200El = document.getElementById('ema200Val');
    if (price && ind.ema50  && e50El)  e50El.className  = 'ind-val ' + (price > ind.ema50  ? 'pos' : 'neg');
    if (price && ind.ema200 && e200El) e200El.className = 'ind-val ' + (price > ind.ema200 ? 'pos' : 'neg');

    if (ind.atr != null) {
        set('atrVal', `$${ind.atr.toFixed(2)} (${ind.atr_pct}%)`);
        const ok       = ind.atr_ok;
        const atrBadge = document.getElementById('atrBadge');
        if (atrBadge) { atrBadge.textContent = ok ? 'OK' : 'LOW'; atrBadge.className = 'atr-badge ' + (ok ? 'atr-ok' : 'atr-low'); }
        dot('fATR', ok);
        set('fATRVal', `${ind.atr_pct}%`);
    }
    if (ind.volume_ok != null) {
        dot('fVol', ind.volume_ok);
        const fVolVal = document.getElementById('fVolVal');
        if (fVolVal) {
            fVolVal.textContent = ind.volume_ok ? `${ind.volume_ratio}x ✓` : `${ind.volume_ratio}x LOW`;
            fVolVal.style.color = ind.volume_ok ? 'var(--green)' : 'var(--red)';
        }
    }
    if (ind.rsi != null) {
        const rsiOk = ind.rsi < 42;
        set('rsiVal', ind.rsi.toFixed(1));
        dot('fRSI', rsiOk);
        const fRSIVal = document.getElementById('fRSIVal');
        if (fRSIVal) { fRSIVal.textContent = ind.rsi.toFixed(1); fRSIVal.style.color = rsiOk ? 'var(--green)' : 'var(--text-dim)'; }
        const needle = document.getElementById('rsiNeedle');
        if (needle) needle.style.left = `${ind.rsi}%`;
    }
    set('bbUpper', ind.bb_upper ? `$${ind.bb_upper.toFixed(1)}` : '—');
    set('bbMid',   ind.bb_mid   ? `$${ind.bb_mid.toFixed(1)}`   : '—');
    set('bbLower', ind.bb_lower ? `$${ind.bb_lower.toFixed(1)}` : '—');
    const bbBandsVal = document.getElementById('bbBandsVal');
    if (bbBandsVal && ind.bb_upper && ind.bb_lower)
        bbBandsVal.textContent = `${ind.bb_upper.toFixed(1)} / ${ind.bb_lower.toFixed(1)}`;

    if (ind.ema50 && ind.ema200) {
        const mTrend = price > ind.ema50 && ind.ema50 > ind.ema200;
        dot('fMTrend', mTrend); dot('fMWeak', !mTrend);
        set('fMTrendVal', mTrend ? 'EMA50>EMA200' : 'Não');
        set('fMWeakVal',  !mTrend ? 'EMA50≤EMA200' : 'Não');
    }

    // ── MACD ──────────────────────────────────────────────────────────────────
    renderMACD(ind);

    // ── Score híbrido 0–100 ───────────────────────────────────────────────────
    // BUG CORRIGIDO: isTrendSafe e isVolatilitySafe declaradas duas vezes com
    // const → SyntaxError fatal. Penalidades aplicadas duas vezes → score errado.
    // Tudo centralizado em calcScoreHibrido(), chamado uma única vez.
    const scoreHibrido = calcScoreHibrido(rawScore, ind, data);

    const scoreEl = document.getElementById('scoreNum');
    if (scoreEl) {
        scoreEl.innerHTML = `${scoreHibrido.toFixed(0)}<span class="score-denom">/100</span>`;
        scoreEl.className = 'score-num ' + (
            scoreHibrido >= 80 ? 'pos' :
            scoreHibrido >= 50 ? 'glow-yellow' : 'neg'
        );
    }

    // ── Signal badge + card ───────────────────────────────────────────────────
    // BUG CORRIGIDO: isEntryReady usada sem ser declarada → ReferenceError.
    // Agora calculada por calcSignal() e usada localmente.
    const signal  = calcSignal(rawScore, ind, data);
    const sigCard = document.getElementById('signalCard');
    const sigBadge = document.getElementById('signalBadge');
    if (sigCard) sigCard.classList.remove('entry-glow');

    if (sigBadge) {
        if (posKeys.length > 0) {
            sigBadge.textContent = '📌 EM POSIÇÃO';
            sigBadge.className   = 'signal-badge signal-wait';
        } else if (signal === 'ENTRY_READY') {
            sigBadge.textContent = '🚀 ENTRY READY';
            sigBadge.className   = 'signal-badge signal-enter';
            if (sigCard) sigCard.classList.add('entry-glow');
        } else if (signal === 'WAIT') {
            sigBadge.textContent = '⏳ WAIT';
            sigBadge.className   = 'signal-badge signal-wait';
        } else {
            sigBadge.textContent = '❌ NO TRADE';
            sigBadge.className   = 'signal-badge signal-no';
        }
    }

    // ── Barra de força do sinal ───────────────────────────────────────────────
    const strengthEl    = document.getElementById('signalStrength');
    const strengthBarEl = document.getElementById('signalStrengthBar');
    if (strengthEl)    strengthEl.textContent = `${scoreHibrido.toFixed(0)}%`;
    if (strengthBarEl) {
        strengthBarEl.style.width      = `${scoreHibrido}%`;
        strengthBarEl.style.background =
            scoreHibrido >= 80 ? 'linear-gradient(90deg,#00ff88,#00cc6a)' :
            scoreHibrido >= 50 ? 'linear-gradient(90deg,#ffab00,#ff6d00)' :
                                 'linear-gradient(90deg,#ff4569,#cc1a42)';
    }

    // ── Reasons do score ──────────────────────────────────────────────────────
    const reasonsEl = document.getElementById('scoreReasons');
    if (rev.reasons && rev.reasons.length && reasonsEl) {
        reasonsEl.innerHTML = rev.reasons.map(([label, on]) => `
            <div class="score-row">
                <span class="score-item"><span class="score-dot ${on ? 'dot-on' : 'dot-off'}"></span>${label}</span>
                <span style="font-size:10px;color:${on ? 'var(--green)' : 'var(--text-dim)'}">${on ? '✓' : '—'}</span>
            </div>`).join('');
    }

    // ── Gráfico ───────────────────────────────────────────────────────────────
    if (data.candles && data.candles.length > 0) {
        window.candles = data.candles;
        updateChart(window.candles, window._lastHistory || []);
    }
}

// ============================================================================
// HISTÓRICO
// ============================================================================
function updateHistory(history) {
    const tbody = document.getElementById('histBody');
    if (!tbody) return;
    if (!history || history.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text-dim);padding:16px;">Sem histórico</td></tr>';
        return;
    }
    tbody.innerHTML = [...history].slice(0, 50).map(r => {
            const isBuy  = (r.side || r.Side || '') === 'BUY';
            const pnlNum = parseFloat(r.pnl_usd ?? r['PnL$'] ?? 0) || 0;
            const pnlPct = parseFloat(r.pnl_pct ?? r['PnL%'] ?? 0) || 0;
            const color  = pnlNum > 0 ? 'var(--green)' : pnlNum < 0 ? 'var(--red)' : 'var(--text-dim)';
            return `<tr>
                <td style="color:var(--text-dim)">${(r.Timestamp || '').slice(11, 16)}</td>
                <td class="${isBuy ? 'hist-buy' : 'hist-sell'}">${r.Side}</td>
                <td>$${parseFloat(r.Price || 0).toFixed(2)}</td>
                <td style="color:${color}">${r['PnL%'] || ''}</td>
                <td style="color:${color}">${r['PnL$'] || ''}</td>
                <td style="color:var(--text-dim);font-size:10px">${r.Reason || ''}</td>
            </tr>`;
        }).join('');
    }
    const stats = window._lastState?.stats;
    if (stats) {
        const setEl = (id, v) => { const el = document.getElementById(id); if (el) el.innerText = v; };
        setEl('winRateVal',    (stats.win_rate     ?? 0).toFixed(1) + '%');
        setEl('winsVal',        stats.wins         ?? 0);
        setEl('lossesVal',      stats.losses       ?? 0);
        setEl('totalTradesVal', stats.total_trades ?? 0);
    }


// ============================================================================
// API — FETCH STATE
// ============================================================================
async function fetchState() {
    try {
        const [stateRes, histRes] = await Promise.all([
            fetch(`${API}/api/state`),
            fetch(`${API}/api/history`),
        ]);
        const state   = await stateRes.json();
        const histArr = await histRes.json();
        window._lastState   = state;
        window._lastHistory = Array.isArray(histArr) ? histArr : [];
        updateUI(state);
        updateHistory(window._lastHistory);
        const histTab = document.getElementById('tab-history');
        if (histTab && histTab.classList.contains('active-content')) buildPnlChart(window._lastHistory);
        if (window.candles.length && window.candleSeries)
            window.candleSeries.setMarkers(buildMarkers(window._lastHistory, window.candles));
    } catch(e) { console.warn('Erro API:', e); }
}

// ============================================================================
// CREDENCIAIS
// ============================================================================
async function saveAPICredentials() {
    const exchange  = document.getElementById('cfg_exchange')?.value;
    const apiKey    = document.getElementById('apiKey')?.value.trim();
    const apiSecret = document.getElementById('apiSecret')?.value.trim();
    if (!apiKey || !apiSecret) { alert('Preencha a API Key e o Secret!'); return; }
    try {
        const res  = await fetch(`${API}/api/credentials`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ exchange, api_key: apiKey, secret_key: apiSecret }),
        });
        const data = await res.json();
        if (data.ok) alert('✅ ' + data.message);
        else         alert('❌ Erro: ' + data.message);
    } catch(e) { alert('Falha ao conectar: ' + e.message); }
}

async function testConnection() {
    alert('Testando conexão...');
    try {
        const res  = await fetch(`${API}/api/test-connection`);
        const data = await res.json();
        alert(data.ok ? '✅ Conexão OK!' : '❌ Falha: ' + data.message);
    } catch(e) { alert('Erro no teste: ' + e.message); }
}

async function loadApiCredentials() {
    try {
        const res  = await fetch(`${API}/api/credentials`);
        const data = await res.json();
        // BUG CORRIGIDO: servidor refatorado retorna api_key_preview (não a chave completa).
        // Exibimos o preview nos campos para o usuário saber que já existe uma chave salva.
        const keyEl  = document.getElementById('apiKey');
        const secEl  = document.getElementById('apiSecret');
        const exchEl = document.getElementById('cfg_exchange');
        if (data.has_api_key    && keyEl)  keyEl.placeholder  = data.api_key_preview    || '****';
        if (data.has_secret_key && secEl)  secEl.placeholder  = data.secret_key_preview || '****';
        if (exchEl) exchEl.value = data.exchange || 'coinex';
    } catch(e) { console.warn('Nenhuma chave configurada ainda.'); }
}

// ============================================================================
// SLIDERS / CONFIG
// ============================================================================
const sliderMap = {
    stop:      { id: 'v_stop',      suffix: '%' },
    trail_min: { id: 'v_trail_min', suffix: '%' },
    trail_off: { id: 'v_trail_off', suffix: '%' },
    tp_pct:    { id: 'v_tp_pct',    suffix: '%' },
    tp_qty:    { id: 'v_tp_qty',    suffix: '%' },
    risk:      { id: 'v_risk',      suffix: '%' },
};

function syncSlider(key, value) {
    const map = sliderMap[key]; if (!map) return;
    const v  = parseFloat(value);
    const el = document.getElementById(map.id);
    if (el) el.textContent = v.toFixed(key === 'tp_qty' || key === 'risk' ? 0 : 1) + map.suffix;
    if (key === 'risk') {
        const bal   = parseFloat(document.getElementById('balance')?.textContent.replace('$', '')) || 0;
        const capEl = document.getElementById('capTrade');
        if (capEl) capEl.textContent = `$${(bal * v / 100).toFixed(2)}`;
    }
}

async function saveConfig() {
    const g = id => document.getElementById(id);
    const cfg = {
        stop_loss:           parseFloat(g('s_stop')?.value)      / 100,
        min_profit_to_trail: parseFloat(g('s_trail_min')?.value) / 100,
        trailing_stop:       parseFloat(g('s_trail_off')?.value) / 100,
        tp_partial_pct:      parseFloat(g('s_tp_pct')?.value)    / 100,
        tp_partial_qty:      parseFloat(g('s_tp_qty')?.value)    / 100,
        risk_per_trade:      parseFloat(g('s_risk')?.value)      / 100,
    };
    try {
        const res  = await fetch(`${API}/api/config`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(cfg),
        });
        const data = await res.json();
        if (data.ok) {
            const saved = document.getElementById('cfgSaved');
            if (saved) { saved.style.display = 'inline'; setTimeout(() => saved.style.display = 'none', 3000); }
        }
    } catch(e) { alert('Erro ao salvar: ' + e.message); }
}

async function loadConfig() {
    try {
        const res = await fetch(`${API}/api/config`);
        const cfg = await res.json();
        if (!cfg || !Object.keys(cfg).length) return;
        [
            { key: 'stop_loss',           slider: 's_stop',      label: 'v_stop',      mult: 100, dec: 1 },
            { key: 'min_profit_to_trail', slider: 's_trail_min', label: 'v_trail_min', mult: 100, dec: 1 },
            { key: 'trailing_stop',       slider: 's_trail_off', label: 'v_trail_off', mult: 100, dec: 1 },
            { key: 'tp_partial_pct',      slider: 's_tp_pct',    label: 'v_tp_pct',    mult: 100, dec: 1 },
            { key: 'tp_partial_qty',      slider: 's_tp_qty',    label: 'v_tp_qty',    mult: 100, dec: 0 },
            { key: 'risk_per_trade',      slider: 's_risk',      label: 'v_risk',      mult: 100, dec: 0 },
        ].forEach(({ key, slider, label, mult, dec }) => {
            if (cfg[key] == null) return;
            const val  = cfg[key] * mult;
            const slEl = document.getElementById(slider);
            const lbEl = document.getElementById(label);
            if (slEl) slEl.value = val;
            if (lbEl) lbEl.textContent = val.toFixed(dec) + '%';
        });
    } catch(e) { console.warn('Erro config:', e); }
}

// ============================================================================
// BOT STATUS (toggle on/off)
// ============================================================================
async function loadBotStatus() {
    try {
        const res  = await fetch(`${API}/get_bot_status`);
        const data = await res.json();
        const btn  = document.getElementById('btn-bot-toggle');
        if (!btn) return;
        if (data.bot_enabled === 1) {
            btn.innerHTML = '<i class="bi bi-stop-fill"></i> PARAR BOT';
            btn.className = 'btn-bot-header off';
        } else {
            btn.innerHTML = '<i class="bi bi-play-fill"></i> INICIAR BOT';
            btn.className = 'btn-bot-header';
        }
    } catch(e) { console.warn('[botStatus] erro:', e); }
}

async function toggleBot() {
    const btn = document.getElementById('btn-bot-toggle');
    if (!btn) return;
    const isOn     = btn.classList.contains('on');
    const newStatus = isOn ? 0 : 1;
    try {
        const res  = await fetch(`${API}/toggle_bot`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status: newStatus }),
        });
        const data = await res.json();
        if (data.success) {
            btn.textContent = newStatus === 1 ? 'BOT LIGADO' : 'BOT DESLIGADO';
            btn.className   = 'btn-bot-header ' + (newStatus === 1 ? 'on' : 'off');
        }
    } catch(e) { alert('Erro ao alternar bot: ' + e.message); }
}

// ============================================================================
// BOOT — DOMContentLoaded ÚNICO
// BUG CORRIGIDO: havia dois DOMContentLoaded separados (um para loadApiCredentials,
// outro para tudo mais) e window.onload = loadBotStatus sobrepondo o boot.
// Tudo unificado em um único listener.
// ============================================================================
document.addEventListener('DOMContentLoaded', () => {

    // ── Sliders — registrar via addEventListener (sem oninput inline, compatível com CSP)
    const sliderMap = {
        's_stop':      { id: 'v_stop',      suffix: '%', mult: 1 },
        's_trail_min': { id: 'v_trail_min', suffix: '%', mult: 1 },
        's_trail_off': { id: 'v_trail_off', suffix: '%', mult: 1 },
        's_tp_pct':    { id: 'v_tp_pct',    suffix: '%', mult: 1 },
        's_tp_qty':    { id: 'v_tp_qty',    suffix: '%', mult: 1 },
        's_risk':      { id: 'v_risk',      suffix: '%', mult: 1 },
    };
    Object.entries(sliderMap).forEach(([sliderId, cfg]) => {
        const el = document.getElementById(sliderId);
        if (!el) return;
        el.addEventListener('input', () => {
            const key = sliderId.replace('s_', '');
            syncSlider(key.replace('trail_min','trail_min').replace('trail_off','trail_off')
                         .replace('tp_pct','tp_pct').replace('tp_qty','tp_qty'), el.value);
            // Update CSS gradient fill
            const pct = ((el.value - el.min) / (el.max - el.min)) * 100;
            el.style.setProperty('--pct', pct + '%');
        });
        // Init gradient
        const pct = ((el.value - el.min) / (el.max - el.min)) * 100;
        el.style.setProperty('--pct', pct + '%');
    });

    // ── Config save button
    document.getElementById('btnSaveConfig')?.addEventListener('click', saveConfig);

    // ── API Secret toggle eye
    document.getElementById('btnToggleSecret')?.addEventListener('click', () => {
        const f = document.getElementById('apiSecret');
        const i = document.getElementById('secretEyeIcon');
        if (!f) return;
        f.type = f.type === 'password' ? 'text' : 'password';
        if (i) i.className = f.type === 'password' ? 'bi bi-eye' : 'bi bi-eye-slash';
    });


    console.log("Sistema carregando...");

    // 1. LÓGICA DAS ABAS — data-tab + classList (sem display inline)
    const nav = document.getElementById('tabsNav');
    if (nav) {
        nav.addEventListener('click', (event) => {
            const btn = event.target.closest('.tab-btn');
            if (!btn) return;
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            const targetId = btn.getAttribute('data-tab');
            document.querySelectorAll('.tab-content').forEach(tab => {
                tab.classList.toggle('active-content', tab.id === targetId);
            });
            // Lazy: build PnL chart when history tab opens
            if (targetId === 'tab-history' && window._lastHistory) {
                setTimeout(() => buildPnlChart(window._lastHistory), 60);
            }
        });
    }

    // Logout
    document.getElementById('logoutBtn')?.addEventListener('click', () => {
        window.location.href = '/auth/logout';
    });

    // API SETTINGS
    document.getElementById('btnSalvarApi')?.addEventListener('click', saveAPICredentials);
    document.getElementById('btnTestarApi')?.addEventListener('click', testConnection);

    function showFeedback(titulo, mensagem) {
        const modal = document.getElementById('feedbackModal');
        document.getElementById('feedbackTitle').innerText = titulo;
        document.getElementById('feedbackMessage').innerText = mensagem;
        if(modal) modal.style.display = 'flex';
    }

    // 3. 2FA - ATIVAR
// 3. 2FA - ATIVAR (Versão Corrigida)
    const btnAtivar2fa = document.getElementById('btnAtivar2fa');
    if (btnAtivar2fa) {
        btnAtivar2fa.addEventListener('click', async () => {
            const csrf = document.getElementById('csrf_token')?.value || '';
            try {
                const res = await fetch('/auth/setup-2fa', { 
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }
                });
                
                if (!res.ok) throw new Error("Erro setup");
                
                const data = await res.json();
                const qrDiv = document.getElementById("qrCodeContainer");
                
                if (qrDiv) { 
                    qrDiv.innerHTML = ""; 
                    new QRCode(qrDiv, data.uri); 
                }
                
                document.getElementById('modal2fa').style.display = 'flex';
                window.tempSecret = data.secret;
            } catch (e) { 
                // AQUI A MUDANÇA: Substituímos o alert() pelo nosso modal
                showFeedback("Erro", "Falha ao iniciar o 2FA. Tente novamente."); 
            }
        });
    }

    // 4. 2FA - CONFIRMAR
// 4. 2FA - CONFIRMAR (Versão Final com o Feedback Bonito)
    const btnConfirmar = document.getElementById('btnConfirmar2fa');
    if (btnConfirmar) {
        btnConfirmar.addEventListener('click', async () => {
            const code = document.getElementById('confirmCode2fa').value;
            const csrf = document.getElementById('csrf_token')?.value || '';
            try {
                const res = await fetch('/auth/confirm-2fa', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                    body: JSON.stringify({ secret: window.tempSecret, code: code })
                });
                const result = await res.json();
                
                // Fecha o modal do 2FA primeiro
                document.getElementById('modal2fa').style.display = 'none';
                
                if (result.ok) { 
                    showFeedback("Sucesso!", "2FA ATIVADO COM SUCESSO!");
                    setTimeout(() => location.reload(), 2000); // Recarrega depois de 2 segundos
                } else { 
                    showFeedback("Erro", "Código inválido, cupinxa!"); 
                }
            } catch (e) { 
                showFeedback("Erro", "Falha na comunicação com o servidor."); 
            }
        });
    }

    // 5. FECHAR MODAL
    const btnCancelar = document.getElementById('btnCancelarModal');
    if (btnCancelar) {
        btnCancelar.addEventListener('click', () => {
            document.getElementById('modal2fa').style.display = 'none';
        });
    }

    const btnFecharFeedback = document.getElementById('btnFecharFeedback');
    if (btnFecharFeedback) {
    btnFecharFeedback.addEventListener('click', () => {
        document.getElementById('feedbackModal').style.display = 'none';
    });
}
    // ATENÇÃO: adicione id="btnCancelarModal" no botão de fechar do modal no HTML

    // 6. DEMAIS FUNÇÕES DO DASHBOARD (Mantenha o que você tinha)
    setTimeout(initChart, 300);
    loadConfig();
    loadApiCredentials();
    fetchState();
    fetchMarketBar();
    loadBotStatus();
    setInterval(fetchState, 3000);
    setInterval(fetchMarketBar, 15000);
});