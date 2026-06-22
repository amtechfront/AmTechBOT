"""
engine/context.py — UserContext: contrato de isolamento da Engine
TRADER_BOT/app/engine/engine_context.py

Instanciado uma vez por sessão de bot. Todas as operações da engine
recebem este objeto — nunca buscam user_id de variáveis globais.

CORREÇÕES v6.6:
  • Removido \n literal no import (causava SyntaxError)
  • Removida validação de api_key na tabela users (lógica contraditória:
    chaves estão em api_credentials, não em users.api_key diretamente)
  • build_context() agora valida credenciais via get_api_credentials()
    e só levanta erro se a tabela api_credentials não tiver entradas válidas
"""

from dataclasses import dataclass, field
from app.database.db_manager import get_api_credentials


@dataclass(frozen=True)
class UserContext:
    """
    Contexto imutável do usuário para uma sessão de bot.

    SEGURANÇA:
    - api_key e secret_key existem APENAS em RAM, nunca persistidos neste estado.
    - __repr__ omite as chaves para evitar vazamento em logs.
    - frozen=True → imutável após criação (sem risco de modificação acidental).
    """
    user_id:    int
    username:   str
    api_key:    str
    secret_key: str
    settings:   dict = field(default_factory=dict)

    def __repr__(self) -> str:
        return f"UserContext(user_id={self.user_id}, username={self.username!r})"

    def __str__(self) -> str:
        return self.__repr__()

    @property
    def stop_loss(self) -> float:
        return float(self.settings.get("stop_loss", 0.013))  # ← OTIMIZADO Monte Carlo

    @property
    def trailing_stop(self) -> float:
        return float(self.settings.get("trailing_stop", 0.008))

    @property
    def min_profit_to_trail(self) -> float:
        return float(self.settings.get("min_profit_to_trail", 0.016))  # ← OTIMIZADO Monte Carlo

    @property
    def tp_partial_pct(self) -> float:
        return float(self.settings.get("tp_partial_pct", 0.025))

    @property
    def tp_partial_qty(self) -> float:
        return float(self.settings.get("tp_partial_qty", 0.50))

    @property
    def risk_per_trade(self) -> float:
        return float(self.settings.get("risk_per_trade", 0.95))

    @property
    def bot_enabled(self) -> bool:
        return bool(self.settings.get("bot_enabled", 0))


def build_context(username: str) -> "UserContext":
    """
    Fábrica segura: carrega credenciais do banco e descriptografa em memória.
    Lança ValueError se o usuário não tiver credenciais válidas.

    Fluxo:
        1. Busca usuário na tabela users (configurações, bot_enabled)
        2. Busca credenciais descriptografadas em api_credentials via get_api_credentials()
        3. Valida que as chaves não estão vazias
        4. Retorna UserContext imutável com tudo pronto para uso

    Uso no worker:
        ctx = build_context("darkpsy")
        API_KEY    = ctx.api_key
        API_SECRET = ctx.secret_key
    """
    from app.database.db_manager import get_user

    # ── 1. Carrega dados do usuário (config + bot_enabled) ────────────────────
    user = get_user(username)
    if not user:
        raise ValueError(f"Usuário '{username}' não encontrado.")

    # bot_enabled é verificado no loop principal (is_bot_enabled()) — não aqui.
    # Bloquear no build_context impede o contexto de ser criado para checar o estado.

    # ── 2. Busca credenciais da tabela api_credentials (já descriptografadas) ─
    # NOTA: get_api_credentials() lê de api_credentials, não de users.api_key
    # A validação de api_key em users foi removida pois as chaves foram
    # migradas para api_credentials — checar lá é a fonte de verdade.
    creds = get_api_credentials(user["id"])

    if creds is None:
        raise ValueError(
            f"Credenciais não encontradas para '{username}' na tabela api_credentials. "
            f"Cadastre as chaves CoinEx no dashboard em /api/credentials."
        )

    api_key    = creds.get("api_key")    or ""
    secret_key = creds.get("secret_key") or ""

    if not api_key:
        raise ValueError(
            f"api_key vazia ou corrompida para '{username}'. "
            f"Recadastre as credenciais no dashboard."
        )

    if not secret_key:
        raise ValueError(
            f"secret_key vazia ou corrompida para '{username}'. "
            f"Recadastre as credenciais no dashboard."
        )

    # ── 3. Monta settings do usuário (carregados do banco a cada boot) ────────
    settings = {
        "stop_loss":           user.get("stop_loss",           0.013),  # ← OTIMIZADO Monte Carlo
        "min_profit_to_trail": user.get("min_profit_to_trail", 0.016),  # ← OTIMIZADO Monte Carlo
        "trailing_stop":       user.get("trailing_stop",       0.008),
        "tp_partial_pct":      user.get("tp_partial_pct",      0.025),
        "tp_partial_qty":      user.get("tp_partial_qty",      0.50),
        "risk_per_trade":      user.get("risk_per_trade",      0.95),
        "bot_enabled":         user.get("bot_enabled",         0),
    }

    return UserContext(
        user_id    = user["id"],
        username   = username,
        api_key    = api_key,
        secret_key = secret_key,
        settings   = settings,
    )