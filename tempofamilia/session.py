"""Integração com o systemd-logind e com a sessão gráfica (X11) do usuário."""

import ctypes
import ctypes.util
import logging
import os
import pwd
import re
import subprocess

log = logging.getLogger("tempo-em-familia")


def _run(args, env=None, timeout=5):
    try:
        r = subprocess.run(args, capture_output=True, text=True, env=env, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.debug("falha ao executar %s: %s", args, exc)
        return 1, ""


class Session:
    def __init__(self, sid, props):
        self.id = sid
        self.props = props
        self.user = props.get("Name", "")
        self.uid = int(props.get("User", "-1") or -1)
        self.type = props.get("Type", "")
        self.cls = props.get("Class", "")
        self.active = props.get("Active") == "yes"
        self.state = props.get("State", "")
        self.locked = props.get("LockedHint") == "yes"
        self.display = props.get("Display", "")
        self.leader = int(props.get("Leader", "0") or 0)
        self.remote = props.get("Remote") == "yes"

    @property
    def graphical(self):
        return self.type in ("x11", "wayland", "mir")

    def __repr__(self):
        return "<Session %s %s %s active=%s locked=%s>" % (self.id, self.user, self.type,
                                                         self.active, self.locked)


def list_sessions():
    code, out = _run(["loginctl", "list-sessions", "--no-legend", "--no-pager"])
    if code != 0:
        return []
    sessions = []
    for line in out.splitlines():
        parts = line.split()
        if not parts:
            continue
        sid = parts[0]
        code, props_txt = _run(["loginctl", "show-session", sid, "--no-pager",
                                "-p", "Name", "-p", "User", "-p", "Type", "-p", "Class",
                                "-p", "Active", "-p", "State", "-p", "LockedHint",
                                "-p", "Display", "-p", "Leader", "-p", "Remote"])
        if code != 0:
            continue
        props = dict(l.split("=", 1) for l in props_txt.splitlines() if "=" in l)
        s = Session(sid, props)
        if s.cls == "user":
            sessions.append(s)
    return sessions


def terminate_user(user):
    log.warning("encerrando todas as sessões de %s", user)
    _run(["loginctl", "terminate-user", user])


def lock_session(sid):
    _run(["loginctl", "lock-session", sid])


# ---------------------------------------------------------------- ambiente X

def session_environ(session):
    """Lê DISPLAY/XAUTHORITY/DBUS de um processo da sessão (o líder ou seus filhos)."""
    env = {}
    uid = session.uid
    pids = [session.leader] if session.leader else []
    try:
        for name in os.listdir("/proc"):
            if name.isdigit():
                pids.append(int(name))
    except OSError:
        pass
    wanted = ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS")
    for pid in pids:
        try:
            if os.stat("/proc/%d" % pid).st_uid != uid:
                continue
            with open("/proc/%d/environ" % pid, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        found = {}
        for item in data.split(b"\0"):
            k, _, v = item.partition(b"=")
            k = k.decode(errors="replace")
            if k in wanted:
                found[k] = v.decode(errors="replace")
        if "DISPLAY" in found and (not session.display or found["DISPLAY"] == session.display):
            env.update(found)
            if len(env) == len(wanted):
                break
    if session.display:
        env["DISPLAY"] = session.display
    if "XAUTHORITY" not in env:
        try:
            home = pwd.getpwuid(uid).pw_dir
            if os.path.exists(os.path.join(home, ".Xauthority")):
                env["XAUTHORITY"] = os.path.join(home, ".Xauthority")
        except KeyError:
            pass
    if "DBUS_SESSION_BUS_ADDRESS" not in env and os.path.exists("/run/user/%d/bus" % uid):
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/run/user/%d/bus" % uid
    return env


_WIN_RE = re.compile(r"window id # (0x[0-9a-fA-F]+)")


def active_window(xenv):
    """Retorna (pid, (instância, classe)) da janela em foco, ou None."""
    if not xenv.get("DISPLAY"):
        return None
    env = dict(os.environ, **xenv)
    code, out = _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], env=env, timeout=3)
    m = _WIN_RE.search(out) if code == 0 else None
    if not m or int(m.group(1), 16) == 0:
        return None
    wid = m.group(1)
    code, out = _run(["xprop", "-id", wid, "_NET_WM_PID", "WM_CLASS"], env=env, timeout=3)
    if code != 0:
        return None
    pid = None
    wm_class = ()
    for line in out.splitlines():
        if line.startswith("_NET_WM_PID") and "=" in line:
            try:
                pid = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("WM_CLASS") and "=" in line:
            wm_class = tuple(re.findall(r'"([^"]*)"', line))
    return pid, wm_class


class _XScreenSaverInfo(ctypes.Structure):
    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong),
                ("eventMask", ctypes.c_ulong)]


class IdleProbe:
    """Mede o tempo ocioso (teclado/mouse) via extensão XScreenSaver, se disponível."""

    def __init__(self):
        self.ok = False
        try:
            self.x11 = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11") or "libX11.so.6")
            self.xss = ctypes.cdll.LoadLibrary(ctypes.util.find_library("Xss") or "libXss.so.1")
            self.x11.XOpenDisplay.restype = ctypes.c_void_p
            self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
            self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            self.x11.XFree.argtypes = [ctypes.c_void_p]
            self.xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XScreenSaverInfo)
            self.xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                                       ctypes.POINTER(_XScreenSaverInfo)]
            self.ok = True
        except (OSError, AttributeError):
            pass

    def idle_seconds(self, xenv):
        if not self.ok or not xenv.get("DISPLAY"):
            return None
        old = os.environ.get("XAUTHORITY")
        if xenv.get("XAUTHORITY"):
            os.environ["XAUTHORITY"] = xenv["XAUTHORITY"]
        try:
            dpy = self.x11.XOpenDisplay(xenv["DISPLAY"].encode())
        finally:
            if old is None:
                os.environ.pop("XAUTHORITY", None)
            else:
                os.environ["XAUTHORITY"] = old
        if not dpy:
            return None
        try:
            info = self.xss.XScreenSaverAllocInfo()
            root = self.x11.XDefaultRootWindow(dpy)
            if not self.xss.XScreenSaverQueryInfo(dpy, root, info):
                return None
            idle = info.contents.idle / 1000.0
            self.x11.XFree(info)
            return idle
        finally:
            self.x11.XCloseDisplay(dpy)


def notify(user, xenv, title, body, urgency="normal"):
    """Mostra uma notificação na área de trabalho do usuário."""
    env = {"PATH": "/usr/bin:/bin", "HOME": pwd.getpwnam(user).pw_dir}
    env.update({k: v for k, v in xenv.items() if v})
    if "DBUS_SESSION_BUS_ADDRESS" not in env:
        return
    _run(["runuser", "-u", user, "--", "notify-send", "-u", urgency, "-a", "Tempo em Família",
          "-i", "tempo-em-familia", title, body], env=env)
