// ════════════════════════════════════════════════════════════════════
// RELÓGIO
// ════════════════════════════════════════════════════════════════════
function updateClock() {
    const el = document.getElementById('clock');
    if (el) el.textContent =
        new Date().toLocaleTimeString('pt-BR') + ' · ' +
        new Date().toLocaleDateString('pt-BR');
}
setInterval(updateClock, 1000);
updateClock();

// ════════════════════════════════════════════════════════════════════
// PARTÍCULAS FLUTUANTES
// ════════════════════════════════════════════════════════════════════
(function spawnParticles() {
    const container = document.getElementById('particles');
    if (!container) return;
    const colors = ['var(--cyan)', 'var(--purple)', 'var(--magenta)', 'var(--green)'];
    for (let i = 0; i < 30; i++) {
        const p    = document.createElement('div');
        p.className = 'particle';
        const dur  = 8 + Math.random() * 12;
        const size = Math.random() > 0.8 ? 2 : 1;
        p.style.cssText = [
            `left: ${Math.random() * 100}%`,
            `animation-duration: ${dur}s`,
            `animation-delay: -${Math.random() * 10}s`,
            `--drift: ${(Math.random() - 0.5) * 100}px`,
            `width: ${size}px`,
            `height: ${size}px`,
            `background: ${colors[Math.floor(Math.random() * colors.length)]}`,
        ].join(';');
        container.appendChild(p);
    }
})();

// ════════════════════════════════════════════════════════════════════
// BOOT SEQUENCE
// ════════════════════════════════════════════════════════════════════
const BOOT_LINES = [
    { text: '> AMTECHBOT v6.4 ETH — BOOT SEQUENCE INITIATED', cls: 'boot-hi', delay: 100 },
    { text: '> Loading kernel modules...', cls: '', delay: 333 },
    { text: '  [OK] coinex_api.connector', cls: 'boot-ok', delay: 555 },
    { text: '  [OK] strategy.engine v3.1', cls: 'boot-ok', delay: 666 },
    { text: '  [OK] risk.manager', cls: 'boot-ok', delay: 777 },
    { text: '> Running diagnostics...', cls: '', delay: 888 },
    { text: '  [OK] latency: 12ms', cls: 'boot-ok', delay: 999 },
    { text: '  [OK] balance feed: nominal', cls: 'boot-ok', delay: 1000 },
    { text: '  [OK] all systems nominal', cls: 'boot-ok', delay: 1111 },
    { text: '> AUTHENTICATION SUCCESS ■', cls: 'boot-hi', delay: 1222 },
];

async function runBootSequence() {
    const bootContainer = document.getElementById('bootLines');
    const pctEl         = document.getElementById('bootPct');
    if (!bootContainer || !pctEl) { window.location.href = '/'; return; }

    for (const [i, line] of BOOT_LINES.entries()) {
        await new Promise(r => setTimeout(r, line.delay));
        const div = document.createElement('div');
        div.className = 'boot-line ' + line.cls;
        div.textContent = line.text;
        bootContainer.appendChild(div);
        bootContainer.scrollTop = bootContainer.scrollHeight;
        const progress = Math.round(((i + 1) / BOOT_LINES.length) * 100);
        pctEl.textContent = progress + '%';
        pctEl.style.color = progress === 100 ? 'var(--green)' : 'var(--cyan)';
    }
    setTimeout(() => { window.location.href = '/'; }, 1000);
}

// ════════════════════════════════════════════════════════════════════
// HELPER: CSRF token
// ════════════════════════════════════════════════════════════════════
function getCsrfToken() {
    const el = document.getElementById('csrf_token');
    return el ? el.value : '';
}

// ════════════════════════════════════════════════════════════════════
// HELPER: exibir erro
// ════════════════════════════════════════════════════════════════════
function showError(el, msg) {
    if (!el) return;
    el.textContent = '⚠ ' + msg;
    el.classList.remove('show');
    void el.offsetWidth;
    el.classList.add('show');
}

// ════════════════════════════════════════════════════════════════════
// HELPER: foco seguro — FIX #1 (TypeError: Cannot read properties of null)
// ════════════════════════════════════════════════════════════════════
function safeFocus(id, delay = 100) {
    setTimeout(() => {
        const el = document.getElementById(id);
        if (el) el.focus();
    }, delay);
}

// ════════════════════════════════════════════════════════════════════
// NAVEGAÇÃO ENTRE TELAS
// ════════════════════════════════════════════════════════════════════
function showRegister() {
    const login = document.getElementById('loginCard');
    const reg   = document.getElementById('registerCard');
    if (!login || !reg) return;

    login.classList.remove('show');
    login.style.display = 'none';

    // Injeta o formulário de registro se ainda não existir no DOM
    if (!document.getElementById('reg_username')) {
        reg.innerHTML = buildRegisterForm();
        document.getElementById('registerBtn').addEventListener('click', doRegister);
        document.getElementById('backToLoginBtn').addEventListener('click', showLogin);
    }

    reg.style.display = 'block';
    reg.classList.add('show');
    safeFocus('reg_username');
}

function showLogin() {
    const login = document.getElementById('loginCard');
    const reg   = document.getElementById('registerCard');
    if (reg)   { reg.classList.remove('show');   reg.style.display   = 'none';  }
    if (!login) return;
    login.style.display = 'block';
    login.classList.add('show');
    safeFocus('username');
}

// Monta o HTML do formulário de cadastro dinamicamente
// (registerCard no HTML é um <div> vazio — preenchemos aqui para manter tudo em um arquivo)
function buildRegisterForm() {
    return `
    <div class="login-header">
        <span class="login-title">CRIAR CONTA</span>
        <div class="login-dot-row">
            <div class="login-dot"></div>
            <div class="login-dot"></div>
            <div class="login-dot"></div>
        </div>
    </div>
    <div class="login-body">
        <div id="registerError"></div>

        <div class="input-group">
            <label class="input-label">Usuário</label>
            <div class="input-wrap">
                <span class="input-icon">◈</span>
                <input type="text" class="login-input" id="reg_username" placeholder="user_id" autocomplete="username">
                <div class="input-line"></div>
            </div>
        </div>

        <div class="input-group">
            <label class="input-label">E-mail</label>
            <div class="input-wrap">
                <span class="input-icon">◉</span>
                <input type="email" class="login-input" id="reg_email" placeholder="seu@email.com" autocomplete="email">
                <div class="input-line"></div>
            </div>
        </div>

        <div class="input-group">
            <label class="input-label">Senha</label>
            <div class="input-wrap">
                <span class="input-icon">◆</span>
                <input type="password" class="login-input" id="reg_password" placeholder="mínimo 6 caracteres" autocomplete="new-password">
                <div class="input-line"></div>
            </div>
        </div>

        <div class="input-group">
            <label class="input-label">Confirmar Senha</label>
            <div class="input-wrap">
                <span class="input-icon">◆</span>
                <input type="password" class="login-input" id="reg_confirm" placeholder="repita a senha" autocomplete="new-password">
                <div class="input-line"></div>
            </div>
        </div>

        <button class="login-btn" id="registerBtn">CRIAR CONTA</button>
        <button class="login-btn btn-secondary" id="backToLoginBtn">← VOLTAR</button>
    </div>
    <div class="login-footer">
        <span><span class="status-dot"></span>SISTEMA ONLINE</span>
        <span>v6.4 ETH</span>
    </div>`;
}

// ════════════════════════════════════════════════════════════════════
// AUTENTICAÇÃO — LOGIN
// ════════════════════════════════════════════════════════════════════
async function doLogin() {
    const usernameEl = document.getElementById('username');
    const passwordEl = document.getElementById('password');
    const btn        = document.getElementById('loginBtn');
    const errEl      = document.getElementById('loginError');

    if (!usernameEl || !passwordEl || !btn) return;

    const username = usernameEl.value.trim();
    const password = passwordEl.value;

    if (!username || !password) return showError(errEl, 'PREENCHA OS CAMPOS');

    btn.classList.add('loading');
    btn.textContent = 'VERIFICANDO...';

    try {
        const res = await fetch('/auth/login', {
            method:  'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
            body:    JSON.stringify({ username, password }),
        });

        // FIX #8: trata 400/500 antes de tentar .json()
        if (!res.ok) {
            btn.classList.remove('loading');
            btn.textContent = 'AUTENTICAR';
            showError(errEl, res.status === 429 ? 'MUITAS TENTATIVAS — AGUARDE' : 'ERRO NO SERVIDOR (' + res.status + ')');
            return;
        }

        const data = await res.json();

        if (data.require_2fa) {
            document.getElementById('username').closest('.input-group').style.display = 'none';
            document.getElementById('password').closest('.input-group').style.display = 'none';
            document.getElementById('mfaBlock').style.display = 'block';
            btn.classList.remove('loading');
            btn.textContent = 'VALIDAR TOKEN';
            btn.removeEventListener('click', doLogin);
            btn.addEventListener('click', verify2FA);
            safeFocus('mfaCode');

        } else if (data.ok) {
            document.getElementById('loginCard').style.display = 'none';
            document.getElementById('bootScreen').style.display = 'block';
            runBootSequence();

        } else {
            btn.classList.remove('loading');
            btn.textContent = 'AUTENTICAR';
            showError(errEl, data.error || 'CREDENCIAIS INCORRETAS');
        }

    } catch (err) {
        console.error('Erro na conexão:', err);
        btn.classList.remove('loading');
        btn.textContent = 'AUTENTICAR';
        showError(errEl, 'ERRO DE CONEXÃO COM O SERVIDOR');
    }
}

// ════════════════════════════════════════════════════════════════════
// AUTENTICAÇÃO — 2FA
// ════════════════════════════════════════════════════════════════════
async function verify2FA() {
    const codeEl = document.getElementById('mfaCode');
    const btn    = document.getElementById('loginBtn');
    const errEl  = document.getElementById('loginError');
    if (!codeEl || !btn) return;

    btn.classList.add('loading');
    btn.textContent = 'VERIFICANDO...';

    try {
        const res = await fetch('/auth/mfa/verify-login', {
            method:  'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
            body:    JSON.stringify({ code: codeEl.value }),
        });

        if (!res.ok) {
            btn.classList.remove('loading');
            btn.textContent = 'VALIDAR TOKEN';
            showError(errEl, 'ERRO NO SERVIDOR (' + res.status + ')');
            return;
        }

        const data = await res.json();
        if (data.ok) {
            window.location.href = '/';
        } else {
            btn.classList.remove('loading');
            btn.textContent = 'VALIDAR TOKEN';
            showError(errEl, 'TOKEN INVÁLIDO');
        }

    } catch (err) {
        console.error('Erro na conexão:', err);
        btn.classList.remove('loading');
        btn.textContent = 'VALIDAR TOKEN';
        showError(errEl, 'ERRO DE CONEXÃO COM O SERVIDOR');
    }
}

// ════════════════════════════════════════════════════════════════════
// AUTENTICAÇÃO — REGISTRO
// ════════════════════════════════════════════════════════════════════
async function doRegister() {
    const usernameEl = document.getElementById('reg_username');
    const emailEl    = document.getElementById('reg_email');
    const passwordEl = document.getElementById('reg_password');
    const confirmEl  = document.getElementById('reg_confirm');
    const errEl      = document.getElementById('registerError');
    const btn        = document.getElementById('registerBtn');

    if (!usernameEl || !emailEl || !passwordEl || !confirmEl || !btn) return;

    const username = usernameEl.value.trim();
    const email    = emailEl.value.trim().toLowerCase();
    const password = passwordEl.value;
    const confirm  = confirmEl.value;
    // Password complexity check
    const passwordRegex = /^(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%&*]).{6,}$/;
    if (!passwordRegex.test(password)) {
        showModal('Regras de Senha', '<ul><li>Pelo menos uma letra maiúscula</li><li>Pelo menos um número</li><li>Pelo menos um caractere especial parmi: ! @ # $ % & *</li><li>Mínimo de 6 caracteres</li></ul>');
        return;
    }

    // Validações no frontend
    if (!username || !email || !password) {
        showError(errEl, 'PREENCHA TODOS OS CAMPOS'); return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        showError(errEl, 'E-MAIL INVÁLIDO'); return;
    }
    if (password !== confirm) {
        showError(errEl, 'AS SENHAS NÃO COINCIDEM'); return;
    }

    btn.classList.add('loading');
    btn.textContent = 'CRIANDO CONTA...';

    try {
        const res = await fetch('/auth/register', {
            method:  'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
            body:    JSON.stringify({ username, email, password }),
        });

        // FIX #8: nunca deixar o loader rodando em caso de erro HTTP
        const data = await res.json().catch(() => ({}));

        btn.classList.remove('loading');
        btn.textContent = 'CRIAR CONTA';

        if (!res.ok) {
            if (res.status === 409) {
                showModal('Erro no Cadastro', 'Este e-mail ou nome de usuário já está sendo utilizado.');
                return;
            }
            showError(errEl, data.error || 'ERRO ' + res.status);
            return;
        }

        if (data.ok) {
            showLogin();
            // FIX #5: usa safeFocus em vez de .focus() direto
            const usernameLogin = document.getElementById('username');
            if (usernameLogin) usernameLogin.value = username;
            safeFocus('password');
        } else {
            showError(errEl, data.error || 'ERRO AO CRIAR CONTA');
        }

    } catch (e) {
        console.error('Erro no registro:', e);
        btn.classList.remove('loading');
        btn.textContent = 'CRIAR CONTA';
        showError(errEl, 'ERRO DE CONEXÃO COM O SERVIDOR');
    }
}

// ════════════════════════════════════════════════════════════════════
// LISTENERS — bloco único, sem duplicatas  (FIX #2)
// ════════════════════════════════════════════════════════════════════
document.getElementById('mainStartBtn').addEventListener('click', () => {
    document.getElementById('startScreen').style.display = 'none';
    document.getElementById('loginCard').style.display   = 'block';
    // FIX #1: showLoginCard() removida — referenciava 'startBtn' que não existe
    safeFocus('username');
});

document.getElementById('loginBtn').addEventListener('click', doLogin);
document.getElementById('registerNavBtn').addEventListener('click', showRegister);

// Password Modal Functions
function showModal(title, message) {
    const modal = document.getElementById('infoModal');
    if (!modal) {
        console.error('Modal element not found');
        return;
    }
    document.getElementById('modalTitle').textContent = title;
    document.getElementById('modalMessage').innerHTML = message;
    modal.style.display = 'block';
}

function hideModal() {
    const modal = document.getElementById('infoModal');
    if (!modal) {
        console.error('Modal element not found');
        return;
    }
    modal.style.display = 'none';
}

// Attach close event
document.addEventListener('DOMContentLoaded', function() {
    var modal = document.getElementById('infoModal');
    var span = document.getElementsByClassName('close')[0];
    if (span) {
        span.onclick = function() { modal.style.display = 'none'; }
    }
    window.onclick = function(event) {
        if (event.target == modal) {
            modal.style.display = 'none';
        }
    }
});

