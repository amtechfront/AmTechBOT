/**
 * dashboard-ui.js — AmtechBot v6 ETH
 * Sistema de drag-and-drop entre colunas + resize de altura/largura
 *
 * Dependência: SortableJS (carregado antes deste arquivo)
 * Localização: static/js/dashboard-ui.js
 */
(function () {
  'use strict';

  // ── 1. SortableJS — drag entre colLeft e colRight ────────────────────────
  function initSortable() {
    const colLeft  = document.getElementById('colLeft');
    const colRight = document.getElementById('colRight');
    if (!colLeft || !colRight || typeof Sortable === 'undefined') return;

    const opts = {
      group:       'cards',
      handle:      '.drag-handle',
      animation:   180,
      ghostClass:  'sortable-ghost',
      chosenClass: 'sortable-chosen',
      dragClass:   'sortable-drag',
      onEnd: () => {
        if (window.chartInstance) {
          const el = document.getElementById('tvChart');
          if (el) setTimeout(() => window.chartInstance.applyOptions({
            width: el.clientWidth, height: el.clientHeight
          }), 50);
        }
      }
    };

    Sortable.create(colLeft,  opts);
    Sortable.create(colRight, opts);
  }

  // ── 2. Resize de altura dos cards ─────────────────────────────────────────
  function initCardResize() {
    document.querySelectorAll('.draggable-card').forEach(card => {
      if (card.querySelector('.resize-handle-h')) return;
      const handle = document.createElement('div');
      handle.className = 'resize-handle-h';
      card.appendChild(handle);

      let startY, startH;
      handle.addEventListener('mousedown', e => {
        e.preventDefault();
        e.stopPropagation();
        startY = e.clientY;
        startH = card.offsetHeight;
        document.body.style.cursor     = 'ns-resize';
        document.body.style.userSelect = 'none';

        const onMove = ev => {
          const h = Math.max(60, startH + (ev.clientY - startY));
          card.style.height = h + 'px';
          card.style.flex   = 'none';
        };
        const onUp = () => {
          document.body.style.cursor     = '';
          document.body.style.userSelect = '';
          document.removeEventListener('mousemove', onMove);
          document.removeEventListener('mouseup',   onUp);
          if (window.chartInstance) {
            const el = document.getElementById('tvChart');
            if (el) window.chartInstance.applyOptions({
              width: el.clientWidth, height: el.clientHeight
            });
          }
        };
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup',   onUp);
      });
    });
  }

  // ── 3. Resize de largura das colunas ──────────────────────────────────────
  function initColResize() {
    const dashTop  = document.querySelector('.dash-top');
    const colLeft  = document.getElementById('colLeft');
    const colRight = document.getElementById('colRight');
    if (!dashTop || !colLeft || !colRight) return;

    function makeHandle(col, dir) {
      if (col.querySelector('.col-resize-handle')) return;
      const h = document.createElement('div');
      h.className = 'col-resize-handle';
      col.appendChild(h);

      h.addEventListener('mousedown', e => {
        e.preventDefault();
        h.classList.add('dragging');
        const startX = e.clientX;
        const startW = col.offsetWidth;
        const maxW   = dashTop.offsetWidth * 0.4;
        document.body.style.cursor     = 'ew-resize';
        document.body.style.userSelect = 'none';

        const onMove = ev => {
          const delta = (ev.clientX - startX) * dir;
          const newW  = Math.max(160, Math.min(startW + delta, maxW));
          col.style.width = newW + 'px';
          col.style.flex  = 'none';
        };
        const onUp = () => {
          h.classList.remove('dragging');
          document.body.style.cursor     = '';
          document.body.style.userSelect = '';
          document.removeEventListener('mousemove', onMove);
          document.removeEventListener('mouseup',   onUp);
          if (window.chartInstance) {
            const el = document.getElementById('tvChart');
            if (el) window.chartInstance.applyOptions({
              width: el.clientWidth, height: el.clientHeight
            });
          }
        };
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup',   onUp);
      });
    }

    makeHandle(colLeft,   1);   // alça na borda direita da col esquerda
    makeHandle(colRight, -1);   // alça na borda esquerda da col direita
  }

  // ── Boot ──────────────────────────────────────────────────────────────────
  function boot() {
    initSortable();
    initCardResize();
    initColResize();
    // Reaplica resize em cards adicionados dinamicamente (ex: posição aberta)
    new MutationObserver(() => initCardResize())
      .observe(document.body, { childList: true, subtree: true });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

})();
