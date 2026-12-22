"""Regras puras (sem efeitos colaterais): o uso é permitido agora? quanto tempo resta?"""

import datetime as _dt
from dataclasses import dataclass
from typing import Optional

from . import WEEKDAYS
from .config import parse_interval, format_minutes

REASON_SCHEDULE = "schedule"
REASON_LIMIT = "limit"
REASON_BLOCKED = "blocked"


@dataclass
class Status:
    allowed: bool
    reason: Optional[str] = None          # por que não é permitido (ou o que limita o tempo)
    remaining: Optional[float] = None     # segundos restantes (None = ilimitado)
    message: str = ""


def _intervals(user_cfg, weekday):
    return sorted(parse_interval(t) for t in user_cfg["schedule"].get(str(weekday), []))


def _window_remaining(user_cfg, now):
    """Segundos até o fim da janela permitida atual (encadeando à meia-noite). 0 se fora."""
    minute = now.hour * 60 + now.minute + now.second / 60.0
    day = now.date()
    total = 0.0
    for offset in range(8):
        d = day + _dt.timedelta(days=offset)
        cursor = minute if offset == 0 else 0.0
        found = False
        for start, end in _intervals(user_cfg, d.weekday()):
            if start <= cursor < end:
                total += (end - cursor) * 60
                cursor = end
                found = True
        if not found:
            break
        if cursor < 24 * 60:
            break
    return total


def next_allowed_start(user_cfg, now):
    """Texto descrevendo o próximo início de janela permitida, ou '' se não houver."""
    minute = now.hour * 60 + now.minute
    for offset in range(8):
        d = now.date() + _dt.timedelta(days=offset)
        for start, _end in _intervals(user_cfg, d.weekday()):
            if offset == 0 and start <= minute:
                continue
            when = "hoje" if offset == 0 else ("amanhã" if offset == 1 else WEEKDAYS[d.weekday()].lower())
            return "%s às %s" % (when, format_minutes(start))
    return ""


def daily_limit_seconds(user_cfg, day):
    """Limite do dia (com tempo extra) em segundos, ou None se ilimitado."""
    limit = user_cfg["daily_limit"].get(str(day.weekday()))
    bonus = user_cfg.get("bonus", {}).get(day.isoformat(), 0)
    if limit is None:
        return None
    return (limit + bonus) * 60


def evaluate(user_cfg, now, used_today):
    """Avalia o usuário no instante `now`, dado o tempo de tela já usado hoje (s)."""
    if not user_cfg.get("enabled", True):
        return Status(True)

    window = _window_remaining(user_cfg, now)
    if window <= 0:
        nxt = next_allowed_start(user_cfg, now)
        msg = "Fora do horário permitido."
        if nxt:
            msg += " Próximo horário: %s." % nxt
        return Status(False, REASON_SCHEDULE, 0, msg)

    limit = daily_limit_seconds(user_cfg, now.date())
    limit_left = None if limit is None else max(0.0, limit - used_today)
    if limit_left is not None and limit_left <= 0:
        return Status(False, REASON_LIMIT, 0, "O tempo de uso de hoje acabou.")

    # A janela só "limita" se terminar antes da meia-noite seguinte em uso contínuo
    if limit_left is not None and limit_left <= window:
        return Status(True, REASON_LIMIT, limit_left)
    return Status(True, REASON_SCHEDULE, window)


def evaluate_app(app_cfg, day, used_today):
    """Avalia um aplicativo: bloqueado? limite diário atingido?"""
    if app_cfg.get("blocked"):
        return Status(False, REASON_BLOCKED, 0, "%s está bloqueado." % app_cfg["name"])
    limit = app_cfg.get("daily_limit", {}).get(str(day.weekday()))
    if limit is None:
        return Status(True)
    left = max(0.0, limit * 60 - used_today)
    if left <= 0:
        return Status(False, REASON_LIMIT, 0,
                      "O tempo de %s de hoje acabou." % app_cfg["name"])
    return Status(True, REASON_LIMIT, left)


def fmt_duration(seconds, short=False):
    seconds = int(round(seconds or 0))
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    if short:
        if h:
            return "%dh%02d" % (h, m)
        return "%d min" % m
    if h and m:
        return "%d h %d min" % (h, m)
    if h:
        return "%d h" % h
    if m:
        return "%d min" % m
    return "%d s" % seconds if seconds else "0 min"
