"""
engine/context.py — UserContext: contrato de isolamento da Engine
TRADER_BOT/app/engine/context.py

Instanciado uma vez por sessão de bot. Todas as operações da engine
recebem este objeto — nunca buscam user_id de variáveis globais.
"""

from dataclasses import dataclass, field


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
        # Nunca loga api_key ou secret_key
        return f"UserContext(user_id={self.user_id}, username={self.username!r})"

    def __str__(self) -> str:
        return self.__repr__()

    @property
    def stop_loss(self) -> float:
        return float(self.settings.get("stop_loss", 0.015))

    @property
    def trailing_stop(self) -> float:
        return float(self.settings.get("trailing_stop", 0.008))

    @property
    def min_profit_to_trail(self) -> float:
        return float(self.settings.get("min_profit_to_trail", 0.015))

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

    Uso no worker:
        ctx = build_context("darkpsy")
        engine = TradingEngine(ctx)
        engine.run()
    """
    from app.database.db_manager import get_user
    from app.security import decrypt_credential

    user = get_user(username)
    if not user:
        raise ValueError(f"Usuário '{username}' não encontrado.")
    if not user.get("api_key"):
        raise ValueError(f"Usuário '{username}' sem chaves de API configuradas.")
    if not user.get("bot_enabled"):
        raise ValueError(f"Bot desabilitado para '{username}'.")

    api_key    = decrypt_credential(user["api_key"])
    secret_key = decrypt_credential(user["secret_key"] or "")
    if not api_key or not secret_key:
        raise ValueError(f"Falha ao descriptografar credenciais de '{username}'.")

    settings = {
        "stop_loss":           user.get("stop_loss",           0.015),
        "min_profit_to_trail": user.get("min_profit_to_trail", 0.015),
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
