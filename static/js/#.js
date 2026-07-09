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

let modalJaExibido = false;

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
    set("orderbookPressure", mi.buy_pressure  != null ? `${mi.buy_pressure}%`                        : null);
    set("fearGreed",         mi.fear_greed);
    set("whaleActivity",     mi.whale_activity);
    set("trendStatus",       mi.trend);
    set("volumeRatio",       mi.volume_ratio  != null ? `${parseFloat(mi.volume_ratio).toFixed(2)}x` : null);
    set("momentumStatus",    mi.momentum);

    // ── Gauges ───────────────────────────────────────────────────────────────
    function _pctToColor(pct) {
        pct = Math.max(0, Math.min(100, pct));
        if (pct <= 33)  return `rgb(255,${Math.round(pct/33*180)},40)`;
        if (pct <= 66)  return `rgb(${Math.round(255-(pct-33)/33*215)},${Math.round(180+(pct-33)/33*55)},40)`;
        return `rgb(40,${Math.round(210+(pct-66)/34*45)},${Math.round(40+(pct-66)/34*80)})`;
    }

    function setGauge(needleId, arcId, pct) {
        pct = Math.max(0, Math.min(100, pct));
        const color  = _pctToColor(pct);
        const needle = document.getElementById(needleId);
        const arc    = document.getElementById(arcId);
        const pivot  = document.getElementById(needleId.replace('Needle','Pivot'));
        if (needle) {
            const deg = -90 + pct * 1.8;
            needle.setAttribute('transform', `rotate(${deg},50,55)`);
            needle.setAttribute('stroke', color);
            needle.style.filter = `drop-shadow(0 0 4px ${color})`;
        }
        if (pivot) {
            pivot.setAttribute('fill', color);
            pivot.style.filter = `drop-shadow(0 0 5px ${color})`;
        }
        if (arc) {
            arc.style.strokeDashoffset = String(126 - (126 * pct / 100));
        }
    }

    function _lookup(map, raw, fallback) {
        if (raw == null) return fallback;
        const n = parseFloat(raw);
        if (!isNaN(n)) return n;
        const key = String(raw).trim().toLowerCase();
        return map[key] ?? fallback;
    }

    // BUY PRESSURE — 0-100 direto
    if (mi.buy_pressure != null)
        setGauge('gaugePressureNeedle','gaugePressureArc', parseFloat(mi.buy_pressure));

    // FEAR/GREED
    const fgMap = {'extreme fear':5,'fear':20,'neutral':50,'greed':80,'extreme greed':95};
    setGauge('gaugeFearNeedle','gaugeFearArc', _lookup(fgMap, mi.fear_greed, 50));

    // WHALE ACTIVITY
    const waMap = {'low':10,'normal':40,'moderate':50,'high':75,'very high':90,'extreme':100};
    setGauge('gaugeWhaleNeedle','gaugeWhaleArc', _lookup(waMap, mi.whale_activity, 40));

    // TREND
    const trMap = {'bearish':5,'slightly bearish':25,'neutral':50,'slightly bullish':75,'bullish':95};
    setGauge('gaugeTrendNeedle','gaugeTrendArc', _lookup(trMap, mi.trend, 50));

    // VOL RATIO — escala log: 1x=33%, 3x=66%, 10x+=100%
    if (mi.volume_ratio != null) {
        const vr  = parseFloat(mi.volume_ratio);
        const pct = vr <= 1   ? (vr * 33)
                  : vr <= 3   ? (33 + (vr-1)/2 * 33)
                  : vr <= 10  ? (66 + (vr-3)/7 * 34)
                  : 100;
        setGauge('gaugeVolNeedle','gaugeVolArc', pct);
    }

    // MOMENTUM
    const moMap = {'weak':10,'low':25,'moderate':50,'normal':50,'strong':75,'very strong':90,'extreme':100};
    setGauge('gaugeMomNeedle','gaugeMomArc', _lookup(moMap, mi.momentum, 50));
}

// ============================================================================
// NAVEGAÇÃO POR ABAS — proxy para _glitchSwitch (definido no DOMContentLoaded)
// ============================================================================
function switchTab(event, tabId) {
    if (typeof window._switchToTab === 'function') {
        window._switchToTab(tabId);
        return;
    }
    // fallback direto se glitch ainda não inicializou
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active-content'));
    document.querySelectorAll('.seg-btn').forEach(b => {
        b.classList.toggle('active', b.getAttribute('data-tab') === tabId);
    });
    const targetTab = document.getElementById(tabId);
    if (targetTab) targetTab.classList.add('active-content');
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

    // Aguarda dimensões reais antes de inicializar
    if (el.clientWidth === 0 || el.clientHeight === 0) {
        setTimeout(initChart, 100);
        return;
    }

    window.chartInstance = LightweightCharts.createChart(el, {
        width:  el.clientWidth,
        height: el.clientHeight,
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

    // Força ajuste após render completo
    requestAnimationFrame(() => {
        window.chartInstance.applyOptions({
            width:  el.clientWidth,
            height: el.clientHeight,
        });
        window.chartInstance.timeScale().fitContent();
    });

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
    if (!window.chartInstance) {
        initChart();
        // Chart ainda não está pronto — agenda re-render e sai
        if (!window.chartInstance) {
            setTimeout(() => updateChart(data, history), 200);
            return;
        }
    }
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
    drawTradeLevels();
    if (window.chartInstance) window.chartInstance.timeScale().fitContent();
}

// ============================================================================
// PnL BAR CHART
// ============================================================================
function buildPnlChart(history) {
    const canvas = document.getElementById('pnlCanvas');
    if (!canvas) return;

    // Banco usa side='BUY' em todos os registros — trade fechado = tem exit_reason
    const closed = (history || []).filter(r => r.exit_reason && r.exit_reason !== '').slice(-20);

    if (closed.length === 0) return;

    // Label: data MM-DD do fechamento (closed_at) ou abertura (timestamp)
    const labels = closed.map(r => {
        const ts = r.closed_at || r.timestamp || '';
        return ts.length >= 10 ? ts.slice(5, 10) : '—';
    });
    const vals   = closed.map(r => parseFloat(r.pnl_usd || 0));
    const colors = vals.map(v => v >= 0 ? 'rgba(0,255,136,0.7)' : 'rgba(255,62,108,0.7)');

    if (window.pnlChart) { window.pnlChart.destroy(); window.pnlChart = null; }

    window.pnlChart = new Chart(canvas, {
        type: 'bar',
        data: { labels, datasets: [{ data: vals, backgroundColor: colors, borderWidth: 0 }] },
        options: {
            responsive: true, maintainAspectRatio: false,
            plugins: { legend: { display: false } },
            scales: {
                x: { ticks: { color: '#5a7090', font: { size: 9 }, maxRotation: 0 }, grid: { color: 'rgba(30,45,69,0.15)' } },
                y: { ticks: { color: '#5a7090', font: { size: 9 } }, grid: { color: 'rgba(30,45,69,0.15)' } },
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
    el.classList.remove('glow-green', 'glow-red', 'glow-yellow');
    if (val > 0)      el.classList.add('glow-green');
    else if (val < 0) el.classList.add('glow-red');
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
    const histCls = hist > 0 ? 'glow-green' : hist < 0 ? 'glow-red' : '';
    setEl('macdVal',       ind.macd        != null ? ind.macd.toFixed(4)        : '—');
    setEl('macdSignalVal', ind.macd_signal != null ? ind.macd_signal.toFixed(4) : '—');
    setEl('macdHistVal',   ind.macd_hist   != null ? hist.toFixed(4)            : '—', histCls);
}

// ============================================================================
// FILTROS DINÂMICOS — muda os critérios conforme o modo do Comandante
// ============================================================================
const CMD_COLORS = {
    PUMP:     '#00f0ff',
    REVERSAL: '#7b2ffc',
    BREAKOUT: '#00ff88',
    STANDBY:  '#666',
};

const CMD_PHRASES = {
    PUMP:     '🚀 Foguete! Preparando entrada...',
    REVERSAL: '🔄 Reversão à vista...',
    BREAKOUT: '💥 Rompimento! Vamos!',
    STANDBY:  '😴 Aguardando oportunidade...',
};

// Gradiente da íris: vermelho (0) → amarelo (50) → verde (100), em HSL.
// Saturação e luminosidade sobem com a confiança para reforçar o efeito
// de "intensidade" pedido — confiança baixa fica mais escura/dessaturada,
// confiança alta fica vívida e brilhante.
function confToIrisColor(conf) {
    const c = Math.max(0, Math.min(100, conf ?? 0));
    const hue = (c / 100) * 120;              // 0=vermelho, 60=amarelo, 120=verde
    const sat = 70 + (c / 100) * 30;           // 70% → 100%
    const light = 45 + (c / 100) * 15;         // 45% → 60% (mais vívido no topo)
    return `hsl(${hue.toFixed(0)}, ${sat.toFixed(0)}%, ${light.toFixed(0)}%)`;
}

let _lastCmdMode = null;

function updateCommanderAvatar(cmdMode, cmdConf) {
    const mode  = CMD_COLORS[cmdMode] ? cmdMode : 'STANDBY';
    const color = CMD_COLORS[mode];
    const conf  = Math.max(0, Math.min(100, cmdConf ?? 0));

    const card = document.getElementById('cmdEyeSvg')?.closest('.card');
    if (card) card.style.setProperty('--cmd-color', color);

    // Íris: cor própria por confiança (não usa var(--cmd-color), que é
    // compartilhada com triângulo/órbitas/glow — esses continuam na cor do modo)
    const irisColor = confToIrisColor(conf);
    const irisEl = document.getElementById('cmdEyeIris');
    if (irisEl) {
        irisEl.style.fill = irisColor;
        irisEl.style.filter = `drop-shadow(0 0 ${2 + conf/100*4}px ${irisColor})`;
    }

    // Intensidade geral do avatar (glow do triângulo + camada extra de glow
    // de confiança) escala com a confiança — mantém a cor do modo, só
    // aumenta o brilho. O glow de respiração (cmdEyeGlow) continua com sua
    // própria animação independente por baixo desta camada.
    const glowStrength = 4 + (conf / 100) * 10;       // 4px → 14px de blur no drop-shadow do triângulo
    if (card) card.style.setProperty('--cmd-glow-blur', `${glowStrength.toFixed(1)}px`);

    const confGlowEl = document.getElementById('cmdConfGlow');
    if (confGlowEl) {
        confGlowEl.style.fill = color;
        confGlowEl.setAttribute('opacity', (conf / 100 * 0.35).toFixed(2));
        confGlowEl.setAttribute('r', (18 + conf / 100 * 6).toFixed(1));
    }

    const modeLabel = document.getElementById('cmdModeLabel');
    if (modeLabel) modeLabel.textContent = mode;

    const confVal = document.getElementById('cmdConfVal');
    if (confVal) confVal.textContent = Math.round(conf);

    const phraseEl = document.getElementById('cmdEyePhrase');
    if (phraseEl) phraseEl.textContent = CMD_PHRASES[mode];

    // Efeito glitch na troca de modo — só dispara quando o modo realmente muda
    if (_lastCmdMode !== null && _lastCmdMode !== mode) {
        const svg = document.getElementById('cmdEyeSvg');
        if (svg) {
            svg.style.animation = 'none';
            requestAnimationFrame(() => { svg.style.animation = 'cmdGlitch 0.35s steps(2, end)'; });
        }
    }
    _lastCmdMode = mode;
}

if (!document.getElementById('cmdGlitchStyle')) {
    const style = document.createElement('style');
    style.id = 'cmdGlitchStyle';
    style.textContent = `
        @keyframes cmdGlitch {
            0%   { transform: translate(0,0); filter: hue-rotate(0deg); opacity: 1; }
            20%  { transform: translate(-2px,1px); filter: hue-rotate(60deg); opacity: 0.7; }
            40%  { transform: translate(2px,-1px); filter: hue-rotate(-60deg); opacity: 0.9; }
            60%  { transform: translate(-1px,0); filter: hue-rotate(30deg); opacity: 0.8; }
            80%  { transform: translate(1px,1px); filter: hue-rotate(-30deg); opacity: 1; }
            100% { transform: translate(0,0); filter: hue-rotate(0deg); opacity: 1; }
        }
        @keyframes cmdFloat {
            0%, 100% { transform: translateY(0) rotate(0deg); }
            25%      { transform: translateY(-1.5px) rotate(-0.6deg); }
            50%      { transform: translateY(0.5px) rotate(0deg); }
            75%      { transform: translateY(-1px) rotate(0.6deg); }
        }
        @keyframes cmdGlow {
            0%, 100% { opacity: 0.14; r: 16; }
            50%      { opacity: 0.26; r: 19; }
        }
        @keyframes cmdBlink {
            0%, 92%, 100% { transform: scaleY(1); }
            95%           { transform: scaleY(0.12); }
            97%           { transform: scaleY(0.6); }
        }
        @keyframes cmdIrisPulse {
            0%, 100% { opacity: 1; }
            50%      { opacity: 0.82; }
        }
        @keyframes cmdSparkle {
            0%, 100% { opacity: 0.55; }
            50%      { opacity: 0.95; }
        }
    `;
    document.head.appendChild(style);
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
        hChange.className = 'header-change ' + (chg >= 0 ? 'pos' : 'neg');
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
    set('hBalance',    window._lastBalance != null ? `$${window._lastBalance.toFixed(2)}` : '—');
    set('todayPnl',    fmtUsd(s.today_pnl_usd), s.today_pnl_usd);
    set('wins',        s.wins         ?? '—');
    set('losses',      s.losses       ?? '—');
    set('totalTrades', s.total_trades ?? '—');
    set('winRate',     s.win_rate != null ? `${s.win_rate}%` : '—');

    const wrBarEl = document.getElementById('wrBar');
    if (wrBarEl) wrBarEl.style.width = `${s.win_rate || 0}%`;

    const bal = window._lastBalance ?? 0;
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
        lastUpdEl.textContent = ` ${new Date(data.last_updated).toLocaleTimeString('pt-BR')}`;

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
            ? '<div class="pos-empty">Sem posição aberta</div>'
            : posKeys.map(sym => {
                const p        = positions[sym];
                const pnlPct   = p.pnl_pct || 0;
                const pnlUsd   = p.pnl_usd || 0;
                const isPos    = pnlPct >= 0;
                const bp       = p.buy_price || 0;
                const cp       = p.current_price || bp;
                const progress = Math.min(100, Math.max(0, ((pnlPct + 1.5) / 3) * 100));
                return `<div class="pos-entry">
                  <div style="display:flex;justify-content:space-between;align-items:flex-start;">
                    <div><div class="pos-sym">${sym}</div><div class="pos-mode">${p.mode || '—'}</div></div>
                    <div style="text-align:right;">
                      ${p.trailing_active ? '<span style="color:var(--cyan);font-size:10px;">🧲 TRAIL</span>' : ''}
                      ${p.tp_partial_done ? '<span style="color:var(--yellow);font-size:10px;">💰 TP✓</span>' : ''}
                    </div>
                  </div>
                  <div class="pos-pnl ${isPos ? 'glow-green' : 'glow-red'}">${fmtUsd(pnlUsd)} <span style="font-size:13px;">(${fmt(pnlPct)}%)</span></div>
                  <div class="pos-details">
                    <div class="pos-detail-row"><span>Entrada</span><span>$${bp.toFixed(2)}</span></div>
                    <div class="pos-detail-row"><span>Atual</span><span>$${cp.toFixed(2)}</span></div>
                    <div class="pos-detail-row"><span>Stop</span><span style="color:var(--red);">$${(p.stop_price||0).toFixed(2)}</span></div>
                    <div class="pos-detail-row"><span>Trail</span><span style="color:var(--cyan);">$${(p.trail_price||0).toFixed(2)}</span></div>
                    <div class="pos-detail-row"><span>Qty</span><span>${(p.quantity||0).toFixed(5)} ETH</span></div>
                  </div>
                  <div class="pos-progress-wrap">
                    <div class="pos-progress-label"><span>STOP −1.5%</span><span>TRAIL +1.5%</span></div>
                    <div class="pos-progress-bg"><div class="pos-progress-fill" style="width:${progress}%;background:${isPos?'var(--green)':'var(--red)'};"></div></div>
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
    if (price && ind.ema50  && e50El)  e50El.className  = 'ind-val ' + (price > ind.ema50  ? 'glow-green' : 'glow-red');
    if (price && ind.ema200 && e200El) e200El.className = 'ind-val ' + (price > ind.ema200 ? 'glow-green' : 'glow-red');

    if (ind.atr != null) {
        set('atrVal', `$${ind.atr.toFixed(2)} (${ind.atr_pct}%)`);
        const ok       = ind.atr_ok;
        const atrBadge = document.getElementById('atrBadge');
        if (atrBadge) { atrBadge.textContent = ok ? 'OK' : 'LOW'; atrBadge.className = 'atr-badge ' + (ok ? 'atr-ok' : 'atr-low'); }
    }
    if (ind.rsi != null) {
        const rsiOk = ind.rsi < 42;
        set('rsiVal', ind.rsi.toFixed(1));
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

    // ── Modo do Comandante — card dinâmico ────────────────────────────────────
    // data.comandante = { mode, conf, scores } vindo do mtf_cache.json via /api/state
    const cmd       = data.comandante || {};
    const cmdMode   = cmd.mode   || '—';
    const cmdConf   = cmd.conf   || 0;
    const cmdScores = cmd.scores || { PUMP: 0, REVERSAL: 0 };

    // Painel do Comandante (canto inferior esquerdo)
    const cmdModeEl = document.getElementById('comandanteMode');
    const cmdDescEl = document.getElementById('comandanteDesc');
    if (cmdModeEl) cmdModeEl.textContent = cmdMode;
    if (cmdDescEl) {
        const modeDescs = {
            'PUMP':     'uptrend confirmado em 1h e 15m',
            'REVERSAL': 'macro negativa + exaustão vendedora',
            'STANDBY':  'lateralização — capital preservado',
        };
        cmdDescEl.textContent = modeDescs[cmdMode] || 'aguardando dados...';
    }

    // Avatar do Comandante — modo, confiança, frase (sem indicadores técnicos)
    updateCommanderAvatar(cmdMode, cmdConf);

    // Score principal = confiança do modo ativo
    const scoreEl = document.getElementById('scoreNum');
    if (scoreEl) {
        if (cmdMode === 'STANDBY' || cmdMode === '—') {
            scoreEl.innerHTML = `—<span class="score-denom">/100</span>`;
            scoreEl.className = 'score-num glow-red';
        } else {
            scoreEl.innerHTML = `${cmdConf.toFixed(0)}<span class="score-denom">/100</span>`;
            scoreEl.className = 'score-num ' + (
                cmdConf >= 80 ? 'glow-green' :
                cmdConf >= 45 ? 'glow-yellow' : 'glow-red'
            );
        }
    }

    // Label descritivo do modo
    const scoreModeEl = document.getElementById('scoreModeLabel');
    if (scoreModeEl) {
        const modeLabels = {
            'PUMP':     'UPTREND CONFIRMADO EM 1H E 15M',
            'REVERSAL': 'CORREÇÃO — EXAUSTÃO VENDEDORA',
            'STANDBY':  'LATERALIZAÇÃO — CAPITAL PRESERVADO',
        };
        scoreModeEl.textContent = modeLabels[cmdMode] || 'CONFIANÇA DO MODO ATIVO';
    }

    // Mini scores — destaca o modo ativo, mantém os outros visíveis porém apagados
    const modeColors = { PUMP: 'var(--cyan)', REVERSAL: '#b060ff', STANDBY: '#666' };
    [['PUMP','miniPump'], ['REVERSAL','miniRev'], ['STANDBY','miniStandby']].forEach(([m, cardId]) => {
        const card    = document.getElementById(cardId);
        const valEl   = document.getElementById(cardId + 'Val');
        const isActive = m === cmdMode;
        // STANDBY não tem score numérico — mostra ativo/inativo
        const score   = m === 'STANDBY' ? (isActive ? 100 : 0) : (cmdScores[m] || 0);
        if (card) {
            card.style.borderColor = isActive ? modeColors[m] : 'rgba(0,245,255,.12)';
            card.style.background  = isActive ? 'rgba(0,0,0,.4)' : 'transparent';
            card.style.boxShadow   = isActive ? `0 0 8px ${modeColors[m]}40` : 'none';
        }
        if (valEl) {
            valEl.textContent  = m === 'STANDBY' ? (isActive ? 'ON' : '—') : score.toFixed(0);
            valEl.style.color  = isActive ? modeColors[m] : 'var(--text2)';
            valEl.style.fontWeight = isActive ? '900' : '700';
        }
    });

    // Barra de força = confiança do modo ativo
    const strengthEl    = document.getElementById('signalStrength');
    const strengthBarEl = document.getElementById('signalStrengthBar');
    if (strengthEl)    strengthEl.textContent = `${cmdConf.toFixed(0)}%`;
    if (strengthBarEl) {
        strengthBarEl.style.width      = `${Math.min(cmdConf, 100)}%`;
        strengthBarEl.style.background =
            cmdConf >= 80 ? 'linear-gradient(90deg,#00ff88,#00cc6a)' :
            cmdConf >= 45 ? 'linear-gradient(90deg,#ffab00,#ff6d00)' :
                            'linear-gradient(90deg,#ff4569,#cc1a42)';
    }

    // Signal badge
    const sigCard  = document.getElementById('signalCard');
    const sigBadge = document.getElementById('signalBadge');
    if (sigCard) sigCard.classList.remove('entry-glow');
    if (sigBadge) {
        if (posKeys.length > 0) {
            sigBadge.textContent = '📌 EM POSIÇÃO';
            sigBadge.className   = 'signal-badge signal-wait';
        } else if (cmdMode === 'STANDBY') {
            sigBadge.textContent = '🛡️ STANDBY';
            sigBadge.className   = 'signal-badge signal-no';
        } else if (cmdConf >= 80) {
            sigBadge.textContent = `🚀 ${cmdMode}`;
            sigBadge.className   = 'signal-badge signal-enter';
            if (sigCard) sigCard.classList.add('entry-glow');
        } else if (cmdConf >= 45) {
            sigBadge.textContent = `⏳ ${cmdMode}`;
            sigBadge.className   = 'signal-badge signal-wait';
        } else {
            sigBadge.textContent = '❌ NO TRADE';
            sigBadge.className   = 'signal-badge signal-no';
        }
    }

    // Reasons — só mostra se modo for REVERSAL e tiver reasons do legado
    const reasonsEl = document.getElementById('scoreReasons');
    if (reasonsEl) {
        const rev = data.reversal_score || {};
        if (cmdMode === 'REVERSAL' && rev.reasons && rev.reasons.length) {
            reasonsEl.innerHTML = rev.reasons.map(([label, on]) => `
                <div class="score-row">
                    <span class="score-item"><span class="score-dot ${on ? 'dot-on' : 'dot-off'}"></span>${label}</span>
                    <span style="font-size:10px;color:${on ? 'var(--green)' : 'var(--text2)'}">${on ? '✓' : '—'}</span>
                </div>`).join('');
        } else {
            reasonsEl.innerHTML = '';
        }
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

    // Trades fechados = têm exit_reason preenchido (banco usa side='BUY' em todos os registros)
    const closed = (history || []).filter(r => r.exit_reason && r.exit_reason !== '');

    if (closed.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text2);padding:12px;">Sem histórico de trades fechados</td></tr>';
        return;
    }

    tbody.innerHTML = closed.slice(0, 50).map(r => {
        const pnlUsd    = parseFloat(r.pnl_usd ?? 0);
        const pnlPct    = parseFloat(r.pnl_pct ?? 0);
        const color     = pnlUsd > 0 ? 'var(--green)' : pnlUsd < 0 ? 'var(--red)' : 'var(--text2)';
        const ts        = r.closed_at || r.timestamp || '';
        const hora      = ts.length >= 16 ? ts.slice(11, 16) : '—';
        const pnlPctStr = isNaN(pnlPct) ? '—' : (pnlPct >= 0 ? '+' : '') + pnlPct.toFixed(2) + '%';
        const pnlUsdStr = isNaN(pnlUsd) ? '—' : (pnlUsd >= 0 ? '+' : '') + pnlUsd.toFixed(4);
        const exitColors = { 'TRAIL': 'var(--green)', 'TP_PARTIAL': 'var(--cyan)', 'STOP': 'var(--red)', 'BREAKEVEN': 'var(--text2)' };
        const exitColor  = exitColors[r.exit_reason] || 'var(--text2)';
        const resultLabel = pnlUsd >= 0 ? 'WIN' : 'LOSS';
        const resultColor = pnlUsd >= 0 ? 'var(--green)' : 'var(--red)';

        return `<tr>
            <td style="color:var(--text2)">${hora}</td>
            <td style="color:${resultColor};font-weight:500">${resultLabel}</td>
            <td>$${parseFloat(r.price || 0).toFixed(2)}</td>
            <td style="color:${color}">${pnlPctStr}</td>
            <td style="color:${color}">${pnlUsdStr}</td>
            <td style="color:${exitColor};font-size:10px;font-weight:500">${r.exit_reason || '—'}</td>
        </tr>`;
    }).join('');
}

// ============================================================================
// API — FETCH STATE
// ============================================================================

// ============================================================================
// STATS — aceita snake_case E camelCase do servidor
// ============================================================================

function updateStats(stats) {
    if (!stats) return;
    const setEl = (id, v) => { const el = document.getElementById(id); if (el) el.innerText = v; };

    const winRate  = stats.win_rate     ?? stats.winRate     ?? 0;
    const wins     = stats.wins         ?? 0;
    const losses   = stats.losses       ?? 0;
    const total    = stats.total_trades ?? stats.totalTrades ?? 0;
    const todayPnl = stats.today_pnl_usd ?? 0;
    const monthPnl = stats.month_pnl_usd ?? 0;
    const totalPnl = stats.total_pnl_usd ?? 0;

    const winRateStr  = parseFloat(winRate).toFixed(1) + '%';
    const todayStr    = (todayPnl >= 0 ? '+' : '') + parseFloat(todayPnl).toFixed(2);
    const monthStr    = (monthPnl >= 0 ? '+' : '') + parseFloat(monthPnl).toFixed(2);
    const totalPnlStr = (totalPnl >= 0 ? '+' : '') + parseFloat(totalPnl).toFixed(2);

    // Atualização dos elementos baseados nos IDs do seu HTML
    setEl('wins',         wins);
    setEl('losses',       losses);
    setEl('totalTrades',  total);
    setEl('winRate',      winRateStr);
    
    // Mapeamento correto para os IDs do seu HTML
    setEl('hToday',       todayStr);
    setEl('hMonth',       monthStr);
    setEl('hTotal',       totalPnlStr);

    // Ajuste de cores para os elementos hToday e hMonth
    const todayEl = document.getElementById('hToday');
    if (todayEl) todayEl.style.color = todayPnl >= 0 ? 'var(--green)' : 'var(--red)';
    
    const monthEl = document.getElementById('hMonth');
    if (monthEl) monthEl.style.color = monthPnl >= 0 ? 'var(--green)' : 'var(--red)';
    
    // Ajuste de cor para o Total, caso queira que ele também mude de cor
    const totalEl = document.getElementById('hTotal');
    if (totalEl) totalEl.style.color = totalPnl >= 0 ? 'var(--green)' : 'var(--red)';

    const wrBar = document.getElementById('wrBar');
    if (wrBar) wrBar.style.width = Math.min(parseFloat(winRate), 100) + '%';

    setEl('winRateVal',     winRateStr);
    setEl('winsVal',        wins);
    setEl('lossesVal',      losses);
    setEl('totalTradesVal', total);
}



async function fetchState() {
    try {
        // 1. Adicionamos o /api/balance na lista de chamadas simultâneas
        const [stateRes, histRes, statsRes, balanceRes] = await Promise.all([
            fetch(`${API}/api/state`),
            fetch(`${API}/api/history`),
            fetch(`${API}/api/stats`),
            fetch(`${API}/api/balance`), // Nova chamada isolada
        ]);
        
        const state = await stateRes.json();
        const balanceData = await balanceRes.json(); // Lemos o resultado do saldo
        
        // --- INÍCIO DA LÓGICA DE SEGURANÇA ---
        if (state.api_configured === false) {
            const tabApi = document.getElementById('tab-api');
            if (tabApi && !tabApi.classList.contains('active-content')) {
                _glitchSwitch('tab-api');
            }

            const jaFoiAvisado = sessionStorage.getItem('api_aviso_exibido');
            const modal = document.getElementById('feedbackModal');
            if (modal && modal.style.display !== 'flex' && !jaFoiAvisado) {
                document.getElementById('feedbackTitle').innerText = "CONFIGURAÇÃO NECESSÁRIA";
                document.getElementById('feedbackMessage').innerText = "Você não possui credenciais de API registradas. Configure sua API para começar a operar.";
                modal.style.display = 'flex';
                sessionStorage.setItem('api_aviso_exibido', 'true');
            }
            return; 
        }
        
        sessionStorage.removeItem('api_aviso_exibido');
        // --- FIM DA LÓGICA DE SEGURANÇA ---

        const histArr = await histRes.json();
        const stats = await statsRes.json();
        
        window._lastStats = stats;
        window._lastState = state;
        window._lastHistory = Array.isArray(histArr) ? histArr : [];
        
        // Atualiza saldo ANTES de updateUI para que hBalance seja preenchido corretamente
        if (balanceData && balanceData.balance != null) {
            window._lastBalance = parseFloat(balanceData.balance);
        }

        updateUI(state);
        updateStats(stats);
        updateHistory(window._lastHistory);
        
        const histTab = document.getElementById('tab-history');
        if (histTab && histTab.classList.contains('active-content')) buildPnlChart(window._lastHistory);
        
        if (window.candles.length && window.candleSeries)
            window.candleSeries.setMarkers(buildMarkers(window._lastHistory, window.candles));
            
    } catch(e) { console.warn('Erro API:', e); }
}

// ══════════════════════════════════════════════════════════════════════════════
// 🔬 ATUALIZAÇÃO MTF
// ══════════════════════════════════════════════════════════════════════════════
async function fetchMtf() {
    try {
        const res = await fetch(`${API}/api/mtf`);
        const data = await res.json();

        // REMOVEMOS A TRAVA DO STALE AQUI.
        // Mesmo que stale seja true, vamos preencher os campos.

        const updateField = (id, val, fix = 2) => {
            const el = document.getElementById(id);
            if (el) el.innerText = parseFloat(val).toFixed(fix);
        };

        // Preenchendo os campos do layout MTF existentes
        updateField('mtf_h1_ema50', data.h1_ema50);
        updateField('mtf_h1_ema200', data.h1_ema200);
        updateField('mtf_h1_rsi', data.h1_rsi);
        updateField('mtf_h1_slope', data.h1_slope);
        updateField('mtf_m15_ema20', data.m15_ema20);
        updateField('mtf_m15_ema50', data.m15_ema50);
        updateField('mtf_m15_slope', data.m15_slope);

        // Opcional: tirar o texto de "Aguardando..."
        const statusEl = document.getElementById('mtf_status');
        if (statusEl) statusEl.innerText = "Dados Atualizados";

        // ---------- COMANDANTE ----------
        // O modo agora é determinado pelo Comandante v2 no bot e enviado
        // via /api/state → data.comandante. O fetchMtf só atualiza os
        // indicadores MTF brutos (EMA, RSI, slope).
        // O updateUI cuida do card do modo dinamicamente.

        const h1Ok    = !!data.h1_ok;
        const m15Ok   = !!data.m15_ok;
        const h1Ema50  = data.h1_ema50  ?? 0;
        const h1Ema200 = data.h1_ema200 ?? 0;
        const m15Ema20 = data.m15_ema20 ?? 0;
        const m15Ema50 = data.m15_ema50 ?? 0;
        const h1Rsi    = data.h1_rsi    ?? 0;
        const h1Slope  = data.h1_slope  ?? 0;

        // Atualiza campos MTF brutos no painel do Comandante
        const cmdMacroEl = document.getElementById('cmdMacro');
        if (cmdMacroEl) cmdMacroEl.textContent = h1Ema50 > h1Ema200 ? "SIM" : "NAO";
        const cmdRsiEl = document.getElementById('cmdRsi');
        if (cmdRsiEl) cmdRsiEl.textContent = h1Rsi.toFixed(1);
        const cmdForcaEl = document.getElementById('cmdForca');
        if (cmdForcaEl) cmdForcaEl.textContent = m15Ema20 > m15Ema50 ? "SIM" : "NAO";
        const cmdSlopeEl = document.getElementById('cmdSlope');
        if (cmdSlopeEl) cmdSlopeEl.textContent = h1Slope.toFixed(2);
    } catch (e) {
        console.error("Erro ao buscar dados MTF:", e);
    }
}

// ============================================================================
// CREDENCIAIS
// ============================================================================
async function saveAPICredentials() {
    const exchange  = document.getElementById('cfg_exchange')?.value;
    const apiKey    = document.getElementById('apiKey')?.value.trim();
    const apiSecret = document.getElementById('apiSecret')?.value.trim();
    // Campo de código 2FA — obrigatório quando o usuário tem 2FA ativo
    // (controlado por loadApiCredentials, que mostra/esconde a linha).
    // Tenta o campo desktop primeiro, depois o mobile.
    const totpToken = (
        document.getElementById('apiSaveTotp')?.value.trim()
        || document.getElementById('mb-apiSaveTotp')?.value.trim()
        || ''
    );

    // Substituímos o alert nativo pelo seu modal padronizado
    if (!apiKey || !apiSecret) { 
        showFeedback("Atenção", "Preencha a API Key e o Secret!", "var(--yellow)"); 
        return; 
    }

    try {
        const csrf = document.getElementById('csrf_token')?.value || '';
        const res  = await fetch(`${API}/api/credentials`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
            body: JSON.stringify({
                exchange, api_key: apiKey, secret_key: apiSecret, totp_token: totpToken,
            }),
        });
        const data = await res.json();
        
        // Sucesso ou Erro vindo do servidor
        if (data.ok) {
            showFeedback("Sucesso", "✅ " + data.message, "var(--green)");
            // Limpa o campo de código após uso — TOTP é de uso único
            const t1 = document.getElementById('apiSaveTotp');
            const t2 = document.getElementById('mb-apiSaveTotp');
            if (t1) t1.value = '';
            if (t2) t2.value = '';
        } else if (res.status === 401) {
            showFeedback("2FA necessário", "❌ " + (data.error || "Código 2FA inválido ou ausente."), "var(--red)");
        } else {
            showFeedback("Erro na API", "❌ " + (data.message || data.error || "Erro ao salvar credenciais."), "var(--red)");
        }
    } catch(e) { 
        // Erro de rede ou servidor
        showFeedback("Erro de Conexão", "Falha ao enviar dados: " + e.message, "var(--red)"); 
    }
}

async function testConnection() {
    // Substituímos o alert() que travava a tela por uma notificação no modal
    showFeedback("Status", "Testando conexão com a CoinEx...", "var(--purple)");

    try {
        const res = await fetch(`${API}/api/test-connection`);
        const data = await res.json();
        
        // Agora o modal atualiza com o resultado
        showFeedback(
            data.ok ? "Sucesso" : "Erro", 
            data.ok ? '✅ Conexão OK!' : '❌ Falha: ' + data.message,
            data.ok ? "var(--green)" : "var(--red)"
        );
    } catch(e) { 
        showFeedback("Erro no Teste", "Erro ao conectar: " + e.message, "var(--red)"); 
    }
}

async function loadApiCredentials() {
    try {
        const res  = await fetch(`${API}/api/credentials`);
        const data = await res.json();
        // SEGURANÇA: servidor não retorna mais nenhum trecho da chave real
        // (api_key_preview/secret_key_preview foram removidos — mesmo 4
        // caracteres reduzem a entropia de uma API key). Mostramos apenas
        // um indicador genérico de que já existe uma chave salva.
        const keyEl  = document.getElementById('apiKey');
        const secEl  = document.getElementById('apiSecret');
        const exchEl = document.getElementById('cfg_exchange');
        if (data.has_api_key    && keyEl)  keyEl.placeholder  = '•••••••••••••• (chave salva)';
        if (data.has_secret_key && secEl)  secEl.placeholder  = '•••••••••••••• (chave salva)';
        if (exchEl) exchEl.value = data.exchange || 'coinex';

        // Mostra o campo de código 2FA apenas se o usuário já tem 2FA ativo
        // — backend só exige o token nesse caso (mesma regra do login).
        const totpRow   = document.getElementById('apiTotpRow');
        const totpRowMb = document.getElementById('mb-apiTotpRow');
        if (totpRow)   totpRow.style.display   = data.has_2fa ? 'block' : 'none';
        if (totpRowMb) totpRowMb.style.display = data.has_2fa ? 'block' : 'none';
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
        const csrf = document.getElementById('csrf_token')?.value || '';
        const res  = await fetch(`${API}/api/config`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
            body: JSON.stringify(cfg),
        });
        const data = await res.json();
        if (data.ok) {
            // Mantive o seu feedback visual que já existia
            const saved = document.getElementById('cfgSaved');
            if (saved) { 
                saved.style.display = 'inline'; 
                setTimeout(() => saved.style.display = 'none', 3000); 
            }
        } else {
            // Caso o servidor retorne erro (ex: validação)
            showFeedback("Erro ao Salvar", data.message || "Erro desconhecido", "var(--red)");
        }
    } catch(e) { 
        // Caso a rede falhe ou o servidor caia
        showFeedback("Erro no Servidor", "Erro ao salvar: " + e.message, "var(--red)"); 
    }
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
// BOOT — DOMContentLoaded ÚNICO
// BUG CORRIGIDO: havia dois DOMContentLoaded separados (um para loadApiCredentials,
// outro para tudo mais) e window.onload = loadBotStatus sobrepondo o boot.
// Tudo unificado em um único listener.
// ============================================================================

// ============================================================================
// BOT STATUS — Liga/desliga o bot do usuário logado
// ============================================================================
async function loadBotStatus() {
    try {
        const res  = await fetch('/get_bot_status');
        const data = await res.json();
        _applyBotStatus(data.bot_enabled);
    } catch(e) {
        console.warn('Erro ao carregar status do bot:', e);
    }
}

async function toggleBot() {
    const btn = document.getElementById('btn-bot-toggle');
    const isEnabled = btn?.dataset.enabled === '1';
    const newStatus = isEnabled ? 0 : 1;

    const csrf = document.getElementById('csrf_token')?.value || '';
    try {
        const res  = await fetch('/toggle_bot', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
            body: JSON.stringify({ status: newStatus }),
        });
        const data = await res.json();
        if (data.bot_enabled !== undefined) {
            _applyBotStatus(data.bot_enabled);
        }
    } catch(e) {
        console.warn('Erro ao alternar bot:', e);
    }
}

function _applyBotStatus(enabled) {
    const btn = document.getElementById('btn-bot-toggle');
    const isOn = Boolean(enabled);

    if (btn) {
        btn.dataset.enabled = isOn ? '1' : '0';
        btn.textContent     = isOn ? '🟥 PARAR BOT' : '⬛ INICIAR BOT';
        btn.classList.toggle('on',  isOn);
        btn.classList.toggle('off', !isOn);
    }
}
// ============================================================================
// FEEDBACK MODAL
// ============================================================================
function showFeedback(titulo, mensagem, cor) {
    cor = cor || 'var(--cyan)';
    const modal = document.getElementById('feedbackModal');
    if (!modal) return;
    const titleEl = document.getElementById('feedbackTitle');
    const msgEl   = document.getElementById('feedbackMessage');
    if (titleEl) titleEl.innerText = titulo;
    if (msgEl)   msgEl.innerText   = mensagem;
    const content = modal.querySelector('.modal-content-cyber');
    if (content) content.style.borderColor = cor;
    modal.style.display        = 'flex';
    modal.style.justifyContent = 'center';
    modal.style.alignItems     = 'center';
}

function closeFeedback() {
    const modal = document.getElementById('feedbackModal');
    if (modal) modal.style.display = 'none';
}


// ══════════════════════════════════════════════════════════════════════════════
// 📋 TERMINAL — tail do bot.log renderizado no mini terminal cyberpunk
// ══════════════════════════════════════════════════════════════════════════════
let _termLastLine = null;  // evita re-render se não mudou

function _classifyLine(raw) {
    if (/ERROR|ERRO|❌|💥/.test(raw))       return 'err';
    if (/WARNING|WARN|⚠/.test(raw))          return 'warn';
    if (/COMPRA|BUY|✅|💰|🎯/.test(raw))     return 'ok';
    if (/Modo Comandante|PUMP|REVERSAL|BREAKOUT|STANDBY|🤖/.test(raw)) return 'mode';
    return 'info';
}

// SEGURANÇA: qualquer texto vindo do log (ex: username digitado por alguém
// numa tentativa de login) pode conter HTML/JS. Como _renderLine() monta
// innerHTML, escapamos aqui para impedir XSS armazenado via terminal de logs.
function _escapeHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _renderLine(raw) {
    // extrai timestamp do formato "2026-06-09 19:05:08 [INFO] bot-v6-eth: mensagem"
    const m   = raw.match(/^(\d{4}-\d{2}-\d{2}\s[\d:]+)\s\[\w+\]\s[^:]+:\s(.+)$/);
    const ts  = m ? m[1].slice(11) : ''  // só HH:MM:SS
    const msg = m ? m[2] : raw;
    const cls = _classifyLine(raw);
    // limpa emojis de log que não renderizam bem em mono
    const clean = msg
        .replace(/[\u{1F300}-\u{1FAFF}]/gu, '')
        .replace(/✅|❌|⚠️|💰|🤖|🔍|😴|🛡️|🟡|🎯|💥/g, '')
        .trim();
    const safeTs    = _escapeHtml(ts);
    const safeClean = _escapeHtml(clean);
    return `<div class="term-line">` +
        (safeTs ? `<span class="term-ts">${safeTs}</span>` : '') +
        `<span class="term-${cls}">${safeClean}</span></div>`;
}

async function fetchLogs() {
    const body = document.getElementById('terminalBody');
    if (!body) return;
    try {
        const res  = await fetch(`${API}/api/logs?n=40`);
        if (!res.ok) return;
        const data = await res.json();
        const lines = data.lines || [];
        if (!lines.length) return;
        const lastLine = lines[lines.length - 1];
        if (lastLine === _termLastLine) return;  // sem mudança
        _termLastLine = lastLine;
        const atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 30;
        body.innerHTML = lines.map(_renderLine).join('') +
            '<div class="term-line"><span class="term-cursor"></span></div>';
        if (atBottom) body.scrollTop = body.scrollHeight;
    } catch(e) {
        console.warn('Terminal logs falhou:', e);
    }
}

// ============================================================================
// DOMContentLoaded — ÚNICO — só listeners e inits aqui
// ============================================================================
document.addEventListener('DOMContentLoaded', () => {
    console.log("AmtechBot carregando...");

    // ── Segmented nav + glitch transition ────────────────────────────────────
    const GLITCH_DURATION = 450; // ms — deve bater com animation duration no CSS

    function _glitchSwitch(targetId) {
        const wrap    = document.getElementById('tabContentWrap');
        const current = document.querySelector('.tab-content.active-content');
        const next    = document.getElementById(targetId);
        if (!next || next === current) return;

        // 1. Atualiza botões
        document.querySelectorAll('.seg-btn').forEach(b => {
            b.classList.toggle('active', b.getAttribute('data-tab') === targetId);
            b.setAttribute('aria-selected', b.getAttribute('data-tab') === targetId);
        });

        // 2. Dispara glitch no wrapper
        wrap.classList.add('glitching');

        // 3. No meio do glitch, troca o conteúdo
        setTimeout(() => {
            if (current) current.classList.remove('active-content');
            next.classList.add('active-content', 'glitch-in');
            // remove glitch-in após animação
            setTimeout(() => next.classList.remove('glitch-in'), 400);
        }, GLITCH_DURATION * 0.45);

        // 4. Remove a classe glitching após terminar
        setTimeout(() => wrap.classList.remove('glitching'), GLITCH_DURATION);

        // 5. Reconstrói o gráfico de histórico se necessário
        if (targetId === 'tab-history' && window._lastHistory) {
            setTimeout(() => buildPnlChart(window._lastHistory), GLITCH_DURATION + 50);
        }
    }

    // Listener no nav segmentado
    document.querySelector('.seg-nav')?.addEventListener('click', (e) => {
        const btn = e.target.closest('.seg-btn');
        if (!btn) return;
        _glitchSwitch(btn.getAttribute('data-tab'));
    });

    // Mantém compatibilidade com chamadas internas via tab-btn selector
    window._switchToTab = _glitchSwitch;

    // ── API Credentials ───────────────────────────────────────────────────────
    document.getElementById('btnSalvarApi')?.addEventListener('click', saveAPICredentials);
    document.getElementById('btnTestarApi')?.addEventListener('click', testConnection);

    // ── Sliders ───────────────────────────────────────────────────────────────
    [
        { slider: 's_stop',      key: 'stop'      },
        { slider: 's_trail_min', key: 'trail_min' },
        { slider: 's_trail_off', key: 'trail_off' },
        { slider: 's_tp_pct',    key: 'tp_pct'    },
        { slider: 's_tp_qty',    key: 'tp_qty'    },
        { slider: 's_risk',      key: 'risk'      },
    ].forEach(({ slider, key }) => {
        const el = document.getElementById(slider);
        if (el) el.addEventListener('input', () => syncSlider(key, el.value));
    });

    // ── Config / Bot ──────────────────────────────────────────────────────────
    document.getElementById('btnSaveConfig')?.addEventListener('click', saveConfig);
    document.getElementById('btn-bot-toggle')?.addEventListener('click', toggleBot);

    // ── Modal Feedback ────────────────────────────────────────────────────────
    document.getElementById('btnFecharFeedback')?.addEventListener('click', () => {
        closeFeedback();
        modalJaExibido = false;
    });
    document.getElementById('btnConfirmarLogout')?.addEventListener('click', () => {
        closeFeedback();
        modalJaExibido = false;
    });

    // ── Modal 2FA ─────────────────────────────────────────────────────────────
    document.getElementById('btnCancelarModal')?.addEventListener('click', () => {
        document.getElementById('modal2fa').style.display = 'none';
        document.getElementById('confirmCode2fa').value = '';
    });

    document.getElementById('btnAtivar2fa')?.addEventListener('click', async () => {
        const csrf = document.getElementById('csrf_token')?.value || '';
        try {
            const res = await fetch('/auth/setup-2fa', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }
            });
            if (!res.ok) throw new Error("Erro setup");
            const data = await res.json();
            const qrDiv = document.getElementById("qrCodeContainer");
            if (qrDiv) { qrDiv.innerHTML = ""; new QRCode(qrDiv, data.uri); }
            document.getElementById('modal2fa').style.display = 'flex';
            window.tempSecret = data.secret;
        } catch (e) {
            showFeedback("Erro", "Falha ao iniciar o 2FA. Tente novamente.", "var(--red)");
        }
    });

    document.getElementById('btnConfirmar2fa')?.addEventListener('click', async () => {
        const code = document.getElementById('confirmCode2fa').value;
        const csrf = document.getElementById('csrf_token')?.value || '';
        try {
            const res = await fetch('/auth/confirm-2fa', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                body: JSON.stringify({ secret: window.tempSecret, code: code })
            });
            const result = await res.json();
            document.getElementById('modal2fa').style.display = 'none';
            if (result.ok) {
                showFeedback("Sucesso!", "2FA ATIVADO COM SUCESSO!", "var(--green)");
                setTimeout(() => location.reload(), 2000);
            } else {
                showFeedback("Erro", "Código inválido.", "var(--red)");
            }
        } catch (e) {
            showFeedback("Erro", "Falha na comunicação com o servidor.", "var(--red)");
        }
    });

    // ── Logout ────────────────────────────────────────────────────────────────
    document.getElementById('logoutBtn')?.addEventListener('click', () => {
        window.location.href = '/auth/logout';
    });

    // ── Drag & Drop — cards das colunas com persistência localStorage ────────
    (function initDragCards() {
        const _userEl = document.getElementById('headerUsername');
        const _user = (_userEl?.textContent || 'default').trim().toLowerCase().replace(/\W/g,'_');
        const STORAGE_KEY = `amtech_card_order_v1_${_user}`;

        // Encontra todos os containers de cards (col esquerda + col direita)
        const containers = {
            left:  document.getElementById('colLeft'),
            right: document.getElementById('colRight'),
        };

        if (!containers.left) return;

        let dragSrc  = null;
        let dragSrcContainer = null;
        let placeholder = null;

        function getCards(container) {
            return [...container.querySelectorAll(':scope > .draggable-card:not(#botStatsCard)')];
        }

        function saveLayout() {
            const layout = {};
            Object.entries(containers).forEach(([key, container]) => {
                if (!container) return;
                layout[key] = getCards(container).map(c => c.id || c.dataset.cardId || '');
            });
            localStorage.setItem(STORAGE_KEY, JSON.stringify(layout));
        }

        function restoreLayout() {
            try {
                const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
                Object.entries(saved).forEach(([key, ids]) => {
                    const container = containers[key];
                    if (!container || !ids.length) return;
                    ids.forEach(id => {
                        if (!id) return;
                        const card = document.getElementById(id);
                        if (card) container.appendChild(card);
                    });
                });
            } catch(e) {}
        }

        function makePlaceholder(ref) {
            const ph = document.createElement('div');
            ph.className = 'drag-placeholder';
            ph.style.cssText = `height:${ref.offsetHeight}px;border:2px dashed rgba(0,245,255,.3);border-radius:6px;background:rgba(0,245,255,.04);margin-bottom:8px;transition:height .15s;`;
            return ph;
        }

        function onDragStart(e) {
            dragSrc = e.currentTarget.closest('.draggable-card');
            if (!dragSrc) return;
            dragSrcContainer = dragSrc.parentElement;
            placeholder = makePlaceholder(dragSrc);
            e.dataTransfer.effectAllowed = 'move';
            e.dataTransfer.setData('text/plain', dragSrc.id || '');
            setTimeout(() => { dragSrc.style.opacity = '0.3'; }, 0);
        }

        function onDragEnd() {
            if (dragSrc) dragSrc.style.opacity = '';
            if (placeholder && placeholder.parentElement) placeholder.parentElement.removeChild(placeholder);
            dragSrc = null;
            placeholder = null;
            saveLayout();
        }

        function onDragOver(e) {
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            const container = e.currentTarget;
            const afterEl = getDragAfterElement(container, e.clientY);
            if (placeholder) {
                if (afterEl == null) container.appendChild(placeholder);
                else container.insertBefore(placeholder, afterEl);
            }
        }

        function onDrop(e) {
            e.preventDefault();
            if (!dragSrc || !placeholder || !placeholder.parentElement) return;
            placeholder.parentElement.insertBefore(dragSrc, placeholder);
        }

        function getDragAfterElement(container, y) {
            const els = [...container.querySelectorAll('.draggable-card:not([style*="opacity: 0.3"])')];
            return els.reduce((closest, el) => {
                const box = el.getBoundingClientRect();
                const offset = y - box.top - box.height / 2;
                if (offset < 0 && offset > closest.offset) return { offset, el };
                return closest;
            }, { offset: Number.NEGATIVE_INFINITY }).el;
        }

        // Atribui IDs estáveis aos cards que não têm
        document.querySelectorAll('.draggable-card').forEach((card, i) => {
            if (!card.id) card.id = `draggable-card-${i}`;
        });

        // Registra eventos
        document.querySelectorAll('.drag-handle').forEach(handle => {
            handle.style.cursor = 'grab';
            handle.addEventListener('mousedown', () => { handle.style.cursor = 'grabbing'; });
            handle.addEventListener('mouseup',   () => { handle.style.cursor = 'grab'; });
            const card = handle.closest('.draggable-card');
            if (!card) return;
            card.draggable = true;
            card.addEventListener('dragstart', onDragStart);
            card.addEventListener('dragend',   onDragEnd);
        });

        Object.values(containers).forEach(container => {
            if (!container) return;
            container.addEventListener('dragover', onDragOver);
            container.addEventListener('drop',     onDrop);
        });

        // Restaura layout salvo
        restoreLayout();

        // Botão reset layout (opcional — adiciona ao header se quiser)
        window.resetCardLayout = function() {
            localStorage.removeItem(STORAGE_KEY);
            location.reload();
        };
    })();

    // ── Sincroniza valores do botStats com dados já buscados ─────────────────
    function syncBotStats() {
        // HOJE — lê do hToday oculto (alimentado pelo fetchState)
        const todayEl = document.getElementById('hToday');
        const botToday = document.getElementById('botStatToday');
        if (todayEl && botToday && todayEl.textContent.trim() !== '—') {
            botToday.textContent = todayEl.textContent.trim();
            const pnl = parseFloat(todayEl.textContent.replace(/[^0-9.\-]/g,''));
            botToday.style.color = pnl >= 0 ? 'var(--green)' : 'var(--red)';
        }

        // TOTAL e SALDO — lê dos elementos ocultos alimentados pelo fetchState
        const map = [
            ['hTotal',   'botStatTotal'],
            ['hBalance', 'botStatBalance'],
        ];
        map.forEach(([src, dst]) => {
            const s = document.getElementById(src);
            const d = document.getElementById(dst);
            if (s && d && s.textContent.trim() !== '—') d.textContent = s.textContent.trim();
        });

        // WIN RATE — lê do elemento de texto direto
        const wrValEl = document.getElementById('winRateVal') || document.getElementById('winRate');
        const wrEl    = document.getElementById('botStatWr');
        if (wrValEl && wrEl && wrValEl.textContent.trim() !== '—')
            wrEl.textContent = wrValEl.textContent.trim();
    }

    // ── Boot ──────────────────────────────────────────────────────────────────
    setTimeout(initChart, 300);
    loadConfig();
    loadApiCredentials();
    fetchState();
    fetchMarketBar();
    loadBotStatus();
    setInterval(fetchState, 3000);
    setInterval(fetchMtf, 5000);
    setInterval(fetchMarketBar, 15000);
    setInterval(syncBotStats, 3000);
    fetchLogs();
    setInterval(fetchLogs, 5000);
});