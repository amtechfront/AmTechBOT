// ============================================================================
// history_fix.js — Cola no dashboard.js substituindo as 3 funções abaixo
// ============================================================================

// ============================================================================
// STATS — aceita snake_case E camelCase (compatível com ambas as versões do servidor)
// ============================================================================
function updateStats(stats) {
    if (!stats) return;

    const setEl = (id, v) => {
        const el = document.getElementById(id);
        if (el) el.innerText = v;
    };

    // Aceita snake_case (total_trades) e camelCase (totalTrades) — servidor pode retornar qualquer um
    const winRate  = stats.win_rate     ?? stats.winRate     ?? 0;
    const wins     = stats.wins         ?? 0;
    const losses   = stats.losses       ?? 0;
    const total    = stats.total_trades ?? stats.totalTrades ?? 0;
    const todayPnl = stats.today_pnl_usd  ?? 0;
    const monthPnl = stats.month_pnl_usd  ?? 0;
    const totalPnl = stats.total_pnl_usd  ?? 0;

    const winRateStr  = parseFloat(winRate).toFixed(1) + '%';
    const todayStr    = (todayPnl >= 0 ? '+' : '') + parseFloat(todayPnl).toFixed(2);
    const monthStr    = (monthPnl >= 0 ? '+' : '') + parseFloat(monthPnl).toFixed(2);
    const totalPnlStr = (totalPnl >= 0 ? '+' : '') + parseFloat(totalPnl).toFixed(2);
    const todayColor  = todayPnl >= 0 ? 'var(--green)' : 'var(--red)';
    const monthColor  = monthPnl >= 0 ? 'var(--green)' : 'var(--red)';

    // Tab principal
    setEl('wins',        wins);
    setEl('losses',      losses);
    setEl('totalTrades', total);
    setEl('winRate',     winRateStr);
    setEl('todayPnl',    todayStr);
    setEl('monthPnl',    monthStr);
    setEl('hTotal',      totalPnlStr);
    setEl('hMonth',      monthStr);
    setEl('hToday',      todayStr);

    const todayEl = document.getElementById('todayPnl');
    if (todayEl) todayEl.style.color = todayColor;
    const monthEl = document.getElementById('monthPnl');
    if (monthEl) monthEl.style.color = monthColor;

    const wrBar = document.getElementById('wrBar');
    if (wrBar) wrBar.style.width = Math.min(parseFloat(winRate), 100) + '%';

    // Tab histórico
    setEl('winRateVal',     winRateStr);
    setEl('winsVal',        wins);
    setEl('lossesVal',      losses);
    setEl('totalTradesVal', total);
}


// ============================================================================
// HISTÓRICO — filtra trades fechados por exit_reason (side='BUY' em todos os registros)
// ============================================================================
function updateHistory(history) {
    const tbody = document.getElementById('histBody');
    if (!tbody) return;

    const closed = (history || []).filter(r => r.exit_reason && r.exit_reason !== '');

    if (closed.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text2);padding:12px;">Sem histórico de trades fechados</td></tr>';
        return;
    }

    tbody.innerHTML = closed.slice(0, 50).map(r => {
        const pnlUsd = parseFloat(r.pnl_usd ?? 0);
        const pnlPct = parseFloat(r.pnl_pct ?? 0);
        const color  = pnlUsd > 0 ? 'var(--green)' : pnlUsd < 0 ? 'var(--red)' : 'var(--text2)';
        const ts     = r.closed_at || r.timestamp || '';
        const hora   = ts.length >= 16 ? ts.slice(11, 16) : '—';
        const pnlPctStr = isNaN(pnlPct) ? '—' : (pnlPct >= 0 ? '+' : '') + pnlPct.toFixed(2) + '%';
        const pnlUsdStr = isNaN(pnlUsd) ? '—' : (pnlUsd >= 0 ? '+' : '') + pnlUsd.toFixed(4);
        const exitColors = { 'TRAIL':'var(--green)', 'TP_PARTIAL':'var(--cyan)', 'STOP':'var(--red)', 'BREAKEVEN':'var(--text2)' };
        const exitColor  = exitColors[r.exit_reason] || 'var(--text2)';

        return `<tr>
            <td style="color:var(--text2)">${hora}</td>
            <td style="color:${color};font-weight:500">${r.symbol || '—'}</td>
            <td>$${parseFloat(r.price || 0).toFixed(2)}</td>
            <td style="color:${color}">${pnlPctStr}</td>
            <td style="color:${color}">${pnlUsdStr}</td>
            <td style="color:${exitColor};font-size:10px;font-weight:500">${r.exit_reason || '—'}</td>
        </tr>`;
    }).join('');
}


// ============================================================================
// PnL CHART — filtra por exit_reason (não por side)
// ============================================================================
function buildPnlChart(history) {
    const canvas = document.getElementById('pnlCanvas');
    if (!canvas) return;

    const closed = (history || []).filter(r => r.exit_reason && r.exit_reason !== '').slice(-20);

    if (closed.length === 0) return;

    const labels = closed.map(r => {
        const ts = r.closed_at || r.timestamp || '';
        return ts.length >= 16 ? ts.slice(5, 10) : '—'; // MM-DD
    });
    const vals   = closed.map(r => parseFloat(r.pnl_usd ?? 0));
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
                y: { ticks: { color: '#5a7090', font: { size: 9 } }, grid: { color: 'rgba(30,45,69,0.15)' } }
            }
        }
    });
}


// ============================================================================
// FETCH STATE — substitui o fetchState() existente
// ============================================================================
async function fetchState() {
    try {
        const [stateRes, histRes, statsRes] = await Promise.all([
            fetch(`${API}/api/state`),
            fetch(`${API}/api/history`),
            fetch(`${API}/api/stats`),
        ]);

        const state   = await stateRes.json();
        const histArr = await histRes.json();
        const stats   = await statsRes.json();

        window._lastState   = state;
        window._lastHistory = Array.isArray(histArr) ? histArr : [];
        window._lastStats   = stats;

        updateUI(state);
        updateStats(stats);
        updateHistory(window._lastHistory);

        const histTab = document.getElementById('tab-history');
        if (histTab && (histTab.classList.contains('active-content') || histTab.style.display === 'block')) {
            buildPnlChart(window._lastHistory);
        }

        if (window.candles && window.candles.length && window.candleSeries) {
            window.candleSeries.setMarkers(buildMarkers(window._lastHistory, window.candles));
        }

    } catch(e) {
        console.warn('Erro fetchState:', e);
    }
}
