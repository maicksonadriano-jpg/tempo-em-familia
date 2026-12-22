"""Dados de DEMONSTRAÇÃO (simulados) para visualizar o painel sem instalar o serviço."""

import datetime as _dt
import os
import random
import tempfile
import time

from . import config as cfgmod
from .db import UsageDB

DEMO_APPS = [
    ("firefox", "Firefox", 0.35),
    ("minecraft-launcher", "Minecraft", 0.25),
    ("org.gnome.Calculator", "Calculadora", 0.03),
    ("libreoffice-writer", "LibreOffice Writer", 0.12),
    ("com.discordapp.Discord", "Discord", 0.10),
    ("vlc", "VLC", 0.08),
]


def make_demo(user="lucas", days=60, seed=7):
    d = tempfile.mkdtemp(prefix="tempofamilia-demo-")
    config_path = os.path.join(d, "config.json")
    db_path = os.path.join(d, "usage.db")
    cfg = cfgmod.default_config()
    u = cfgmod.default_user()
    u["schedule"] = {str(i): (["07:00-12:00", "14:00-21:30"] if i < 5 else ["08:00-22:00"]) for i in range(7)}
    u["apps"] = {
        "minecraft-launcher": {"name": "Minecraft", "blocked": False, "match": ["minecraft"],
                               "daily_limit": {str(i): (90 if i >= 5 else 45) for i in range(7)}},
        "com.discordapp.Discord": {"name": "Discord", "blocked": True, "match": [],
                                   "daily_limit": {str(i): None for i in range(7)}},
    }
    cfg["users"][user] = u
    cfgmod.save(cfg, config_path)

    rnd = random.Random(seed)
    db = UsageDB(db_path)
    db.set_app_names({a: (n, None) for a, n, _w in DEMO_APPS})
    today = _dt.date.today()
    now = _dt.datetime.now()
    for back in range(days, -1, -1):
        day = today - _dt.timedelta(days=back)
        weekend = day.weekday() >= 5
        hours = list(range(9, 21)) if weekend else [7] + list(range(14, 21))
        for h in hours:
            ts = _dt.datetime.combine(day, _dt.time(h, 30))
            if ts > now:
                continue
            minutes = rnd.uniform(5, 55) if rnd.random() < 0.75 else 0
            if not minutes:
                continue
            remaining = minutes * 60
            for app, _n, w in DEMO_APPS:
                if app == "com.discordapp.Discord" and back < 20:
                    continue  # bloqueado nas últimas semanas
                share = remaining * w * rnd.uniform(0.5, 1.5)
                db.conn.execute(
                    "INSERT INTO usage(user, day, hour, app, seconds) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(user, day, hour, app) DO UPDATE SET seconds = seconds + excluded.seconds",
                    (user, day.isoformat(), h, app, share))
            db.add_usage(user, ts.timestamp(), remaining)
    db.conn.commit()
    t = time.time()
    for off, kind, det in ((3600 * 30, "login_denied", "Fora do horário permitido. Próximo horário: hoje às 07:00."),
                           (3600 * 20, "app_limit", "Minecraft"),
                           (3600 * 5, "app_blocked", "Discord"),
                           (3600 * 2, "warning", "Restam 15 min")):
        db.add_event(user, kind, det, ts=t - off)
    db.close()
    return config_path, db_path
