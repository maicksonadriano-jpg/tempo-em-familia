"""Leitura, validação e gravação da configuração (/etc/tempo-em-familia/config.json).

Formato (dias da semana: "0" = segunda ... "6" = domingo):

{
  "version": 1,
  "tick_seconds": 5,
  "idle_minutes": 5,
  "users": {
    "lucas": {
      "enabled": true,
      "action": "logout",              # "logout" ou "lock"
      "warn_minutes": [15, 5, 1],
      "schedule": {"0": ["07:00-21:00"], ...},   # janelas permitidas
      "daily_limit": {"0": 120, ..., "6": null}, # minutos; null = sem limite
      "bonus": {"2026-12-22": 30},               # tempo extra concedido no dia
      "apps": {
        "firefox": {
          "name": "Firefox",
          "blocked": false,
          "daily_limit": {"0": 60, ...},
          "match": ["firefox"]                    # nomes de processo / WM_CLASS extras
        }
      }
    }
  }
}
"""

import copy
import datetime as _dt
import json
import os
import re
import tempfile

from . import CONFIG_PATH

DAYS = [str(i) for i in range(7)]
SLOT_MINUTES = 30
SLOTS_PER_DAY = 24 * 60 // SLOT_MINUTES

_INTERVAL_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def default_user():
    return {
        "enabled": True,
        "action": "logout",
        "warn_minutes": [15, 5, 1],
        "schedule": {d: ["07:00-21:00"] for d in DAYS},
        "daily_limit": {d: (180 if d in ("5", "6") else 120) for d in DAYS},
        "bonus": {},
        "apps": {},
    }


def default_config():
    return {"version": 1, "tick_seconds": 5, "idle_minutes": 5, "users": {},
            # novas contas comuns passam a ser supervisionadas automaticamente;
            # "known" guarda as contas já vistas (não são inscritas de novo)
            "auto_enroll": {"enabled": False, "known": []}}


# ---------------------------------------------------------------- intervalos

def parse_interval(text):
    """'07:30-21:00' -> (450, 1260). Levanta ValueError se inválido."""
    m = _INTERVAL_RE.match(text)
    if not m:
        raise ValueError("intervalo inválido: %r" % text)
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    start, end = h1 * 60 + m1, h2 * 60 + m2
    if not (0 <= start < end <= 24 * 60) or m1 >= 60 or m2 >= 60:
        raise ValueError("intervalo inválido: %r" % text)
    return start, end


def format_minutes(minute):
    return "%02d:%02d" % divmod(minute, 60)


def format_interval(start, end):
    return "%s-%s" % (format_minutes(start), format_minutes(end))


def intervals_to_slots(intervals):
    """Lista de 'HH:MM-HH:MM' -> lista de 48 booleanos (blocos de 30 min)."""
    slots = [False] * SLOTS_PER_DAY
    for text in intervals:
        start, end = parse_interval(text)
        for i in range(SLOTS_PER_DAY):
            s = i * SLOT_MINUTES
            if s >= start and s + SLOT_MINUTES <= end:
                slots[i] = True
    return slots


def slots_to_intervals(slots):
    out, start = [], None
    for i, on in enumerate(list(slots) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            out.append(format_interval(start * SLOT_MINUTES, i * SLOT_MINUTES))
            start = None
    return out


# ---------------------------------------------------------------- validação

def _norm_limit_map(value):
    out = {}
    value = value if isinstance(value, dict) else {}
    for d in DAYS:
        v = value.get(d)
        out[d] = None if v is None else max(0, int(v))
    return out


def normalize_user(raw):
    """Completa campos ausentes e valida tipos. Levanta ValueError se inválido."""
    u = default_user()
    if not isinstance(raw, dict):
        raise ValueError("usuário deve ser um objeto")
    u["enabled"] = bool(raw.get("enabled", True))
    action = raw.get("action", "logout")
    if action not in ("logout", "lock"):
        raise ValueError("ação inválida: %r" % action)
    u["action"] = action
    u["warn_minutes"] = sorted({int(x) for x in raw.get("warn_minutes", [15, 5, 1]) if int(x) > 0},
                               reverse=True)
    sched = raw.get("schedule", u["schedule"])
    u["schedule"] = {}
    for d in DAYS:
        items = sched.get(d, [])
        for it in items:
            parse_interval(it)
        u["schedule"][d] = list(items)
    u["daily_limit"] = _norm_limit_map(raw.get("daily_limit", u["daily_limit"]))
    bonus = raw.get("bonus", {}) or {}
    u["bonus"] = {k: int(v) for k, v in bonus.items() if re.match(r"^\d{4}-\d{2}-\d{2}$", k)}
    u["apps"] = {}
    for app_id, a in (raw.get("apps") or {}).items():
        if not isinstance(a, dict):
            raise ValueError("app inválido: %r" % app_id)
        u["apps"][app_id] = {
            "name": str(a.get("name") or app_id),
            "blocked": bool(a.get("blocked", False)),
            "daily_limit": _norm_limit_map(a.get("daily_limit", {})),
            "match": [str(m) for m in a.get("match", []) if str(m).strip()],
        }
    return u


def normalize(raw):
    cfg = default_config()
    if not isinstance(raw, dict):
        raise ValueError("configuração deve ser um objeto")
    cfg["tick_seconds"] = min(60, max(2, int(raw.get("tick_seconds", 5))))
    cfg["idle_minutes"] = max(0, int(raw.get("idle_minutes", 5)))
    cfg["users"] = {name: normalize_user(u) for name, u in (raw.get("users") or {}).items()}
    ae = raw.get("auto_enroll") or {}
    cfg["auto_enroll"] = {"enabled": bool(ae.get("enabled", False)),
                          "known": sorted({str(k) for k in ae.get("known", [])})}
    return cfg


ADMIN_GROUPS = ("sudo", "admin", "wheel", "root", "tempofamilia-admin")


def regular_accounts():
    """Contas de pessoas (UID 1000–59999, com shell de login): {nome: é_administrador}."""
    import grp
    import pwd
    admins = set()
    for g in ADMIN_GROUPS:
        try:
            gr = grp.getgrnam(g)
        except KeyError:
            continue
        admins.update(gr.gr_mem)
        admins.update(p.pw_name for p in pwd.getpwall() if p.pw_gid == gr.gr_gid)
    out = {}
    for p in pwd.getpwall():
        if 1000 <= p.pw_uid < 60000 and not p.pw_shell.endswith(("nologin", "/false")):
            out[p.pw_name] = p.pw_name in admins
    return out


def new_accounts_to_enroll(cfg, accounts):
    """Contas comuns ainda não vistas que devem passar a ser supervisionadas."""
    if not cfg["auto_enroll"]["enabled"]:
        return []
    known = set(cfg["auto_enroll"]["known"]) | set(cfg["users"])
    return sorted(n for n, is_admin in accounts.items() if not is_admin and n not in known)


def load(path=CONFIG_PATH):
    with open(path, encoding="utf-8") as fh:
        return normalize(json.load(fh))


def load_or_default(path=CONFIG_PATH):
    try:
        return load(path)
    except FileNotFoundError:
        return default_config()


def prune_bonus(cfg, today=None, keep_days=7):
    today = today or _dt.date.today()
    cutoff = (today - _dt.timedelta(days=keep_days)).isoformat()
    for u in cfg["users"].values():
        u["bonus"] = {k: v for k, v in u["bonus"].items() if k >= cutoff}


def save(cfg, path=CONFIG_PATH):
    """Grava de forma atômica (arquivo temporário + rename) com permissão 0660."""
    cfg = normalize(copy.deepcopy(cfg))
    prune_bonus(cfg)
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o660)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return cfg
