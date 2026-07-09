/**
 * admin.js — Painel Administrativo AMTECHBOT
 * TRADER_BOT/static/js/admin.js
 * 
 * TODAS as funções do admin estão aqui (nada de inline no HTML)
 */

document.addEventListener('DOMContentLoaded', () => {

  // ══════════════════════════════════════════════════════
  // 1. ABAS — via data-tab (sem onclick inline)
  // ══════════════════════════════════════════════════════
  window.showTab = (tabId, btn) => {
    document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.getElementById(tabId)?.classList.add('active');
    btn.classList.add('active');
  };

  // Registra listeners nas abas via data-tab
  document.querySelectorAll('.tab-btn[data-tab]').forEach(btn => {
    btn.addEventListener('click', () => showTab(btn.dataset.tab, btn));
  });


  // ══════════════════════════════════════════════════════
  // 2. TOAST (notificações)
  // ══════════════════════════════════════════════════════
  window.toast = (msg, type = 'ok') => {
    const area = document.getElementById('toast-area');
    if (!area) return;
    const icon = type === 'ok' ? 'check-circle' : type === 'err' ? 'x-circle' : 'info-circle';
    const el = document.createElement('div');
    el.className = `toast-msg ${type}`;
    el.innerHTML = `<i class="bi bi-${icon}"></i> ${msg}`;
    area.appendChild(el);
    setTimeout(() => {
      el.style.transition = 'opacity .4s';
      el.style.opacity = '0';
      setTimeout(() => el.remove(), 400);
    }, 4000);
  };


  // ══════════════════════════════════════════════════════
  // 3. CONTROLE DO BOT (Start / Stop)
  // ══════════════════════════════════════════════════════
  window.botAction = async (event, action) => {
    event.preventDefault();
    const form = document.getElementById(`form-${action}`);
    const btn = document.getElementById(`btn-${action}`);
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner-border spinner-border-sm"></span> Aguardando...`;

    try {
      const resp = await fetch(`/admin/bot/${action}`, {
        method: 'POST',
        body: new FormData(form),
      });
      const data = await resp.json();
      if (data.ok) {
        toast(data.message || `Bot ${action === 'start' ? 'iniciado' : 'parado'}.`, 'ok');
        setTimeout(() => location.reload(), 1200);
      } else {
        toast(data.error || 'Erro desconhecido.', 'err');
        btn.disabled = false;
        btn.innerHTML = action === 'start'
          ? '<i class="bi bi-play-fill"></i> Iniciar Bot'
          : '<i class="bi bi-stop-fill"></i> Parar Bot';
      }
    } catch (e) {
      toast('Falha de conexão com o servidor.', 'err');
      btn.disabled = false;
    }
  };


  // ══════════════════════════════════════════════════════
  // 4. POLLING DE STATUS (a cada 8s)
  // ══════════════════════════════════════════════════════
  let _botRunning = document.getElementById('status-dot')?.classList.contains('on') ?? false;

  setInterval(async () => {
    try {
      const resp = await fetch('/admin/bot/status');
      const data = await resp.json();

      if (data.running !== _botRunning) {
        _botRunning = data.running;
        location.reload();
        return;
      }

      const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
      const bar = (id, pct) => { const el = document.getElementById(id); if (el) el.style.width = pct + '%'; };

      set('m-cpu', data.cpu_pct + '%');
      bar('bar-cpu', data.cpu_pct);
      set('m-ram', data.ram_pct + '%');
      bar('bar-ram', data.ram_pct);
      set('m-disk', data.disk_pct + '%');
      bar('bar-disk', data.disk_pct);
      set('m-db', data.db_size_kb + ' KB');
      set('sys-updated', 'atualizado ' + new Date().toLocaleTimeString());
    } catch (_) {}
  }, 8000);


  // ══════════════════════════════════════════════════════
  // 5. MODAIS DE USUÁRIO — event delegation
  // ══════════════════════════════════════════════════════
  window.openDeleteModal = (id, username) => {
    document.getElementById('del-username').textContent = username;
    document.getElementById('form-delete').action = `/admin/delete-user/${id}`;
    new bootstrap.Modal(document.getElementById('modalDelete')).show();
  };

  window.openCleanModal = (id, username) => {
    document.getElementById('clean-username').textContent = username;
    document.getElementById('form-clean').action = `/admin/clear-credentials/${id}`;
    new bootstrap.Modal(document.getElementById('modalClean')).show();
  };

  // Delegação de eventos para botões da tabela de usuários
  document.querySelector('.utbl')?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-action]');
    if (!btn || btn.disabled) return;
    const id = btn.dataset.userId;
    const username = btn.dataset.username;
    if (btn.dataset.action === 'delete') openDeleteModal(id, username);
    if (btn.dataset.action === 'clean') openCleanModal(id, username);
  });


  // ══════════════════════════════════════════════════════
  // 6. LOG VIEWER
  // ══════════════════════════════════════════════════════
  const logBox = document.getElementById('log-box');

  const _classifyLine = (text) => {
    if (text.includes('ERROR') || text.includes('❌')) return 'error';
    if (text.includes('WARNING') || text.includes('⚠')) return 'warn';
    if (text.includes('DEBUG')) return 'debug';
    return 'info';
  };

  const _appendLine = (text) => {
    if (!logBox) return;
    const div = document.createElement('div');
    div.className = 'log-line ' + _classifyLine(text);
    div.textContent = text;
    logBox.appendChild(div);
    while (logBox.children.length > 500) logBox.removeChild(logBox.firstChild);
    logBox.scrollTop = logBox.scrollHeight;
  };

  window.scrollBottom = () => {
    if (logBox) logBox.scrollTop = logBox.scrollHeight;
  };

  window.filterLog = (q) => {
    if (!logBox) return;
    logBox.querySelectorAll('.log-line').forEach(l => {
      l.style.display = q
        ? (l.textContent.toLowerCase().includes(q.toLowerCase()) ? '' : 'none')
        : '';
    });
  };

  window.clearLogView = () => {
    if (logBox) logBox.innerHTML = '';
  };

  window.copyLog = () => {
    if (!logBox) return;
    const text = Array.from(logBox.querySelectorAll('.log-line'))
      .filter(l => l.style.display !== 'none')
      .map(l => l.textContent).join('\n');
    navigator.clipboard.writeText(text).then(() => toast('Log copiado!', 'info'));
  };

  // Scroll inicial para o fim
  if (logBox) logBox.scrollTop = logBox.scrollHeight;

  // Live stream
  let _liveSource = null;
  let _liveActive = false;

  window.toggleLive = () => {
    const dot = document.getElementById('live-dot');
    const lbl = document.getElementById('live-label');
    if (_liveActive) {
      if (_liveSource) { _liveSource.close();
        _liveSource = null; }
      _liveActive = false;
      dot?.classList.remove('live');
      if (lbl) lbl.textContent = 'Ao vivo: desativado';
      toast('Stream pausado.', 'info');
    } else {
      _liveSource = new EventSource('/admin/logs/stream');
      _liveSource.onmessage = (e) => _appendLine(e.data);
      _liveSource.onerror = () => { toggleLive();
        toast('Stream encerrado.', 'err'); };
      _liveActive = true;
      dot?.classList.add('live');
      if (lbl) lbl.textContent = 'Ao vivo: ativo';
      toast('Stream ativo.', 'ok');
    }
  };


  // ══════════════════════════════════════════════════════
  // 7. BACKUP
  // ══════════════════════════════════════════════════════
  window.runBackup = async (event) => {
    event.preventDefault();
    const btn = document.getElementById('btn-backup');
    const out = document.getElementById('backup-output');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Executando...';
    out.style.display = 'block';
    out.textContent = 'Aguardando conclusão do backup...\n';

    try {
      const fd = new FormData(document.getElementById('form-backup'));
      const r = await fetch('/admin/backup', { method: 'POST', body: fd });
      const d = await r.json();
      out.textContent = d.output || d.error || 'Sem output.';
      if (d.dest) out.textContent += `\n\nDestino: ${d.dest}`;
      toast(d.ok ? '✅ Backup concluído!' : '❌ Backup falhou.', d.ok ? 'ok' : 'err');
    } catch (e) {
      out.textContent = 'Erro: ' + e;
      toast('Erro ao executar backup.', 'err');
    }

    btn.disabled = false;
    btn.innerHTML = '<i class="bi bi-cloud-arrow-up"></i> Iniciar Backup Agora';
  };


  // ══════════════════════════════════════════════════════
  // 8. SENHA VISÍVEL
  // ══════════════════════════════════════════════════════
  window.togglePwd = () => {
    const input = document.getElementById('pwdInput');
    const icon = document.getElementById('pwdIcon');
    if (!input) return;
    input.type = input.type === 'password' ? 'text' : 'password';
    icon.className = input.type === 'password' ? 'bi bi-eye' : 'bi bi-eye-slash';
  };


  // ══════════════════════════════════════════════════════
  // 9. SUPORTE TICKETS (TUDO AQUI - NADA INLINE)
  // ══════════════════════════════════════════════════════
  const CSRF = () =>
    document.getElementById('csrf_token_global')?.value ||
    document.querySelector('input[name="csrf_token"]')?.value ||
    document.querySelector('meta[name="csrf-token"]')?.content ||
    '';

  const STATUS_LABELS = {
    aberto: 'Aberto',
    em_andamento: 'Em andamento',
    resolvido: 'Resolvido',
    fechado: 'Fechado'
  };
  const PRIO_CLASS = {
    urgente: 'tp-urgente',
    alta: 'tp-alta',
    normal: 'tp-normal',
    baixa: 'tp-baixa'
  };
  const CAT_ICONS = {
    bug: '🐛',
    duvida: '❓',
    financeiro: '💰',
    seguranca: '🔒',
    sugestao: '💡',
    outro: '📋'
  };

  let _allTickets = [];
  let _activeStatus = '';
  let _selectedId = null;

  function fmt(iso) {
    if (!iso) return '—';
    return iso.slice(0, 16).replace('T', ' ');
  }

  function escHtml(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  async function loadTickets() {
    const el = document.getElementById('admin-tickets-table');
    try {
      const url = _activeStatus ?
        `/api/admin/tickets?status=${_activeStatus}` :
        '/api/admin/tickets';
      const res = await fetch(url, {
        credentials: 'include',
        headers: {
          'X-CSRFToken': CSRF(),
          'Accept': 'application/json',
        }
      });
      if (res.status === 401) {
        el.innerHTML =
          '<div style="text-align:center;padding:30px;color:var(--yellow);font-size:11px;">Sessão expirada. Recarregue a página.</div>';
        return;
      }
      if (res.status === 403) {
        el.innerHTML =
          '<div style="text-align:center;padding:30px;color:var(--red);font-size:11px;">Acesso negado.</div>';
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);

      const contentType = res.headers.get('content-type') || '';
      if (!contentType.includes('application/json')) {
        el.innerHTML =
          '<div style="text-align:center;padding:30px;color:var(--yellow);font-size:11px;">Sessão expirada. <a href="/auth/login" style="color:var(--cyan);">Fazer login novamente</a></div>';
        return;
      }

      const data = await res.json();
      _allTickets = data.tickets || [];
      renderTable(_allTickets);
    } catch (e) {
      console.error('Erro ao carregar tickets:', e);
      if (el) el.innerHTML =
        `<div style="text-align:center;padding:30px;color:var(--red);font-size:11px;">Erro: ${e.message}</div>`;
    }
  }

  function renderTable(tickets) {
    const el = document.getElementById('admin-tickets-table');
    if (!tickets.length) {
      el.innerHTML =
        `<div style="text-align:center;padding:40px;color:var(--text-dim);font-size:12px;">
        <i class="bi bi-inbox" style="font-size:28px;display:block;margin-bottom:10px;"></i>
        Nenhum ticket encontrado.
      </div>`;
      return;
    }
    el.innerHTML = `
      <div class="ticket-row-head">
        <span>#</span><span>USUÁRIO</span><span>ASSUNTO</span>
        <span>CATEGORIA</span><span>STATUS</span><span>PRIORIDADE</span><span>MSGS</span>
      </div>
      ${tickets.map(t => `
        <div class="ticket-row ${t.id === _selectedId ? 'selected' : ''}" data-id="${t.id}">
          <span style="color:var(--text-dim);">#${t.id}</span>
          <span style="color:var(--blue);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(t.username)}</span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(t.subject)}</span>
          <span style="color:var(--text-dim);font-size:10px;">${CAT_ICONS[t.category]||''} ${t.category}</span>
          <span><span class="ts-badge ts-${t.status}">${STATUS_LABELS[t.status]||t.status}</span></span>
          <span class="${PRIO_CLASS[t.priority]||''}">${(t.priority||'').toUpperCase()}</span>
          <span style="color:var(--text-dim);text-align:center;">${t.msg_count||0}</span>
        </div>
      `).join('')}
    `;
    el.querySelectorAll('.ticket-row[data-id]').forEach(row => {
      row.addEventListener('click', () => openTicket(+row.dataset.id));
    });
  }

  async function openTicket(ticketId) {
    _selectedId = ticketId;
    renderTable(_allTickets);

    const panel = document.getElementById('ticket-detail-panel');
    const thread = document.getElementById('ticket-thread');
    panel.style.display = 'block';
    thread.innerHTML = `<div style="text-align:center;color:var(--text-dim);padding:20px;font-size:11px;">Carregando...</div>`;

    try {
      const res = await fetch(`/api/tickets/${ticketId}`);
      const data = await res.json();
      if (!data.ok) {
        thread.innerHTML = `<div style="color:var(--red);padding:16px;">${escHtml(data.error)}</div>`;
        return;
      }

      const t = data.ticket;
      document.getElementById('ticket-detail-title').textContent = t.subject;
      const sel = document.getElementById('ticket-status-select');
      if (sel) sel.value = t.status;

      thread.innerHTML = t.messages.map(m => `
        <div style="display:flex;justify-content:${m.is_admin ? 'flex-start' : 'flex-end'};">
          <div class="msg-bubble-adm ${m.is_admin ? 'msg-from-admin' : 'msg-from-user'}">
            <div class="msg-meta-adm">
              ${m.is_admin ? `🛡️ ${escHtml(m.sender_username)} (suporte)` : `👤 ${escHtml(m.sender_username)}`}
              · ${fmt(m.created_at)}
            </div>
            ${escHtml(m.message)}
          </div>
        </div>
      `).join('');
      thread.scrollTop = thread.scrollHeight;

    } catch (e) {
      thread.innerHTML = `<div style="color:var(--red);padding:16px;">Erro: ${e.message}</div>`;
    }
  }

  async function sendReply() {
    if (!_selectedId) return;
    const input = document.getElementById('admin-reply-input');
    const message = input?.value.trim();
    if (!message) return;

    try {
      const res = await fetch(`/api/tickets/${_selectedId}/reply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF() },
        body: JSON.stringify({ message }),
      });
      const data = await res.json();
      if (data.ok) {
        input.value = '';
        await openTicket(_selectedId);
        await loadTickets();
      } else {
        alert(data.error || 'Erro ao enviar resposta.');
      }
    } catch (e) { alert('Erro de conexão.'); }
  }

  async function updateStatus() {
    if (!_selectedId) return;
    const sel = document.getElementById('ticket-status-select');
    const status = sel?.value;
    if (!status) return;

    const formData = new FormData();
    formData.append('status', status);
    formData.append('csrf_token', CSRF());

    try {
      const res = await fetch(`/admin/tickets/${_selectedId}/status`, {
        method: 'POST',
        body: formData,
      });
      if (res.ok || res.redirected) {
        await loadTickets();
        await openTicket(_selectedId);
      }
    } catch (e) { alert('Erro ao atualizar status.'); }
  }

  // ── Filtros de tickets ──
  document.querySelectorAll('.ticket-filter-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.ticket-filter-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      _activeStatus = btn.dataset.status || '';
      loadTickets();
    });
  });

  // ── Eventos de tickets ──
  document.getElementById('btn-admin-send-reply')?.addEventListener('click', sendReply);
  document.getElementById('admin-reply-input')?.addEventListener('keypress', e => {
    if (e.key === 'Enter') sendReply();
  });
  document.getElementById('btn-update-status')?.addEventListener('click', updateStatus);
  document.getElementById('btn-close-ticket-detail')?.addEventListener('click', () => {
    document.getElementById('ticket-detail-panel').style.display = 'none';
    _selectedId = null;
    renderTable(_allTickets);
  });

  // Detecta quando tab-support fica ativa
  const supportTab = document.getElementById('tab-support');
  if (supportTab) {
    if (supportTab.classList.contains('active')) loadTickets();
    new MutationObserver(() => {
      if (supportTab.classList.contains('active') && !_allTickets.length) {
        loadTickets();
      }
    }).observe(supportTab, { attributes: true, attributeFilter: ['class'] });
  }

  // Polling de 30s quando a tab está ativa
  setInterval(() => {
    if (document.getElementById('tab-support')?.classList.contains('active')) {
      loadTickets();
    }
  }, 30000);


  // ══════════════════════════════════════════════════════
  // 10. LISTENERS
  // ══════════════════════════════════════════════════════
  document.getElementById('form-start')?.addEventListener('submit', (e) => botAction(e, 'start'));
  document.getElementById('form-stop')?.addEventListener('submit', (e) => botAction(e, 'stop'));
  document.getElementById('form-backup')?.addEventListener('submit', runBackup);
  document.getElementById('btn-live')?.addEventListener('click', toggleLive);
  document.getElementById('btn-scroll-bottom')?.addEventListener('click', scrollBottom);
  document.getElementById('btn-copy-log')?.addEventListener('click', copyLog);
  document.getElementById('btn-clear-log')?.addEventListener('click', clearLogView);
  document.getElementById('log-filter-input')?.addEventListener('input', (e) => filterLog(e.target.value));
  document.getElementById('btn-toggle-pwd')?.addEventListener('click', togglePwd);

  // ══════════════════════════════════════════════════════
  // 11. AUTO-DISMISS DAS MENSAGENS FLASH
  // ══════════════════════════════════════════════════════
  document.querySelectorAll('.flash-msg').forEach(el => {
    setTimeout(() => {
      el.style.transition = 'opacity .5s';
      el.style.opacity = '0';
      setTimeout(() => el.remove(), 500);
    }, 4500);
  });

}); // fim DOMContentLoaded