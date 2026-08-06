# ==============================================================================
# json_logging.py — Logging estruturado em JSON (Fase 2 — Observabilidade)
# Localização: TRADER_BOT/app/dashboard/json_logging.py
#
# Objetivo: adicionar um handler que grava CADA linha de log também em
# formato JSON (uma linha = um evento), em arquivo separado do dashboard.log
# em texto que já existe.
#
# IMPORTANTE — não substitui nada que já existe:
#   • dashboard.log (texto) continua exatamente como está — a rota
#     /admin/logs/stream faz streaming ao vivo dele, então mexer nesse
#     arquivo quebraria o log viewer do painel admin.
#   • Este módulo apenas ADICIONA um terceiro handler ao logger "dashboard"
#     já criado por _setup_logger() em dashboard_server.py.
#
# Por que JSON separado em vez de só grepar o texto:
#   • Com múltiplos processos de bot por usuário (Fase 1), você vai querer
#     filtrar "me dá tudo do user_id=7 entre 14:00 e 14:40" — em texto isso
#     é regex frágil; em JSON é `jq 'select(.user_id==7)'` ou um SELECT se
#     depois isso for pra um agregador.
#   • Cada linha já sai com user_id/ip/action quando disponíveis, via
#     `extra={...}` — não precisa mudar as chamadas de log.info() que já
#     existem no resto do código; extra é opcional.
#
# Rotação: diária, mantém 14 dias — suficiente pro estágio atual (beta
# fechado, poucos usuários). Quando crescer, trocar por envio a um
# agregador (Loki, etc.) é só trocar o handler, o formatter continua igual.
# ==============================================================================

import json
import logging
import logging.handlers
import os
import traceback

# Campos padrão do LogRecord — tudo que não é um destes veio de `extra={}`
# e deve ser incluído no JSON como campo próprio (ex: user_id, ip, action).
_STANDARD_FIELDS = frozenset({
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
    "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
    "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "taskName", "message",
})


class JsonFormatter(logging.Formatter):
    """
    Formata cada LogRecord como uma linha JSON única (JSON Lines / .jsonl).
    Campos extras passados via `logger.info("msg", extra={"user_id": 7})`
    aparecem como chaves de primeiro nível no JSON.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "line": record.lineno,
        }

        # Inclui campos extras (user_id, ip, action, result, etc.) sem exigir
        # que o resto do código mude — quem quiser correlação rica passa
        # extra={...}; quem não passar continua funcionando normalmente.
        for key, value in record.__dict__.items():
            if key not in _STANDARD_FIELDS and not key.startswith("_"):
                try:
                    json.dumps(value)  # só inclui se for serializável
                    payload[key] = value
                except (TypeError, ValueError):
                    payload[key] = str(value)

        if record.exc_info:
            payload["exception"] = "".join(
                traceback.format_exception(*record.exc_info)
            )

        return json.dumps(payload, ensure_ascii=False)


def attach_json_logging(
    logger: logging.Logger,
    log_dir: str,
    filename: str = "dashboard.jsonl",
    backup_days: int = 14,
) -> logging.Logger:
    """
    Adiciona um TimedRotatingFileHandler com formato JSON ao logger passado.
    Idempotente: se já foi chamado antes (ex: reload do Flask em modo debug),
    não duplica o handler.

    Uso em dashboard_server.py, logo após `logger = _setup_logger()`:

        from app.dashboard.json_logging import attach_json_logging
        attach_json_logging(logger, LOG_DIR)
    """
    marker = f"_json_handler_{filename}"
    if getattr(logger, marker, False):
        return logger

    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, filename)

    handler = logging.handlers.TimedRotatingFileHandler(
        path, when="midnight", backupCount=backup_days, encoding="utf-8", utc=True,
    )
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    setattr(logger, marker, True)

    logger.info(
        "[observabilidade] Logging JSON estruturado ativo.",
        extra={"log_path": path, "component": "json_logging"},
    )
    return logger
