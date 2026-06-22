/**
 * mobile.js — AmtechBot v6 ETH
 * Lógica do app mobile (<768px)
 * Zero JS inline no HTML — importado via <script src>.
 */
(function () {
  'use strict';
  if (window.innerWidth > 768) return;

  function initNav() {
    document.querySelectorAll('.mb-nav-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const page = btn.dataset.page;
        document.querySelectorAll('.mb-nav-btn').forEach(b => b.classList.remove('active'));
        document.querySelectorAll('.mb-page').forEach(p => p.classList.remove('active'));
        btn.classList.add('active');
        const target = document.getElementById('mb-page-' + page);
        if (target) target.classList.add('active');
      });
    });
  }

  function initSliders() {
    [
      ['mb-s_stop','mb-v_stop',v=>v+'%'],
      ['mb-s_trail_min','mb-v_trail_min',v=>v+'%'],
      ['mb-s_trail_off','mb-v_trail_off',v=>v+'%'],
      ['mb-s_tp_pct','mb-v_tp_pct',v=>v+'%'],
      ['mb-s_tp_qty','mb-v_tp_qty',v=>v+'%'],
      ['mb-s_risk','mb-v_risk',v=>v+'%'],
    ].forEach(([sid,vid,fmt]) => {
      const s = document.getElementById(sid);
      const v = document.getElementById(vid);
      if (s && v) s.addEventListener('input', () => { v.textContent = fmt(s.value); });
    });
  }

  function initSaveConfig() {
    document.getElementById('mb-btnSaveConfig')?.addEventListener('click', () => {
      [['mb-s_stop','s_stop'],['mb-s_trail_min','s_trail_min'],
       ['mb-s_trail_off','s_trail_off'],['mb-s_tp_pct','s_tp_pct'],
       ['mb-s_tp_qty','s_tp_qty'],['mb-s_risk','s_risk']].forEach(([ms,ds]) => {
        const mob = document.getElementById(ms);
        const dsk = document.getElementById(ds);
        if (mob && dsk) { dsk.value = mob.value; dsk.dispatchEvent(new Event('input')); }
      });
      document.getElementById('btnSaveConfig')?.click();
    });
  }

  function initApi() {
    function mirror(mbId, dskId) {
      const mb = document.getElementById(mbId);
      const dk = document.getElementById(dskId);
      if (!mb || !dk) return;
      mb.addEventListener('input', () => { dk.value = mb.value; });
      dk.addEventListener('input', () => { mb.value = dk.value; });
    }
    mirror('mb-apiKey','apiKey');
    mirror('mb-apiSecret','apiSecret');
    document.getElementById('mb-btnSalvarApi')?.addEventListener('click', () => document.getElementById('btnSalvarApi')?.click());
    document.getElementById('mb-btnTestarApi')?.addEventListener('click', () => document.getElementById('btnTestarApi')?.click());
    document.getElementById('mb-btnAtivar2fa')?.addEventListener('click', () => document.getElementById('btnAtivar2fa')?.click());
    document.getElementById('mb-btnToggleSecret')?.addEventListener('click', () => {
      const inp = document.getElementById('mb-apiSecret');
      const ico = document.getElementById('mb-secretEyeIcon');
      if (!inp) return;
      inp.type = inp.type === 'password' ? 'text' : 'password';
      ico?.classList.toggle('bi-eye'); ico?.classList.toggle('bi-eye-slash');
    });
    const apiMsgEl = document.getElementById('apiMsg');
    if (apiMsgEl) new MutationObserver(() => {
      const dst = document.getElementById('mb-apiMsg');
      if (dst) dst.innerHTML = apiMsgEl.innerHTML;
    }).observe(apiMsgEl, {childList:true,subtree:true,characterData:true});
  }

  function syncMobile() {
    const el = id => document.getElementById(id);
    const price  = el('hPrice')?.textContent  || '—';
    const change = el('hChange')?.textContent || '—';
    const mbP = el('mb-price'); const mbC = el('mb-change');
    if (mbP) mbP.textContent = price;
    if (mbC) { mbC.textContent = change; mbC.className = 'mb-change '+(change.startsWith('-')?'neg':'pos'); }
    if (el('mb-balance')) el('mb-balance').textContent = el('hBalance')?.textContent || '—';
    if (el('mb-today'))   el('mb-today').textContent   = el('hToday')?.textContent   || '—';
    if (el('mb-total'))   el('mb-total').textContent   = el('hTotal')?.textContent   || '—';
    if (el('mb-cfg-balance')) el('mb-cfg-balance').textContent = el('balance')?.textContent  || '—';
    if (el('mb-cfg-cap'))     el('mb-cfg-cap').textContent     = el('capTrade')?.textContent  || '—';
    if (el('mb-rsi')) el('mb-rsi').textContent = el('rsiVal')?.textContent || '—';
    if (el('mb-atr')) el('mb-atr').textContent = el('atrVal')?.textContent || '—';
    const wrBar = el('wrBar');
    if (el('mb-wr') && wrBar) el('mb-wr').textContent = (parseFloat(wrBar.style.width)||0).toFixed(0)+'%';
    const posSrc = el('posContainer'); const posDst = el('mb-pos-body');
    if (posSrc && posDst) posDst.innerHTML = posSrc.innerHTML || '<div class="mb-pos-empty">[ SEM POSIÇÃO ABERTA ]</div>';
    const todayPnl = el('todayPnl'); const mbToday = el('mb-today');
    if (todayPnl && mbToday) mbToday.style.color = todayPnl.style.color || '';
    const botBtn = el('btn-bot-toggle'); const mbBtn = el('mb-bot-btn');
    if (botBtn && mbBtn) {
      const isOn = botBtn.classList.contains('on');
      mbBtn.className = 'mb-bot-btn '+(isOn?'on':'off');
      mbBtn.textContent = isOn ? '● ON' : '● OFF';
    }
    if (el('mb-cmd-mode')) el('mb-cmd-mode').textContent = el('comandanteMode')?.textContent || '—';
    if (el('mb-cmd-desc')) el('mb-cmd-desc').textContent = el('comandanteDesc')?.textContent || '';
    const histSrc = el('histBody'); const histDst = el('mb-hist-body');
    if (histSrc && histDst) histDst.innerHTML = histSrc.innerHTML;
    const termSrc = el('terminalBody'); const termDst = el('mb-term-body');
    if (termSrc && termDst) termDst.innerHTML = termSrc.innerHTML;
    [['s_stop','mb-s_stop'],['s_trail_min','mb-s_trail_min'],
     ['s_trail_off','mb-s_trail_off'],['s_tp_pct','mb-s_tp_pct'],
     ['s_tp_qty','mb-s_tp_qty'],['s_risk','mb-s_risk']].forEach(([ds,ms]) => {
      const dsk = el(ds); const mob = el(ms);
      if (dsk && mob && mob.value === mob.defaultValue) { mob.value=dsk.value; mob.dispatchEvent(new Event('input')); }
    });
  }

  function boot() {
    initNav(); initSliders(); initSaveConfig(); initApi();
    document.getElementById('mb-bot-btn')?.addEventListener('click', () => document.getElementById('btn-bot-toggle')?.click());
    document.getElementById('mb-logoutBtn')?.addEventListener('click', () => document.getElementById('logoutBtn')?.click());
    syncMobile();
    setInterval(syncMobile, 3000);
    const hPriceEl = document.getElementById('hPrice');
    if (hPriceEl) new MutationObserver(syncMobile).observe(hPriceEl, {childList:true,characterData:true,subtree:true});
  }

  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', boot); } else { boot(); }
})();
