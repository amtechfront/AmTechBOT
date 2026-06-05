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
    const colors    = ['var(--cyan)', 'var(--purple)', 'var(--magenta)', 'var(--green)'];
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
// CONFIGURAÇÕES E DADOS DO BOOT
// ════════════════════════════════════════════════════════════════════
const BOOT_LINES = [
    { text: '> AMTECHBOT v6.4 ETH — BOOT SEQUENCE INITIATED', cls: 'boot-hi', delay: 100 },
    { text: '> Loading kernel modules...', cls: '', delay: 333 },
    { text: '  [OK] market_feed.core', cls: 'boot-ok', delay: 444 },
    { text: '  [OK] coinex_api.connector', cls: 'boot-ok', delay: 555 },
    { text: '  [OK] strategy.engine v3.1', cls: 'boot-ok', delay: 666 },
    { text: '  [OK] risk.manager', cls: 'boot-ok', delay: 777 },
    { text: '  [OK] orderbook.stream ETHUSDT', cls: 'boot-ok', delay: 888 },
    { text: '  [OK] websocket.feed connected', cls: 'boot-ok', delay: 999 },
    { text: '> Running diagnostics...', cls: '', delay: 1111 },
    { text: '  [OK] latency: 12ms', cls: 'boot-ok', delay: 1222 },
    { text: '  [OK] balance feed: nominal', cls: 'boot-ok', delay: 1333 },
    { text: '  [OK] all systems nominal', cls: 'boot-ok', delay: 1444 },
    { text: '> AUTHENTICATION SUCCESS ■', cls: 'boot-hi', delay: 1555 },
];

// ════════════════════════════════════════════════════════════════════
// HELPER: lê o CSRF token do DOM
// ════════════════════════════════════════════════════════════════════
function getCsrfToken() {
    const el = document.getElementById('csrf_token');
    return el ? el.value : '';
}

// ════════════════════════════════════════════════════════════════════
// FLUXO DE NAVEGAÇÃO
// ════════════════════════════════════════════════════════════════════

// ✅ Listener único no mainStartBtn (sem duplicata)
document.getElementById('mainStartBtn').addEventListener('click', () => {
    document.getElementById('startScreen').style.display = 'none';
    document.getElementById('loginCard').style.display = 'block';
});

// Botão AUTENTICAR — chama doLogin()
document.getElementById('loginBtn').addEventListener('click', doLogin);

// ════════════════════════════════════════════════════════════════════
// MOTOR DO BOOT SEQUENCE
// ════════════════════════════════════════════════════════════════════
async function runBootSequence() {
    const bootContainer = document.getElementById('bootLines');
    const pctEl = document.getElementById('bootPct');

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

    setTimeout(() => {
        window.location.href = '/';
    }, 1000);
}

// ════════════════════════════════════════════════════════════════════
// NAVEGAÇÃO ENTRE TELAS
// ════════════════════════════════════════════════════════════════════
function showLoginCard() {
    const boot  = document.getElementById('bootScreen');
    const login = document.getElementById('loginCard');
    const btn   = document.getElementById('startBtn');

    document.body.classList.add('flicker-effect');

    btn.textContent           = '[ ACESSO LIBERADO ]';
    btn.style.color           = 'var(--green)';
    btn.style.borderColor     = 'var(--green)';
    btn.style.boxShadow       = '0 0 20px rgba(0,255,136,0.3)';
    btn.style.textShadow      = '0 0 10px var(--green)';
    btn.style.pointerEvents   = 'none';
    btn.style.letterSpacing   = '4px';

    setTimeout(() => {
        boot.style.transition = 'opacity 0.4s, transform 0.4s';
        boot.style.opacity    = '0';
        boot.style.transform  = 'translateY(-12px)';
        setTimeout(() => {
            document.body.classList.remove('flicker-effect');
            boot.style.display = 'none';
            login.classList.add('show');
            setTimeout(() => document.getElementById('username').focus(), 100);
        }, 400);
    }, 400);
}

function showRegister() {
    const login = document.getElementById('loginCard');
    const reg   = document.getElementById('registerCard');
    login.classList.remove('show');
    login.style.display = 'none';
    reg.style.display   = 'block';
    reg.classList.add('show');
    setTimeout(() => document.getElementById('reg_username').focus(), 100);
}

function showLogin() {
    const login = document.getElementById('loginCard');
    const reg   = document.getElementById('registerCard');
    reg.classList.remove('show');
    reg.style.display   = 'none';
    login.style.display = 'block';
    login.classList.add('show');
    setTimeout(() => document.getElementById('username').focus(), 100);
}

// ════════════════════════════════════════════════════════════════════
// HELPER DE ERRO
// ════════════════════════════════════════════════════════════════════
function showError(el, msg) {
    el.textContent = '⚠ ' + msg;
    el.classList.remove('show');
    void el.offsetWidth;
    el.classList.add('show');
}

// ════════════════════════════════════════════════════════════════════
// AUTENTICAÇÃO — LOGIN
// ════════════════════════════════════════════════════════════════════
async function doLogin() {
    const username = document.getElementById('username').value.trim();
    const password = document.getElementById('password').value;
    const btn      = document.getElementById('loginBtn');
    const errEl    = document.getElementById('loginError');

    if (!username || !password) return showError(errEl, 'PREENCHA OS CAMPOS');

    btn.classList.add('loading');
    btn.textContent = 'VERIFICANDO...';

    try {
        const res = await fetch('/auth/login', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': getCsrfToken()  // ✅ CSRF token incluído
            },
            body: JSON.stringify({ username, password })
        });

        if (!res.ok) {
            const errorText = await res.text();
            console.error('Erro do Servidor:', errorText);
            btn.classList.remove('loading');
            btn.textContent = 'AUTENTICAR';
            showError(errEl, 'ERRO NO SERVIDOR');
            return;
        }

        const data = await res.json();

        if (data.require_2fa) {
            // Esconde campos de usuário/senha
            document.getElementById('username').closest('.input-group').style.display = 'none';
            document.getElementById('password').closest('.input-group').style.display = 'none';

            // Exibe bloco 2FA
            document.getElementById('mfaBlock').style.display = 'block';
            btn.classList.remove('loading');
            btn.textContent = 'VALIDAR TOKEN';
            btn.removeEventListener('click', doLogin);
            btn.addEventListener('click', verify2FA);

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
    const code  = document.getElementById('mfaCode').value;
    const btn   = document.getElementById('loginBtn');
    const errEl = document.getElementById('loginError');

    btn.classList.add('loading');
    btn.textContent = 'VERIFICANDO...';

    try {
        const res = await fetch('/auth/mfa/verify-login', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': getCsrfToken()  // ✅ CSRF token incluído
            },
            body: JSON.stringify({ code })
        });

        if (!res.ok) {
            btn.classList.remove('loading');
            btn.textContent = 'VALIDAR TOKEN';
            showError(errEl, 'ERRO NO SERVIDOR');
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
    const username = document.getElementById('reg_username').value.trim();
    const password = document.getElementById('reg_password').value;
    const confirm  = document.getElementById('reg_confirm').value;
    const errEl    = document.getElementById('registerError');
    const btn      = document.getElementById('registerBtn');

    if (!username || !password) {
        showError(errEl, 'PREENCHA TODOS OS CAMPOS');
        return;
    }
    if (password !== confirm) {
        showError(errEl, 'AS SENHAS NÃO COINCIDEM');
        return;
    }
    if (password.length < 6) {
        showError(errEl, 'SENHA MÍNIMA: 6 CARACTERES');
        return;
    }

    btn.classList.add('loading');
    btn.textContent = 'CRIANDO CONTA';

    try {
        const res = await fetch('/auth/register', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': getCsrfToken()  // ✅ CSRF token incluído
            },
            body: JSON.stringify({ username, password }),
        });
        const data = await res.json();

        btn.classList.remove('loading');
        btn.textContent = 'CRIAR CONTA';

        if (data.ok) {
            showLogin();
            document.getElementById('username').value = username;
            document.getElementById('password').focus();
        } else {
            showError(errEl, data.error || 'ERRO AO CRIAR CONTA');
        }
    } catch (e) {
        btn.classList.remove('loading');
        btn.textContent = 'CRIAR CONTA';
        showError(errEl, 'ERRO DE CONEXÃO COM O SERVIDOR');
    }
}

// ════════════════════════════════════════════════════════════════════
// DISPARADORES DOS BOTÕES (Coloque isso antes das funções async)
// ════════════════════════════════════════════════════════════════════

// 1. Botão "INICIAR SISTEMA" na tela inicial
document.getElementById('mainStartBtn').addEventListener('click', () => {
    document.getElementById('startScreen').style.display = 'none';
    document.getElementById('loginCard').style.display = 'block';
});

// 2. Botão "AUTENTICAR" (Login)
document.getElementById('loginBtn').addEventListener('click', doLogin);

// 3. Botão "CRIAR NOVA CONTA"
document.getElementById('registerNavBtn').addEventListener('click', showRegister);