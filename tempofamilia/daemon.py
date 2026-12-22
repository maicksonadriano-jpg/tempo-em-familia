"""Serviço (root) que mede o uso e aplica as regras para os usuários supervisionados."""

import datetime as _dt
import grp
import json
import logging
import os
import pwd
import signal
import subprocess
import sys
import time

from . import CONFIG_PATH, DB_PATH, RUN_DIR
from . import config as cfgmod
from .apps import Catalog, Identifier, list_procs, read_proc
from .db import UsageDB
from .policy import evaluate, evaluate_app, fmt_duration, REASON_BLOCKED
from . import session as sess

log = logging.getLogger("tempo-em-familia")

GRACE_SECONDS = 60          # aviso antes de encerrar a sessão
KILL_AFTER = 4              # segundos entre SIGTERM e SIGKILL
CATALOG_REFRESH = 600       # recarrega os .desktop a cada 10 min


class UserState:
    def __init__(self):
        self.warned = set()          # avisos já mostrados (motivo, minutos)
        self.grace_deadline = None   # instante em que a sessão será encerrada
        self.terminating = {}        # pid -> instante do SIGTERM
        self.app_notified = {}       # app_id -> último aviso (throttle)
        self.app_warned = set()      # (app_id, minutos)
        self.last_lock = 0.0
        self.xenv = {}
        self.xenv_session = None


class Daemon:
    def __init__(self, config_path=CONFIG_PATH, db_path=DB_PATH):
        self.config_path = config_path
        self.db = UsageDB(db_path)
        self._fix_db_perms(db_path)
        self.cfg = cfgmod.default_config()
        self.cfg_mtime = None
        self.state = {}
        self.catalog = None
        self.catalog_time = 0
        self.identifier = None
        self.idle = sess.IdleProbe()
        self.known_names = set()
        self.running = True
        self.last_prune = 0
        self.accounts_stamp = None

    # ------------------------------------------------------------ infraestrutura
    def _fix_db_perms(self, path):
        """O banco fica legível para o grupo de administradores (painel)."""
        try:
            gid = grp.getgrnam("tempofamilia-admin").gr_gid
            for p in (path, os.path.dirname(path)):
                os.chown(p, 0, gid)
            os.chmod(path, 0o640)
            os.chmod(os.path.dirname(path), 0o750)
        except (KeyError, OSError) as exc:
            log.debug("permissões do banco não ajustadas: %s", exc)

    def reload_config(self):
        try:
            mtime = os.stat(self.config_path).st_mtime
        except OSError:
            return
        if mtime == self.cfg_mtime:
            return
        try:
            self.cfg = cfgmod.load(self.config_path)
            self.cfg_mtime = mtime
            log.info("configuração carregada: usuários supervisionados = %s",
                     ", ".join(self.cfg["users"]) or "(nenhum)")
        except Exception as exc:  # mantém a última configuração válida
            log.error("configuração inválida, mantendo a anterior: %s", exc)
            self.cfg_mtime = mtime
        self._rebuild_identifier(force=False)

    def _rebuild_identifier(self, force=True):
        now = time.monotonic()
        if force or self.catalog is None or now - self.catalog_time > CATALOG_REFRESH:
            extra = []
            for user in self.cfg["users"]:
                try:
                    home = pwd.getpwnam(user).pw_dir
                except KeyError:
                    continue
                extra += [os.path.join(home, ".local/share/applications"),
                          os.path.join(home, ".local/share/flatpak/exports/share/applications")]
            self.catalog = Catalog(extra)
            self.catalog_time = now
        rules = {}
        for u in self.cfg["users"].values():
            rules.update(u["apps"])
        self.identifier = Identifier(self.catalog, rules)

    def auto_enroll(self, accounts=None, stamp_files=("/etc/passwd", "/etc/group")):
        """Supervisiona automaticamente contas comuns criadas depois da instalação."""
        if not self.cfg["auto_enroll"]["enabled"]:
            return []
        if accounts is None:
            stamp = []
            for f in stamp_files:
                try:
                    stamp.append(os.stat(f).st_mtime)
                except OSError:
                    stamp.append(None)
            if stamp == self.accounts_stamp:
                return []
            self.accounts_stamp = stamp
            accounts = cfgmod.regular_accounts()
        new = cfgmod.new_accounts_to_enroll(self.cfg, accounts)
        if not new:
            return []
        cfg = cfgmod.load_or_default(self.config_path)  # parte do que está em disco
        for name in new:
            cfg["users"].setdefault(name, cfgmod.default_user())
            log.info("nova conta supervisionada automaticamente: %s", name)
            self._add_to_kids_group(name)
        cfg["auto_enroll"]["known"] = sorted(set(cfg["auto_enroll"]["known"]) | set(new))
        self.cfg = cfgmod.save(cfg, self.config_path)
        self.cfg_mtime = os.stat(self.config_path).st_mtime
        for name in new:
            self.db.add_event(name, "auto_enrolled", "Regras padrão aplicadas")
        self._rebuild_identifier(force=True)
        return new

    @staticmethod
    def _add_to_kids_group(name):
        if os.geteuid() != 0:
            return
        r = subprocess.run(["gpasswd", "-a", name, "tempofamilia-criancas"], capture_output=True, text=True)
        if r.returncode != 0:
            log.error("não foi possível incluir %s em tempofamilia-criancas: %s", name, r.stderr.strip())

    def _remember_name(self, app_id, rules):
        if app_id in self.known_names:
            return
        name = rules.get(app_id, {}).get("name") or self.catalog.name_of(app_id)
        self.db.set_app_names({app_id: (name, self.catalog.icon_of(app_id))})
        self.known_names.add(app_id)

    # ------------------------------------------------------------ laço principal
    def run(self):
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        signal.signal(signal.SIGHUP, lambda *_: setattr(self, "cfg_mtime", None))
        os.makedirs(RUN_DIR, exist_ok=True)
        last = time.monotonic()
        log.info("tempo-em-familia-daemon iniciado")
        while self.running:
            self.reload_config()
            try:
                self.auto_enroll()
            except Exception:
                log.exception("erro ao inscrever novas contas")
            self._rebuild_identifier(force=False)
            now_m = time.monotonic()
            dt = min(now_m - last, self.cfg["tick_seconds"] * 3)
            last = now_m
            try:
                self.tick(dt)
            except Exception:
                log.exception("erro no ciclo de monitoramento")
            if time.time() - self.last_prune > 86400:
                self.db.prune()
                self.last_prune = time.time()
            time.sleep(self.cfg["tick_seconds"])
        log.info("tempo-em-familia-daemon finalizado")

    def _stop(self, *_):
        self.running = False

    def tick(self, dt):
        sessions = sess.list_sessions()
        for username, ucfg in self.cfg["users"].items():
            try:
                pw = pwd.getpwnam(username)
            except KeyError:
                continue
            st = self.state.setdefault(username, UserState())
            mine = [s for s in sessions if s.user == username]
            self.check_user(username, pw.pw_uid, ucfg, st, mine, dt)

    # ------------------------------------------------------------ por usuário
    def check_user(self, user, uid, ucfg, st, sessions, dt):
        now = time.time()
        today = _dt.date.today()
        if not sessions:
            st.grace_deadline = None
            st.terminating.clear()
            self.write_status(user, uid, None, {})
            return

        active = [s for s in sessions if s.active and s.state == "active" and not s.locked]
        graphical = next((s for s in active if s.graphical), None)
        # ambiente X/DBus de qualquer sessão gráfica (também serve com a tela bloqueada)
        any_gui = graphical or next((s for s in sessions if s.graphical), None)
        if any_gui is not None and (st.xenv_session != any_gui.id
                                    or "DBUS_SESSION_BUS_ADDRESS" not in st.xenv
                                    or "XAUTHORITY" not in st.xenv):
            st.xenv = sess.session_environ(any_gui)
            st.xenv_session = any_gui.id

        procs = None
        apps_now = set()
        if active:
            idle = None
            if graphical is not None and graphical.type == "x11":
                idle = self.idle.idle_seconds(st.xenv)
            idle_limit = self.cfg["idle_minutes"] * 60
            if idle is None or idle_limit == 0 or idle < idle_limit:
                if graphical is not None and graphical.type == "x11":
                    aw = sess.active_window(st.xenv)
                    if aw:
                        pid, wm_class = aw
                        proc = read_proc(pid) if pid else None
                        app = self.identifier.identify_window(wm_class, proc)
                        if app:
                            apps_now.add(app)
                elif graphical is not None:
                    # Wayland: sem janela em foco disponível; conta apps em execução
                    procs = list_procs(uid)
                    for p in procs:
                        app = self.identifier.identify_proc(p)
                        entry = self.catalog.entries.get(app) if app else None
                        if entry is not None and not entry.nodisplay:
                            apps_now.add(app)
                self.db.add_usage(user, now, dt, apps_now)
                for a in apps_now:
                    self._remember_name(a, ucfg["apps"])

        if not ucfg["enabled"]:
            self.write_status(user, uid, None, {})
            return

        used = self.db.used_seconds(user, today.isoformat())
        status = evaluate(ucfg, _dt.datetime.now(), used)
        self.enforce_session(user, ucfg, st, sessions, status, now)
        app_status = self.enforce_apps(user, uid, ucfg, st, procs, apps_now, today, now)
        self.write_status(user, uid, status, app_status)

    def enforce_session(self, user, ucfg, st, sessions, status, now):
        if status.allowed:
            st.grace_deadline = None
            # avisos de tempo restante (15, 5, 1 min ...)
            if status.remaining is not None:
                for w in ucfg["warn_minutes"]:
                    key = (status.reason, w)
                    if status.remaining > w * 60 + 30:
                        st.warned.discard(key)
                    elif key not in st.warned and status.remaining <= w * 60:
                        st.warned.update((status.reason, x) for x in ucfg["warn_minutes"] if x >= w)
                        what = "O tempo de uso de hoje" if status.reason == "limit" else "O horário permitido"
                        sess.notify(user, st.xenv, "Faltam %s" % fmt_duration(status.remaining),
                                    "%s termina em %s. Salve seu trabalho." %
                                    (what, fmt_duration(status.remaining)),
                                    "critical" if w <= 5 else "normal")
                        self.db.add_event(user, "warning", "Restam %s" % fmt_duration(status.remaining))
            return

        if ucfg["action"] == "lock":
            for s in sessions:
                if s.active and not s.locked and now - st.last_lock > 10:
                    sess.notify(user, st.xenv, "Tempo esgotado", status.message, "critical")
                    sess.lock_session(s.id)
                    st.last_lock = now
                    self.db.add_event(user, "session_locked", status.message)
            return

        if st.grace_deadline is None:
            st.grace_deadline = now + GRACE_SECONDS
            sess.notify(user, st.xenv, "Tempo esgotado",
                        "%s A sessão será encerrada em %d segundos. Salve seu trabalho agora." %
                        (status.message, GRACE_SECONDS), "critical")
        elif now >= st.grace_deadline:
            self.db.add_event(user, "session_ended", status.message)
            sess.terminate_user(user)
            st.grace_deadline = None
            st.xenv_session = None

    def enforce_apps(self, user, uid, ucfg, st, procs, apps_now, today, now):
        rules = ucfg["apps"]
        if not rules:
            return {}
        used_by_app = self.db.used_by_app(user, today.isoformat())
        app_status = {a: evaluate_app(r, today, used_by_app.get(a, 0)) for a, r in rules.items()}
        denied = {a for a, s in app_status.items() if not s.allowed}

        # avisos para apps com limite que estão em uso
        for a in apps_now:
            s = app_status.get(a)
            if s and s.allowed and s.remaining is not None:
                for w in (5, 1):
                    key = (a, w)
                    if s.remaining > w * 60 + 30:
                        st.app_warned.discard(key)
                    elif key not in st.app_warned and s.remaining <= w * 60:
                        st.app_warned.update({(a, 5), (a, 1)} if w == 1 else {key})
                        sess.notify(user, st.xenv, "%s: faltam %s" % (rules[a]["name"],
                                                                      fmt_duration(s.remaining)),
                                    "O tempo de %s de hoje está acabando." % rules[a]["name"])

        if not denied and not st.terminating:
            return app_status
        if procs is None:
            procs = list_procs(uid)
        alive = {p.pid for p in procs}
        for pid in list(st.terminating):
            if pid not in alive:
                del st.terminating[pid]
        for p in procs:
            app = self.identifier.identify_proc(p)
            if app not in denied:
                continue
            if p.pid in st.terminating:
                if now - st.terminating[p.pid] >= KILL_AFTER:
                    self._kill(p.pid, signal.SIGKILL)
                continue
            self._kill(p.pid, signal.SIGTERM)
            st.terminating[p.pid] = now
            if now - st.app_notified.get(app, 0) > 30:
                st.app_notified[app] = now
                s = app_status[app]
                sess.notify(user, st.xenv, "Aplicativo bloqueado", s.message, "critical")
                kind = "app_blocked" if s.reason == REASON_BLOCKED else "app_limit"
                self.db.add_event(user, kind, rules[app]["name"])
        return app_status

    @staticmethod
    def _kill(pid, sig):
        try:
            os.kill(pid, sig)
        except OSError:
            pass

    def write_status(self, user, uid, status, app_status):
        """Arquivo /run/tempo-em-familia/<usuário>.json, legível pelo próprio usuário."""
        data = {"updated": time.time()}
        if status is not None:
            data.update(allowed=status.allowed, reason=status.reason,
                        remaining=status.remaining, message=status.message)
        data["apps"] = {
            ("%s" % (self.cfg["users"][user]["apps"][a]["name"])): {
                "allowed": s.allowed, "remaining": s.remaining}
            for a, s in app_status.items()}
        path = os.path.join(RUN_DIR, "%s.json" % user)
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
            os.chmod(tmp, 0o640)
            try:
                os.chown(tmp, 0, pwd.getpwnam(user).pw_gid)
            except (OSError, KeyError):
                pass
            os.replace(tmp, path)
        except OSError as exc:
            log.debug("status não gravado: %s", exc)


def setup(argv):
    """Comandos de configuração usados pelo pacote (postinst) e pelo administrador.

    --init-config [--auto-new-users|--no-auto-new-users]
        cria a configuração se não existir e marca as contas atuais como "já vistas"
    --supervise USUÁRIO
        passa a supervisionar a conta com as regras padrão
    """
    path = CONFIG_PATH
    cfg = cfgmod.load_or_default(path)
    created = not os.path.exists(path)
    if "--init-config" in argv:
        if created:
            cfg["auto_enroll"]["enabled"] = True
        if "--auto-new-users" in argv:
            cfg["auto_enroll"]["enabled"] = True
        if "--no-auto-new-users" in argv:
            cfg["auto_enroll"]["enabled"] = False
        existing = set(cfgmod.regular_accounts())
        cfg["auto_enroll"]["known"] = sorted(set(cfg["auto_enroll"]["known"]) | existing)
    if "--supervise" in argv:
        user = argv[argv.index("--supervise") + 1]
        accounts = cfgmod.regular_accounts()
        if user not in accounts:
            print("Conta inexistente ou não é de uma pessoa: %s" % user, file=sys.stderr)
            return 1
        if accounts[user]:
            print("%s é administrador e não pode ser supervisionado." % user, file=sys.stderr)
            return 1
        cfg["users"].setdefault(user, cfgmod.default_user())
        Daemon._add_to_kids_group(user)
        print("%s agora é supervisionado." % user)
    cfgmod.save(cfg, path)
    try:
        gid = grp.getgrnam("tempofamilia-admin").gr_gid
        os.chown(path, 0, gid)
    except (KeyError, OSError):
        pass
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1].startswith("--") and sys.argv[1] != "--debug":
        if os.geteuid() != 0:
            print("Execute como root.", file=sys.stderr)
            return 1
        return setup(sys.argv[1:])
    logging.basicConfig(level=logging.DEBUG if os.environ.get("TEMPOFAMILIA_DEBUG") else logging.INFO,
                        format="%(levelname)s %(message)s", stream=sys.stderr)
    if os.geteuid() != 0:
        print("tempo-em-familia-daemon precisa ser executado como root.", file=sys.stderr)
        sys.exit(1)
    Daemon().run()
