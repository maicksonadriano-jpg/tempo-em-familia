"""Banco SQLite de uso: tempo de tela e por aplicativo, em blocos de 1 hora."""

import datetime as _dt
import os
import sqlite3
import time

from . import DB_PATH

SCREEN = ""  # chave do "app" que representa o tempo total de tela

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    user    TEXT    NOT NULL,
    day     TEXT    NOT NULL,      -- AAAA-MM-DD (hora local)
    hour    INTEGER NOT NULL,      -- 0..23
    app     TEXT    NOT NULL,      -- '' = tempo de tela total
    seconds REAL    NOT NULL DEFAULT 0,
    PRIMARY KEY (user, day, hour, app)
);
CREATE INDEX IF NOT EXISTS usage_user_day ON usage(user, day);
CREATE TABLE IF NOT EXISTS apps (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    icon TEXT
);
CREATE TABLE IF NOT EXISTS events (
    ts     REAL NOT NULL,
    user   TEXT NOT NULL,
    kind   TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
"""

EVENT_LABELS = {
    "login_denied": "Login negado",
    "session_ended": "Sessão encerrada",
    "session_locked": "Sessão bloqueada",
    "app_blocked": "Aplicativo fechado (bloqueado)",
    "app_limit": "Aplicativo fechado (limite atingido)",
    "warning": "Aviso de tempo",
    "bonus": "Tempo extra concedido",
    "auto_enrolled": "Nova conta supervisionada automaticamente",
}


class UsageDB:
    def __init__(self, path=DB_PATH, readonly=False):
        self.path = path
        self.readonly = readonly
        if readonly:
            self.conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        else:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            self.conn = sqlite3.connect(path, timeout=5)
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def close(self):
        self.conn.close()

    # ------------------------------------------------------------ escrita
    def add_usage(self, user, ts, seconds, apps=()):
        """Soma `seconds` ao tempo de tela e a cada app de `apps` no bloco de `ts`."""
        if seconds <= 0:
            return
        t = _dt.datetime.fromtimestamp(ts)
        day, hour = t.date().isoformat(), t.hour
        rows = [(user, day, hour, SCREEN, seconds)]
        rows += [(user, day, hour, a, seconds) for a in set(apps) if a]
        with self.conn:
            self.conn.executemany(
                "INSERT INTO usage(user, day, hour, app, seconds) VALUES (?,?,?,?,?) "
                "ON CONFLICT(user, day, hour, app) DO UPDATE SET seconds = seconds + excluded.seconds",
                rows)

    def set_app_names(self, mapping):
        """mapping: {app_id: (nome, ícone)}"""
        if not mapping:
            return
        with self.conn:
            self.conn.executemany(
                "INSERT INTO apps(id, name, icon) VALUES (?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name = excluded.name, icon = excluded.icon",
                [(k, v[0], v[1]) for k, v in mapping.items()])

    def add_event(self, user, kind, detail="", ts=None):
        with self.conn:
            self.conn.execute("INSERT INTO events(ts, user, kind, detail) VALUES (?,?,?,?)",
                              (ts or time.time(), user, kind, detail))

    def prune(self, keep_days=400):
        cutoff = (_dt.date.today() - _dt.timedelta(days=keep_days)).isoformat()
        with self.conn:
            self.conn.execute("DELETE FROM usage WHERE day < ?", (cutoff,))
            self.conn.execute("DELETE FROM events WHERE ts < ?", (time.time() - keep_days * 86400,))

    # ------------------------------------------------------------ leitura
    def used_seconds(self, user, day, app=SCREEN):
        row = self.conn.execute(
            "SELECT COALESCE(SUM(seconds), 0) FROM usage WHERE user=? AND day=? AND app=?",
            (user, day, app)).fetchone()
        return row[0]

    def used_by_app(self, user, day):
        return dict(self.conn.execute(
            "SELECT app, SUM(seconds) FROM usage WHERE user=? AND day=? AND app != '' GROUP BY app",
            (user, day)).fetchall())

    def hourly(self, user, day, app=SCREEN):
        out = [0.0] * 24
        for hour, secs in self.conn.execute(
                "SELECT hour, SUM(seconds) FROM usage WHERE user=? AND day=? AND app=? GROUP BY hour",
                (user, day, app)):
            out[hour] = secs
        return out

    def daily(self, user, start, end, app=SCREEN):
        """{dia: segundos} para dias em [start, end] (datas ISO)."""
        return dict(self.conn.execute(
            "SELECT day, SUM(seconds) FROM usage WHERE user=? AND app=? AND day BETWEEN ? AND ? "
            "GROUP BY day", (user, app, start, end)).fetchall())

    def per_app(self, user, start, end):
        """[(app_id, nome, segundos)] ordenado por tempo, no intervalo [start, end]."""
        return self.conn.execute(
            "SELECT u.app, COALESCE(a.name, u.app), SUM(u.seconds) AS s FROM usage u "
            "LEFT JOIN apps a ON a.id = u.app "
            "WHERE u.user=? AND u.app != '' AND u.day BETWEEN ? AND ? "
            "GROUP BY u.app ORDER BY s DESC", (user, start, end)).fetchall()

    def users(self):
        return [r[0] for r in self.conn.execute("SELECT DISTINCT user FROM usage ORDER BY user")]

    def events(self, user=None, limit=300):
        if user:
            cur = self.conn.execute(
                "SELECT ts, user, kind, detail FROM events WHERE user=? ORDER BY ts DESC LIMIT ?",
                (user, limit))
        else:
            cur = self.conn.execute(
                "SELECT ts, user, kind, detail FROM events ORDER BY ts DESC LIMIT ?", (limit,))
        return cur.fetchall()
