# ==============================================================================
# watchdog.py — Watchdog + alerta Telegram (Fase 2 — Observabilidade)
# Localização: TRADER_BOT/watchdog.py  (raiz do projeto, ao lado de run.py)
#
# Processo INDEPENDENTE do Flask e do bot_watcher.py — de propósito. Se o
# processo que ele está vigiando cair, ele precisa continuar rodando pra
# poder avisar. Rodar dentro do próprio dashboard_server.py (ex: como
# thread) não serviria: se o Flask travar, a thread trava junto e ninguém
# é avisado — exatamente o cenário do incidente real do bot_watcher.py
# parado que já te mordeu.
#
# O que ele faz, a cada WATCHDOG_INTERVAL_S segundos:
#   1. GET no /health do dashboard
#   2. Se a conexão falhar (timeout/recusada) => trata como "down" também —
#      isso cobre o caso do PRÓPRIO Flask estar fora do ar, não só o que
#      o /health reporta internamente
#   3. Decide o nível: ok / degraded / down
#   4. Só manda mensagem no Telegram quando o nível MUDA — evita spam de
#      "ainda down" a cada 60s. Enquanto o problema persistir, reforça o
#      alerta a cada WATCHDOG_REALERT_MIN minutos (default 30), pra não
#      deixar demorar a atenção de verdade se ninguém viu a primeira msg.
#
# Configuração via .env (mesmo arquivo que o resto do projeto já usa):
#   TELEGRAM_BOT_TOKEN=...
#   TELEGRAM_CHAT_ID=...
#   HEALTH_URL=http://127.0.0.1:5000/health      (default)
#   WATCHDOG_INTERVAL_S=60                        (default)
#   WATCHDOG_REALERT_MIN=30                       (default)
#
# Como rodar (Windows, seu setup):
#   - Manual/teste:  python watchdog.py
#   - Produção: Agendador de Tarefas do Windows, ação "Iniciar um programa",
#     disparo "Ao iniciar o computador" + reiniciar se falhar. Mesmo padrão
#     que você provavelmente já usa (ou vai usar) pro bot_watcher.py.
#   - Na VPS (Hetzner, quando migrar): systemd unit com Restart=always,
#     junto do bot_watcher.py e do gunicorn.
# ==============================================================================

import logging
import logging.handlers
import os
import sys
import time
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

_HERE = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(_HERE, ".env")
if os.path.exists(ENV_PATH):
    load_dotenv(ENV_PATH)

LOG_DIR = os.path.join(_HERE, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

HEALTH_URL = os.getenv("HEALTH_URL", "http://127.0.0.1:5000/health")
INTERVAL_S = int(os.getenv("WATCHDOG_INTERVAL_S", "60"))
REALERT_MIN = int(os.getenv("WATCHDOG_REALERT_MIN", "30"))
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Severidade crescente — usado só para decidir se "piorou" ou "melhorou"
_LEVEL_RANK = {"ok": 0, "degraded": 1, "down": 2}


def _setup_logger() -> logging.Logger:
    lg = logging.getLogger("watchdog")
    if lg.handlers:
        return lg
    lg.setLevel(logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] watchdog: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh = logging.handlers.TimedRotatingFileHandler(
        os.path.join(LOG_DIR, "watchdog.log"), when="midnight",
        backupCount=14, encoding="utf-8",
    )
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    lg.addHandler(fh)
    lg.addHandler(sh)
    return lg


log = _setup_logger()


def send_telegram(message: str) -> bool:
    """
    Envia mensagem via Telegram Bot API. Retorna False sem lançar exceção
    se não estiver configurado ou se a chamada falhar — um alerta que
    falha ao ser enviado não pode derrubar o loop do watchdog.
    """
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        log.warning(
            "[telegram] TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID não configurados "
            "no .env — alerta não enviado: %s", message,
        )
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"},
            timeout=10,
        )
        if resp.status_code != 200:
            log.error("[telegram] falha ao enviar (HTTP %s): %s", resp.status_code, resp.text[:300])
            return False
        return True
    except requests.RequestException as e:
        log.error("[telegram] erro de conexão ao enviar alerta: %s", e)
        return False


def check_health() -> tuple[str, dict]:
    """
    Retorna (nivel, detalhes). nivel em {"ok", "degraded", "down"}.
    Uma falha de conexão com o próprio dashboard conta como "down" —
    é o cenário mais grave: nem o /health está respondendo.
    """
    try:
        resp = requests.get(HEALTH_URL, timeout=10)
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code == 503:
            return "down", data
        status = data.get("status", "ok")
        if status not in _LEVEL_RANK:
            status = "degraded"
        return status, data
    except requests.RequestException as e:
        return "down", {"error": f"dashboard inacessível: {e}"}


def _format_alert(level: str, prev_level: str, details: dict) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    icons = {"ok": "✅", "degraded": "⚠️", "down": "🔴"}
    icon = icons.get(level, "❓")

    if level == "ok" and prev_level != "ok":
        header = f"{icon} <b>AmtechBot recuperado</b> — voltou a 'ok'"
    elif level == "down":
        header = f"{icon} <b>AmtechBot FORA DO AR</b>"
    else:
        header = f"{icon} <b>AmtechBot degradado</b>"

    lines = [header, f"Horário: {ts}"]

    checks = details.get("checks")
    if checks:
        db_ok = checks.get("database")
        redis = checks.get("redis", {})
        bots = checks.get("bots", {})
        lines.append(f"Banco: {'OK' if db_ok else 'FALHOU'}")
        if redis.get("configured"):
            lines.append(f"Redis: {'OK' if redis.get('ok') else 'FALHOU'}")
        if bots.get("expected") is not None:
            lines.append(
                f"Bots: {bots.get('running')}/{bots.get('expected')} rodando"
                + ("" if bots.get("match") else " ⚠️ ABAIXO DO ESPERADO")
            )
    elif "error" in details:
        lines.append(f"Detalhe: {details['error']}")

    return "\n".join(lines)


def run() -> None:
    log.info(
        "Watchdog iniciado | health_url=%s intervalo=%ss realerta=%smin telegram=%s",
        HEALTH_URL, INTERVAL_S, REALERT_MIN,
        "configurado" if (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID) else "NÃO configurado",
    )

    prev_level = "ok"
    last_alert_ts = 0.0
    realert_s = REALERT_MIN * 60

    while True:
        level, details = check_health()
        now = time.time()

        changed = level != prev_level
        # Reforça o alerta periodicamente enquanto o problema persistir,
        # mesmo sem mudança de nível — evita que um "down" de madrugada
        # vire só uma mensagem perdida no meio da noite.
        should_realert = (
            level != "ok" and not changed and (now - last_alert_ts) >= realert_s
        )

        if changed or should_realert:
            msg = _format_alert(level, prev_level, details)
            sent = send_telegram(msg)
            last_alert_ts = now
            log.info(
                "Status=%s (anterior=%s) | alerta_enviado=%s | motivo=%s",
                level, prev_level, sent, "mudança" if changed else "reforço periódico",
            )
        else:
            log.info("Status=%s (sem mudança)", level)

        prev_level = level
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        log.info("Watchdog encerrado manualmente (Ctrl+C).")
        sys.exit(0)
