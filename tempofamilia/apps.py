"""Catálogo de aplicativos (.desktop) e identificação de processos/janelas -> app."""

import configparser
import glob
import os
import re
import shlex
import shutil

APP_DIRS = [
    "/usr/share/applications",
    "/usr/local/share/applications",
    "/var/lib/flatpak/exports/share/applications",
    "/var/lib/snapd/desktop/applications",
]

# Nomes genéricos que nunca devem identificar um app sozinhos.
GENERIC = {
    "sh", "bash", "dash", "zsh", "env", "python", "python3", "perl", "ruby", "java", "node",
    "sudo", "pkexec", "flatpak", "snap", "bwrap", "xdg-open", "gio", "exo-open", "mono",
    "wine", "wine64", "wineserver", "steam-runtime", "systemd", "dbus-daemon", "gjs", "cjs",
}

# Componentes do próprio desktop: contam como tempo de tela, não como app.
SHELL_COMPONENTS = {
    "cinnamon", "nemo-desktop", "cinnamon-screensaver", "xfdesktop", "xfce4-panel",
    "mate-panel", "caja", "desktop_window", "plank", "conky",
}



def is_generic(name):
    """'python3.12', 'java', 'bash' ... nunca identificam um app sozinhos."""
    n = name.lower()
    return n in GENERIC or n.rstrip("0123456789.-") in GENERIC


_FLATPAK_CG = re.compile(r"app-flatpak-([A-Za-z0-9_.\-]+?)-\d+\.scope")
_SNAP_CG = re.compile(r"snap\.([A-Za-z0-9_\-]+)\.")


def _locale_value(section, key, lang=("pt_BR", "pt")):
    for l in lang:
        v = section.get("%s[%s]" % (key, l))
        if v:
            return v
    return section.get(key)


def _exec_target(exec_line):
    """Retorna (binário, flatpak_id) da linha Exec."""
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        parts = exec_line.split()
    parts = [p for p in parts if not p.startswith("%")]
    while parts and (parts[0] == "env" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", parts[0])):
        parts.pop(0)
    if not parts:
        return None, None
    prog = parts[0]
    if os.path.basename(prog) == "flatpak" and "run" in parts:
        rest = [p for p in parts[parts.index("run") + 1:] if not p.startswith("-")]
        return None, rest[0] if rest else None
    return prog, None


class AppEntry:
    __slots__ = ("id", "name", "icon", "keys", "nodisplay")

    def __init__(self, id, name, icon, keys, nodisplay):
        self.id, self.name, self.icon, self.keys, self.nodisplay = id, name, icon, keys, nodisplay


class Catalog:
    """Mapeia nomes de processo, WM_CLASS e ids de flatpak para o id do .desktop."""

    def __init__(self, extra_dirs=()):
        self.entries = {}
        self.index = {}
        for d in list(APP_DIRS) + list(extra_dirs):
            for path in sorted(glob.glob(os.path.join(d, "*.desktop"))):
                self._load(path)

    def _load(self, path):
        cp = configparser.RawConfigParser(strict=False, interpolation=None)
        cp.optionxform = str
        try:
            cp.read(path, encoding="utf-8")
            sec = cp["Desktop Entry"]
        except Exception:
            return
        if sec.get("Type", "Application") != "Application" or sec.get("Hidden") == "true":
            return
        app_id = os.path.basename(path)[:-len(".desktop")]
        if app_id in self.entries:
            return
        name = _locale_value(sec, "Name") or app_id
        keys = set()
        prog, flatpak_id = _exec_target(sec.get("Exec", ""))
        if flatpak_id:
            keys.add("flatpak:" + flatpak_id.lower())
        if prog:
            keys.add(os.path.basename(prog).lower())
            resolved = shutil.which(prog) if not os.path.isabs(prog) else prog
            if resolved:
                keys.add(os.path.basename(os.path.realpath(resolved)).lower())
        wm = sec.get("StartupWMClass")
        if wm:
            keys.add("wm:" + wm.lower())
        keys.add("wm:" + app_id.lower())
        keys.add("id:" + app_id.lower())
        keys = {k for k in keys if not is_generic(k.split(":", 1)[-1])}
        entry = AppEntry(app_id, name, sec.get("Icon"), keys,
                         sec.get("NoDisplay") == "true" or sec.get("Terminal") == "true")
        self.entries[app_id] = entry
        for k in keys:
            # Entradas visíveis têm preferência sobre as ocultas
            if k not in self.index or (self.entries[self.index[k]].nodisplay and not entry.nodisplay):
                self.index[k] = app_id

    def visible(self):
        return sorted((e for e in self.entries.values() if not e.nodisplay),
                      key=lambda e: e.name.lower())

    def name_of(self, app_id):
        e = self.entries.get(app_id)
        if e:
            return e.name
        if ":" in app_id:
            return app_id.split(":", 1)[1]
        return app_id

    def icon_of(self, app_id):
        e = self.entries.get(app_id)
        return e.icon if e else None


# ---------------------------------------------------------------- processos

class Proc:
    __slots__ = ("pid", "uid", "exe", "comm", "argv", "cgroup")

    def __init__(self, pid, uid, exe, comm, argv, cgroup):
        self.pid, self.uid, self.exe, self.comm, self.argv, self.cgroup = pid, uid, exe, comm, argv, cgroup

    def names(self):
        out = []
        if self.exe:
            out.append(os.path.basename(self.exe).replace(" (deleted)", ""))
        if self.comm:
            out.append(self.comm)
        if self.argv:
            first = os.path.basename(self.argv[0])
            out.append(first)
            if is_generic(first) and len(self.argv) > 1:
                for a in self.argv[1:]:
                    if not a.startswith("-"):
                        out.append(os.path.basename(a))
                        break
        return [n.lower() for n in out if n]


def read_proc(pid):
    base = "/proc/%d" % pid
    try:
        uid = os.stat(base).st_uid
        with open(base + "/cmdline", "rb") as fh:
            argv = [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
        with open(base + "/comm", encoding="utf-8", errors="replace") as fh:
            comm = fh.read().strip()
        try:
            exe = os.readlink(base + "/exe")
        except OSError:
            exe = None
        try:
            with open(base + "/cgroup", encoding="utf-8", errors="replace") as fh:
                cgroup = fh.read()
        except OSError:
            cgroup = ""
    except (OSError, ValueError):
        return None
    if not argv:  # threads do kernel / zumbis
        return None
    return Proc(pid, uid, exe, comm, argv, cgroup)


def list_procs(uid):
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            if os.stat("/proc/" + name).st_uid != uid:
                continue
        except OSError:
            continue
        p = read_proc(int(name))
        if p:
            out.append(p)
    return out


class Identifier:
    """Resolve processos e janelas para ids de aplicativo."""

    def __init__(self, catalog, rules=None):
        self.catalog = catalog
        self.extra = {}
        self.set_rules(rules or {})

    def set_rules(self, rules):
        """rules: {app_id: {"match": [...]}} - nomes extras definidos pelo administrador."""
        self.extra = {}
        for app_id, r in rules.items():
            for m in r.get("match", []):
                m = m.strip().lower()
                self.extra[m] = app_id
                self.extra["wm:" + m] = app_id

    def _lookup(self, key):
        return self.extra.get(key) or self.catalog.index.get(key)

    def identify_proc(self, proc):
        m = _FLATPAK_CG.search(proc.cgroup)
        if m:
            hit = self._lookup("flatpak:" + m.group(1).lower())
            if hit:
                return hit
        m = _SNAP_CG.search(proc.cgroup)
        if m:
            hit = self._lookup(m.group(1).lower()) or self._lookup("id:%s_%s" % (m.group(1), m.group(1)))
            if hit:
                return hit
        for n in proc.names():
            if is_generic(n):
                continue
            hit = self._lookup(n)
            if hit:
                return hit
        return None

    def identify_window(self, wm_class, proc):
        """wm_class: (instância, classe). Retorna id do app ou None para o próprio desktop."""
        candidates = [c for c in (wm_class or ()) if c]
        for c in candidates:
            if c.lower() in SHELL_COMPONENTS:
                return None
        if proc is not None:
            for n in proc.names():
                if n in SHELL_COMPONENTS:
                    return None
        for c in candidates:
            hit = self._lookup("wm:" + c.lower()) or self._lookup("id:" + c.lower())
            if hit:
                return hit
        if proc is not None:
            hit = self.identify_proc(proc)
            if hit:
                return hit
        if candidates:
            return "wm:" + candidates[-1]
        if proc is not None and proc.names():
            return "proc:" + proc.names()[0]
        return None
