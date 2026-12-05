# AmtechBot — Bot de Trading Automatizado (ETH/USDT)

Projeto desenvolvido como parte do portfólio do curso de **Análise e Desenvolvimento de Sistemas (ADS)**.

Trata-se de um bot de trading automatizado para o par **ETH/USDT** no mercado à vista (spot) da **Bybit**, com dashboard web em Flask, autenticação de usuários, gerenciamento de processos, notificações via Telegram e uma camada de segurança dedicada (Envelope Encryption, Argon2id, 2FA, CSRF, rate limiting, honeypot e audit log).

> **Status:** funcional em ambiente de desenvolvimento/homologação. Roadmap de produção (isolamento multiusuário real, PostgreSQL, HTTPS, etc.) documentado em `utility/arquitetura_roadmap_producao.md` e no CHANGELOG.

---

## 📋 Sumário

- [Sobre o projeto](#-sobre-o-projeto)
- [Funcionalidades](#-funcionalidades)
- [Stack e tecnologias](#-stack-e-tecnologias)
- [Arquitetura](#-arquitetura)
- [Banco de dados](#-banco-de-dados)
- [Segurança dos dados](#-seguranca-dos-dados)
- [Variáveis de ambiente (`.env`)](#-variaveis-de-ambiente-env)
- [Instalação e execução](#-instalacao-e-execucao)
- [Como usar o dashboard](#-como-usar-o-dashboard)
- [Roadmap para produção](#-roadmap-para-producao)
- [CHANGELOG (migração CoinEx → Bybit)](#-changelog-migracao-coinex--bybit)
- [Licença](#-licenca)

---

## 🎯 Sobre o projeto

O **AmtechBot** é um sistema de negociação automatizada que:

1. Conecta à exchange **Bybit** via SDK oficial (`pybit`).
2. Analisa o mercado ETH/USDT em três timeframes (5min, 15min e 1h).
3. Decide, com base em indicadores técnicos e um "Comandante" de confiança, quando entrar (compra) e sair (venda) de posições.
4. Gerencia risco com stop loss, breakeven, trailing stop, take-profit parcial e cooldown após stop.
5. Oferece um **dashboard web** para cadastro de usuários, configuração de chaves de API, acompanhamento de trades, controle do bot e suporte via tickets.
6. É monitorado por um **watchdog** independente que alerta pelo Telegram se o dashboard ou os bots saírem do ar.

Foi desenvolvido com foco em **segurança de dados**: credenciais de exchange são cifradas com Envelope Encryption (DEK + KEK), senhas com Argon2id + pepper, e o acesso administrativo crítico exige verificação via HMAC (super-admin).

---

## ⚙️ Funcionalidades

### 1. Bot de trading automático (ETH/USDT spot)
- Execução de ordens de mercado na Bybit via `pybit.unified_trading.HTTP`.
- Símbolo restrito a uma **whitelist** (`ALLOWED_MARKETS = {"ETHUSDT"}`): qualquer tentativa de ordem fora dela é bloqueada (`MarketNotAllowedError`) e nunca é enviada à exchange.
- Leitura de saldo, posição, preço atual, informações do par (stepSize, minQty, minNotional) e preenchimento de ordens.

### 2. Estratégias de entrada
O bot opera em um de quatro modos, escolhidos pelo **Comandante v2**:

| Modo | Descrição |
|------|-----------|
| **PUMP** | Detecta início de movimento de alta com aceleração de candle, volume, momentum e RSI com fôlego. |
| **PUMP Vertical** | Gate separado para rajadas rápidas (movimento vertical em poucos candles), tolerando RSI alto até 92. |
| **REVERSAL** | Compra de reversão em correções dentro de tendência (RSI sobrevenda, candle de alta, baixa volatilidade). |
| **STANDBY** | Nenhum modo atingiu o limiar de confiança; o bot aguarda sem operar. |

Filtros de sanidade (`is_market_safe`) bloqueiam entradas quando: preço abaixo da EMA200, EMA20 sem folga sobre EMA50, RSI acima do limite, volatilidade excessiva (ATR), RSI sobrecomprado, ou EMA20 muito abaixo da EMA50 no modo PUMP.

### 3. Comandante v2 (multi-timeframe)
- Contexto MTF (`MtfContext`) com indicadores de 1h e 15min cacheados por candle de 5min.
- Filtro `is_higher_tf_aligned()` valida alinhamento dos timeframes superiores antes de permitir entrada (fail-open se dados da API estiverem ausentes, com log de aviso).
- Scores de confiança para PUMP e REVERSAL com **histerese** (entrada mais exigente que manutenção) e **pesos por performance recente** dos últimos 20 trades.
- Filtro anti-**VELOCITY_STOP**: bloqueia PUMP quando h1_RSI > 70 **e** preço > 3% acima da EMA50(1h) — padrão de "perseguir o pump tarde demais", identificado por análise de trades históricos.

### 4. Gestão de risco e saída
- Stop loss configurável por usuário (padrão 1.3%).
- Trailing stop, take-profit parcial e breakeven (stop movido para custo após gatilho de lucro).
- `dynamic_stop` e `breakeven_active` persistidos no banco para sobreviver a reinicializações.
- Cooldown pós-STOP: após um stop, o score mínimo de entrada sobe e o RSI exigido cai (ex: < 38) por 60 min.
- Guard de velocidade: saída imediata se o preço cair > 0.35% em dois ticks consecutivos (~10s), ajustado por ATR.

### 5. Dashboard web (Flask)
- **Login / cadastro / 2FA (TOTP)** com Argon2id + pepper.
- **Área do usuário:** visualização de saldo, posições, histórico de trades, estatísticas (win rate, PnL), configuração de parâmetros de risco e chaves de API da Bybit.
- **Painel administrativo (`/admin`):** criar/deletar/promover usuários, limpar credenciais, resetar 2FA, start/stop do bot, visualização de logs em tempo real (SSE), estatísticas do sistema, backup manual.
- **Sistema de tickets de suporte** com categorias, prioridades e status.
- **Health check (`/health`):** verifica banco, Redis (se configurado) e quantidade de bots rodando vs esperados. Sem autenticação e sem expor dados sensíveis.

### 6. Watchdog e observabilidade
- **`bot_watcher.py`**: gerencia processos `bot_v6.py` por usuário com retry, backoff exponencial (até 5 min) e reset de crash_count após 5 min de uptime estável. Roda como processo separado do Flask (evita lock no SQLite).
- **`watchdog.py`**: monitora independente que faz GET no `/health` a cada intervalo e alerta pelo Telegram quando o nível muda (ok/degradado/down), com re-alerta periódico.
- **`json_logging.py`**: logging estruturado em JSON Lines (`.jsonl`) com rotação diária (14 dias), para correlação de eventos por `user_id`, `ip`, `action`.
- Notificações de **trades** via Telegram em canal separado das alertas de infra (`telegram_trade_notify.py`).

### 7. Camadas de defesa e segurança
- **Honeypot:** rotas-isca (`/wp-admin`, `/.env`, `/.git/`, `/phpmyadmin`, etc.) logam IP/path/user-agent, bloqueiam o IP imediatamente via rate-limit progressivo e retornam 404 genérico.
- **Audit log:** ações sensíveis (login, 2FA, troca de API key, start/stop do bot, ações de admin) registradas com `user_id`, `ip`, `user_agent`, `resultado`.
- **CSRF protection** (Flask-WTF) em formulários e ações POST.
- **Rate limiting** de login (Flask-Limiter).
- **CSP** (Content Security Policy) no dashboard.

---

## 🧰 Stack e tecnologias

| Camada | Tecnologia | Versão (approx.) | Uso |
|--------|-----------|------------------|-----|
| Linguagem | Python | 3.14 | Backend, bot, scripts |
| Framework web | Flask | 3.1.3 | Dashboard e API |
| ORM / Banco | Flask-SQLAlchemy + SQLAlchemy | 3.1.1 / 2.0.49 | Modelo de dados (SQLite em dev) |
| Banco de dados | SQLite | — | Desenvolvimento e homologação |
| Exchange | Bybit SDK (`pybit`) | — | Ordens, saldo, candles, ticker, order book |
| Criptografia | `cryptography`, `pycryptodome` | 50.0.0 / 3.23.0 | AES-256-GCM, Envelope Encryption |
| Hash de senha | `argon2-cffi`, `bcrypt` | 25.1.0 / 5.0.0 | Argon2id + pepper; suporte a bcrypt legado |
| 2FA | `pyotp` | 2.9.0 | TOTP |
| Sessões / CSRF | `Flask-Login`, `Flask-WTF`, `itsdangerous` | 0.6.3 / 1.3.0 / 2.2.0 | Autenticação e proteção CSRF |
| Rate limit | `Flask-Limiter` + `limits` | 4.1.1 / 5.8.0 | Limite de tentativas de login |
| Variáveis de ambiente | `python-dotenv` | 1.2.2 | Carregamento do `.env` |
| Análise de dados | `pandas`, `numpy`, `scipy` | 3.0.0 / 2.4.1 / 1.18.0 | Indicadores, backtest, Monte Carlo |
| Monitoramento | `psutil`, `requests`, `tenacity` | 7.2.2 / 2.33.0 / 9.1.4 | Stats do sistema, HTTP, retry |
| Notificações | Telegram Bot API | — | Alertas de infra e de trades |
| Frontend | HTML5, CSS3, JavaScript (vanilla) | — | Dashboard, gráficos (Chart.js UMD) |
| Sistema | Windows 10/11, Git, GitHub | — | Desenvolvimento e versionamento |
| Ambiente isolado | `venv` | — | Dependências do projeto |

> **Nota de portfólio:** o banco atual é SQLite (arquivo único), ideal para estudo e homologação. O `utility/arquitetura_roadmap_producao.md` documenta a migração planejada para PostgreSQL + isolamento de processos para virar SaaS.

---

## 🏗️ Arquitetura

```
┌─────────────────┐      ┌──────────────────┐      ┌─────────────────┐
│   Navegador     │◄────►│  Flask (Dashboard│      │   Bybit (API)   │
│   (HTML/JS)     │      │   + Login/2FA)   │      │   (REST/WSS)    │
└─────────────────┘      └────────┬─────────┘      └────────┬────────┘
                                 │                           │
                                 │ HTTP                      │ HTTPS
                                 ▼                           ▼
                    ┌──────────────────────┐      ┌─────────────────┐
                    │  SQLAlchemy / SQLite │      │  pybit (SDK)    │
                    │  trading_bot.db      │      │  ordens/saldo   │
                    └──────────────────────┘      └─────────────────┘
                                 ▲
                                 │
                    ┌──────────────────────┐
                    │  bot_v6.py (processo │────┬─► Telegram (trades)
                    │  por usuário)        │    │   notificações
                    └──────────────────────┘    │
                                 ▲              │
                    ┌──────────────────────┐    │
                    │ bot_watcher.py       │────┘
                    │ (gerencia bots,      │
                    │  retry/backoff)      │
                    └──────────────────────┘
                                 ▲
                    ┌──────────────────────┐
                    │  watchdog.py         │────┬─► Telegram (infra)
                    │  (monitora /health)  │    │   alertas
                    └──────────────────────┘    └─────────────────┘
```

**Fluxo de uma ordem de compra:**
1. `bot_v6.py` busca candles da Bybit (`fetch_candles`).
2. Calcula indicadores (`app/indicators.py`) e scores (Comandante v2).
3. Valida alinhamento MTF (`is_higher_tf_aligned`) e sanidade de mercado (`is_market_safe`).
4. Se aprovado, chama `place_market_order` — que primeiro consulta a **whitelist** (`ALLOWED_MARKETS`) e só então envia à Bybit.
5. Confirma preenchimento (`get_order_fill`), grava trade no banco (`log_trade_db`), notifica Telegram (`notify_buy`) e cria posição (`save_position`).

---

## 🗄️ Banco de dados

Banco: `app/database/trading_bot.db` (SQLite, WAL mode, `busy_timeout=10s`).

Tabelas principais:

| Tabela | Finalidade |
|--------|------------|
| `users` | Usuários, senhas hash (Argon2id), configurações de risco, `bot_enabled`, `totp_secret`, `admin_key_hash`. |
| `api_credentials` | Chaves de API da Bybit **cifradas** (Envelope Encryption), uma por usuário, `exchange='bybit'`. |
| `trades` | Histórico de trades com indicadores no momento da entrada (5min + MTF 1h/15min), PnL, motivo de saída. |
| `positions` | Posições abertas com `breakeven_active` e `dynamic_stop` persistidos. |
| `support_tickets` / `ticket_messages` | Tickets de suporte dos usuários. |
| `audit_log` | Log de ações sensíveis (quem, quando, IP, ação, resultado). |
| `honeypot_hits` | Acessos a rotas-isca (IP, path, user-agent, timestamp). |

Todas as escritas usam `_write_lock` + WAL para evitar `database is locked` entre Flask, bot e watcher.

---

## 🔐 Segurança dos dados

Esta é uma das partes mais importantes do projeto, pensada desde o início para um portfólio que evidencia boas práticas de AppSec.

### 1. Armazenamento de credenciais de exchange — Envelope Encryption
Cada credencial (api_key / secret_key) é cifrada individualmente:

- **DEK (Data Encryption Key):** chave AES-256 aleatória gerada por credencial (`os.urandom(32)`).
- **KEK (Key Encryption Key):** `AES_KEY` do `.env` (32 bytes hex), nunca gravada no banco.
- O plaintext é cifrado com a DEK via **AES-256-GCM** (AEAD, nonce aleatório).
- A DEK é cifrada com a KEK via **AES-256-GCM** (nonce derivado deterministically da KEK via HMAC-SHA256).
- Token serializado (base64url): `version(0x03) | enc_dek(60) | nonce_data(12) | ciphertext+N`.

**Por que isso importa:** se o banco vazar, o atacante tem DEKs cifradas mas não a KEK (que está só no `.env`). Se o `.env` vazar, o atacante tem a KEK mas não os dados cifrados no banco. **Ambos precisam ser comprometidos simultaneamente.** Há suporte a descriptografar tokens legados (Fernet `0x80` e AES direto `0x02`) e re-cifrá-los no formato envelope.

### 2. Hash de senhas — Argon2id + Pepper
- Senhas hasheadas com **Argon2id** (vencedor do Password Hashing Competition 2015, recomendado pelo OWASP), parâmetros: `time_cost=3`, `memory_cost=65536` (64 MB), `parallelism=4`.
- **Pepper** (`PASSWORD_PEPPER` no `.env`) concatenado antes do hash — segredo externo que nunca entra no banco. Mesmo com dump completo do banco, sem o pepper os hashes são inúteis.
- Suporte a migração transparente de hashes `bcrypt` legados (`$2b$`, `$2a$`).

### 3. Isolamento de segredos
No startup, `validate_security_config()` verifica que `AES_KEY`, `PASSWORD_PEPPER`, `FLASK_SECRET_KEY`, `FERNET_KEY/ENCRYPTION_KEY` e `ADMIN_MASTER_KEY` são **valores distintos**. Reuso de um mesmo segredo para duas finalidades anula o isolamento: comprometer uma comprometia as demais.

### 4. Super-administrador
Ações críticas (deletar usuário, promover a admin, resetar 2FA, backup) exigem `_is_superadmin()`:
1. `is_admin = 1` no banco **E**
2. `HMAC-SHA256(ADMIN_MASTER_KEY, username)` confere com `admin_key_hash` armazenado (comparação em tempo constante, `hmac.compare_digest`).
Sem `ADMIN_MASTER_KEY`, fallback dev permite apenas `user.id == 1`.

### 5. Controle de acesso e requisições
- **CSRF** (Flask-WTF) em todos os formulários POST e ações sensíveis.
- **Rate limiting** de login (Flask-Limiter) contra brute force.
- **2FA TOTP** obrigatório via `pyotp`; admin pode resetar o segredo de um usuário.
- **Honeypot:** rotas-isca clássicas de scanners (`/.env`, `/wp-admin`, `/.git/`, `/phpmyadmin`, etc.) logam o hit e bloqueiam o IP imediatamente (5 falhas simuladas = bloqueio progressivo de 5 min na primeira tentativa real). Retornam 404 genérico, nunca revelam que são monitoradas.
- **Audit log:** login, 2FA, troca de API key, start/stop do bot e ações de admin são registrados com `user_id`, `ip`, `user_agent`, `resultado`.

### 6. Execução do bot — credenciais só em RAM
`UserContext` (engine_context) é um dataclass `frozen=True` que carrega as chaves descriptografadas **apenas em RAM** para a sessão do bot. Seu `__repr__` omite as chaves para evitar vazamento em logs. As chaves nunca são persistidas nesse objeto de contexto.

### 7. Filtros de mercado e sanidade
- Whitelist de mercado (`ETHUSDT` apenas): ordens para qualquer outro par são rejeitadas com `MarketNotAllowedError` antes de sair do processo.
- Validação de tamanho mínimo de `api_key` (15) e `secret_key` (20), ajustada para chaves da Bybit.
- Validação de parâmetros de risco em rangos seguros (stop loss 0.5%–5%, etc.).
- `is_market_safe()` bloqueia entradas em condições adversas (EMA200, RSI, ATR, etc.).

### 8. Arquivos e segredos fora do Git
`.env`, `.fernet_key`, `.secret_key`, banco `*.db`, `logs/`, `backups/` estão no `.gitignore` e **nunca** devem ser versionados. O backup automático (painel admin) exclui propositalmente `.env` e `.secret_key`.

---

## ⚙️ Variáveis de ambiente (`.env`)

Copie `.env.example` para `.env` e preencha com seus valores reais. O `.env` **não sobe no GitHub** (já consta no `.gitignore`).

```env
# ==============================================================================
# TRADER_BOT — .env.example
# Copie este arquivo para .env e preencha os valores reais.
# NUNCA suba o .env para o GitHub (já está no .gitignore).
# Gere segredos com: python -c "import secrets; print(secrets.token_hex(32))"
# ==============================================================================

# ── Flask / sessões ──
FLASK_SECRET_KEY=cole_aqui_um_segredo_de_64_caracteres

# ── Envelope Encryption (KEK) — protege as chaves de API da Bybit ──
AES_KEY=cole_aqui_64_caracteres_hex

# ── Pepper para Argon2id (senhas dos usuários) ──
PASSWORD_PEPPER=cole_aqui_128_caracteres_hex

# ── Chave mestre do super-admin (HMAC) ──
ADMIN_MASTER_KEY=cole_aqui_um_segredo_forte

# ── Bybit (exchange) ──
BYBIT_TESTNET=False
# BYBIT_API_KEY e BYBIT_API_SECRET são cadastradas pelo usuário pelo dashboard,
# não precisam estar obrigatoriamente aqui (podem ficar só no banco cifradas).

# ── Telegram — infra / observabilidade (watchdog) ──
TELEGRAM_BOT_TOKEN=seu_token_do_bot_telegram
TELEGRAM_CHAT_ID=seu_chat_id

# ── Telegram — trades (canal separado do infra) ──
TELEGRAM_BOT_TOKEN_TRADES=seu_token_do_bot_de_trades
TELEGRAM_CHAT_ID_TRADES=seu_chat_id_de_trades

# ── Watchdog ──
HEALTH_URL=http://127.0.0.1:5000/health
WATCHDOG_INTERVAL_S=60
WATCHDOG_REALERT_MIN=30

# ── Legado (opcional — só se houver tokens Fernet/AES antigos) ──
# FERNET_KEY=...
# ENCRYPTION_KEY=...
```

---

## 🚀 Instalação e execução

### 1. Clone o repositório
```bash
git clone git@github.com:amtechfront/AmTechBOT.git
cd AmTechBOT
git checkout sec
```

### 2. Crie o ambiente virtual e instale dependências
```bash
python -m venv venv
# Windows (Git Bash):
source venv/Scripts/activate
pip install -r requirements.txt
pip install pybit  # dependência da migração Bybit (não listada no requirements.txt antigo)
```

### 3. Configure o ambiente
```bash
cp .env.example .env
# Edite .env com seus valores reais (chaves Bybit, tokens Telegram, segredos)
```

### 4. Inicialize o banco de dados
```bash
python -c "from app.database.db_manager import init_db; init_db()"
```

### 5. Rode o dashboard e o watcher (terminais separados)
```bash
# Terminal 1 — dashboard Flask
python app/dashboard/dashboard_server.py

# Terminal 2 — watcher (inicia/encerra bots conforme bot_enabled no banco)
python bot_watcher.py
```

### 6. (Opcional) Watchdog de infra
```bash
python watchdog.py
```

Acesse o dashboard em `http://127.0.0.1:5000`.

> **Observação de ambiente:** neste Windows 10/11, o servidor Flask em modo dev pode não responder HTTP (problema conhecido de ambiente). O build compila normalmente. Para testes, use o servidor direto acima; em produção o roadmap indica Gunicorn/uWSGI atrás de reverse proxy com HTTPS.

---

## 🖥️ Como usar o dashboard

1. **Cadastre-se** (ou peça ao admin para criar seu usuário).
2. Ative o **2FA** no seu perfil.
3. Na aba **API Settings**, cadastre suas chaves da Bybit (`api_key` / `secret_key`). Elas serão cifradas e salvas no banco.
4. Habilite o bot (`bot_enabled`) — o `bot_watcher.py` inicia o processo em até 30s.
5. Acompanhe trades, posições e estatísticas na tela principal.
6. Admins acessam `/admin` para gerenciar usuários, ver logs em tempo real, gerenciar tickets de suporte e fazer backup.

---

## 🗺️ Roadmap para produção

Detalhado em `utility/arquitetura_roadmap_producao.md`:

| Fase | Objetivo |
|------|----------|
| **FASE 0** (pronta) | Segurança base: Envelope Encryption, Argon2id, 2FA, CSRF, rate limit, honeypot, audit log, schema com constraints. |
| **FASE 1** | Isolamento multiusuário real, fila de jobs (Redis/Celery), migração SQLite → PostgreSQL, connection pooling. |
| **FASE 2** | Audit log estruturado, logging centralizado, alertas automáticos, health checks. |
| **FASE 3** | HTTPS (Let's Encrypt), reverse proxy (Nginx/Caddy), Gunicorn, backups automáticos testados, firewall/hardening do VPS, secrets manager. |
| **FASE 4** (legal) | Termos de uso, política de privacidade, disclaimer de risco financeiro, LGPD, API keys sem permissão de saque. |
| **FASE 5** | Onboarding, modo demo/sandbox, billing (Stripe), canal de suporte. |
| **FASE 6** | Beta fechado com 5–10 usuários de confiança antes do lançamento público. |

---

## 📜 CHANGELOG (migração CoinEx → Bybit)

Resumo do `CHANGELOG_bybit_migration.md` (setembro/2026):

- **Migração de exchange:** CoinEx encerrou o mercado à vista em 29/09/2026. Substituição de `app/api/coinex_api.py` por `app/api/bybit_api.py`, reescrito usando o SDK oficial `pybit` (elimina risco de bug na assinatura HMAC manual).
- `BYBIT_TESTNET` adicionado em `app/api/config.py` (False = produção, `api.bybit.com`).
- Dashboard atualizado para Bybit: endpoints de ticker, dropdown de exchange, mensagens de conexão, correção de exibição de erros de validação.
- `app/security.py`: limiar mínimo de `api_key` reduzido de 20 para 15 (chaves da Bybit são mais curtas).
- **Filtro anti-VELOCITY_STOP:** implementado em `app/bot_signals.py` e `app/bot_v6.py` com base em análise de 79 trades históricos (reduziu prejuízo simulado de -$4,41 para -$2,31; win rate de 55,7% para 59,4%).
- Seis bugs de integração corrigidos durante testes reais (ordem de colunas OHLC, strings vs números da Bybit, erro 401 testnet vs produção, saldo na carteira Funding, recv_window/relógio do Windows, divergência de colunas entre bot_v6.py e dashboard_server.py).

---

## 📄 Licença

Projeto educacional desenvolvido para portfólio de curso de ADS. Não é uma recomendação de investimento. Trading automatizado envolve risco real de perda de capital.

---

*Autor: Anderson M — Estudante de ADS | github.com/amtechfront/AmTechBOT*
