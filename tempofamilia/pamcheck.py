"""Verificação de login, chamada pelo pam_exec na fase 'account'.

Só é executada para membros do grupo tempofamilia-criancas (ver data/pam-config).
Sai com 0 para permitir e 1 para negar o login.
"""

import datetime as _dt
import os
import sys

from . import CONFIG_PATH, DB_PATH
from . import config as cfgmod
from .policy import evaluate


def check(user, config_path=CONFIG_PATH, db_path=DB_PATH, now=None):
    """Retorna (permitido, mensagem)."""
    cfg = cfgmod.load(config_path)
    ucfg = cfg["users"].get(user)
    if ucfg is None or not ucfg["enabled"]:
        return True, ""
    now = now or _dt.datetime.now()
    used = 0.0
    if os.path.exists(db_path):
        from .db import UsageDB
        db = UsageDB(db_path, readonly=True)
        try:
            used = db.used_seconds(user, now.date().isoformat())
        finally:
            db.close()
    status = evaluate(ucfg, now, used)
    return status.allowed, status.message


def main():
    user = os.environ.get("PAM_USER") or (sys.argv[1] if len(sys.argv) > 1 else "")
    if not user:
        return 0
    try:
        allowed, message = check(user)
    except Exception as exc:  # falha fechada para contas supervisionadas
        print("Tempo em Família: erro ao verificar o acesso (%s)." % exc)
        return 1
    if allowed:
        return 0
    print("Tempo em Família: acesso negado. %s" % message)
    try:
        from .db import UsageDB
        db = UsageDB(DB_PATH)
        db.add_event(user, "login_denied", message)
        db.close()
    except Exception:
        pass
    return 1
