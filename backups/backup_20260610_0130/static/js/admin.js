/**
 * admin.js — Painel Administrativo AMTECHBOT
 * TRADER_BOT/static/js/admin.js
 *
 * Revisado: corrigidos 2 bugs críticos + funções faltando adicionadas.
 */

document.addEventListener('DOMContentLoaded', () => {

  // ══════════════════════════════════════════════════════
  // 1. ABAS — via data-tab para evitar inline onclick (CSP)
  // ══════════════════════════════════════════════════════
  window.showTab = (tabId, btn) => {
    document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.getElementById(tabId)?.classList.add('active');
    btn.classList.add('active');
  };

  // Registra listeners nas abas via data-tab (sem onclick inline)
  document.querySelectorAll('.tab-btn[data-tab]').forEach(btn => {
    btn.addEventListener('click', () => showTab(btn.dataset.tab, btn));
  });

  // Logout
  document.getElementById('logoutBtn')?.addEventListener('click', () => {
    window.location.href = '/auth/logout';
  });




  // ══════════════════════════════════════════════════════
  // 2. TOAST (notificações)
  // ══════════════════════════════════════════════════════
  window.toast = (msg, type = 'ok') => {
    const area = document.getElementById('toast-area');
    if (!area) return;
    const icon = type === 'ok' ? 'check-circle' : type === 'err' ? 'x-circle' : 'info-circle';
    const el   = document.createElement('div');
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
  // FIX CRÍTICO: usa FormData(form) em vez de querySelector genérico
  // — garante que o csrf_token do form correto seja enviado
  // ══════════════════════════════════════════════════════
  window.botAction = async (event, action) => {
    event.preventDefault();
    const form = document.getElementById(`form-${action}`);
    const btn  = document.getElementById(`btn-${action}`);
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner-border spinner-border-sm"></span> Aguardando...`;

    try {
      const resp = await fetch(`/admin/bot/${action}`, {
        method: 'POST',
        body: new FormData(form),   // ← inclui csrf_token automaticamente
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
  // Atualiza CPU/RAM/DB e detecta mudança de estado do bot
  // ══════════════════════════════════════════════════════
  let _botRunning = document.getElementById('status-dot')?.classList.contains('on') ?? false;

  setInterval(async () => {
    try {
      const resp = await fetch('/admin/bot/status');
      const data = await resp.json();

      // Se estado do bot mudou → reload para refletir botões
      if (data.running !== _botRunning) {
        _botRunning = data.running;
        location.reload();
        return;
      }

      // Atualiza métricas sem reload
      const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
      const bar = (id, pct) => { const el = document.getElementById(id); if (el) el.style.width = pct + '%'; };

      set('m-cpu',  data.cpu_pct  + '%');   bar('bar-cpu',  data.cpu_pct);
      set('m-ram',  data.ram_pct  + '%');   bar('bar-ram',  data.ram_pct);
      set('m-disk', data.disk_pct + '%');   bar('bar-disk', data.disk_pct);
      set('m-db',   data.db_size_kb + ' KB');
      set('sys-updated', 'atualizado ' + new Date().toLocaleTimeString());
    } catch (_) {}
  }, 8000);


  // ══════════════════════════════════════════════════════
  // 5. MODAIS DE USUÁRIO — event delegation (sem onclick inline)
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
    const id       = btn.dataset.userId;
    const username = btn.dataset.username;
    if (btn.dataset.action === 'delete') openDeleteModal(id, username);
    if (btn.dataset.action === 'clean')  openCleanModal(id, username);
  });


  // ══════════════════════════════════════════════════════
  // 6. LOG VIEWER
  // ══════════════════════════════════════════════════════
  const logBox = document.getElementById('log-box');

  const _classifyLine = (text) => {
    if (text.includes('ERROR') || text.includes('❌')) return 'error';
    if (text.includes('WARNING') || text.includes('⚠'))  return 'warn';
    if (text.includes('DEBUG'))                           return 'debug';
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

  window.clearLogView = () => { if (logBox) logBox.innerHTML = ''; };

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
      if (_liveSource) { _liveSource.close(); _liveSource = null; }
      _liveActive = false;
      dot?.classList.remove('live');
      if (lbl) lbl.textContent = 'Ao vivo: desativado';
      toast('Stream pausado.', 'info');
    } else {
      _liveSource = new EventSource('/admin/logs/stream');
      _liveSource.onmessage = (e) => _appendLine(e.data);
      _liveSource.onerror   = () => { toggleLive(); toast('Stream encerrado.', 'err'); };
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
    out.textContent   = 'Aguardando conclusão do backup...\n';

    try {
      const fd = new FormData(document.getElementById('form-backup'));
      const r  = await fetch('/admin/backup', { method: 'POST', body: fd });
      const d  = await r.json();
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
    const icon  = document.getElementById('pwdIcon');
    if (!input) return;
    input.type = input.type === 'password' ? 'text' : 'password';
    icon.className = input.type === 'password' ? 'bi bi-eye' : 'bi bi-eye-slash';
  };


  // ══════════════════════════════════════════════════════
  // 9. LISTENERS — registrados após todas as funções estarem definidas
  // ══════════════════════════════════════════════════════
  document.getElementById('form-start')?.addEventListener('submit', (e) => botAction(e, 'start'));
  document.getElementById('form-stop')?.addEventListener('submit',  (e) => botAction(e, 'stop'));
  document.getElementById('form-backup')?.addEventListener('submit', runBackup);
  document.getElementById('btn-live')?.addEventListener('click', toggleLive);
  document.getElementById('btn-scroll-bottom')?.addEventListener('click', scrollBottom);
  document.getElementById('btn-copy-log')?.addEventListener('click', copyLog);
  document.getElementById('btn-clear-log')?.addEventListener('click', clearLogView);
  document.getElementById('log-filter-input')?.addEventListener('input', (e) => filterLog(e.target.value));
  document.getElementById('btn-toggle-pwd')?.addEventListener('click', togglePwd);

  // ══════════════════════════════════════════════════════
  // 10. AUTO-DISMISS DAS MENSAGENS FLASH
  // ══════════════════════════════════════════════════════
  document.querySelectorAll('.flash-msg').forEach(el => {
    setTimeout(() => {
      el.style.transition = 'opacity .5s';
      el.style.opacity = '0';
      setTimeout(() => el.remove(), 500);
    }, 4500);
  });

}); // fim DOMContentLoaded