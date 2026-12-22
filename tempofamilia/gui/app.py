"""Painel do administrador: horários, aplicativos, relatórios e atividade."""

import calendar
import copy
import datetime as _dt
import grp
import os
import pwd
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from .. import ADMIN_GROUP, CONFIG_PATH, DB_PATH, KIDS_GROUP, WEEKDAYS, WEEKDAYS_SHORT  # noqa: E402
from .. import config as cfgmod  # noqa: E402
from ..apps import Catalog  # noqa: E402
from ..db import EVENT_LABELS, UsageDB  # noqa: E402
from ..policy import daily_limit_seconds, evaluate, fmt_duration  # noqa: E402
from .charts import BarChart, ScheduleGrid, ShareBar  # noqa: E402

MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
          "setembro", "outubro", "novembro", "dezembro"]

CSS = b"""
.kpi { padding: 12px 16px; border-radius: 8px; }
.kpi-value { font-size: 20pt; font-weight: bold; }
.kpi-label { opacity: 0.7; }
.section-title { font-weight: bold; font-size: 11pt; }
.dim { opacity: 0.7; }
"""


def _label(text, css=None, xalign=0.0, wrap=False):
    lbl = Gtk.Label(label=text, xalign=xalign)
    if css:
        lbl.get_style_context().add_class(css)
    if wrap:
        lbl.set_line_wrap(True)
    return lbl


def _icon_pixbuf(icon_name, px=24):
    from gi.repository import GdkPixbuf
    if icon_name and os.path.isabs(icon_name) and os.path.exists(icon_name):
        try:
            return GdkPixbuf.Pixbuf.new_from_file_at_size(icon_name, px, px)
        except GLib.Error:
            pass
    theme = Gtk.IconTheme.get_default()
    for name in (icon_name, "application-x-executable", "applications-other", "image-missing"):
        if name and theme.has_icon(name):
            try:
                return theme.load_icon(name, px, Gtk.IconLookupFlags.FORCE_SIZE)
            except GLib.Error:
                continue
    return None


def _app_icon(icon_name, size=Gtk.IconSize.LARGE_TOOLBAR):
    if icon_name and os.path.isabs(icon_name) and os.path.exists(icon_name):
        try:
            from gi.repository import GdkPixbuf
            pb = GdkPixbuf.Pixbuf.new_from_file_at_size(icon_name, 24, 24)
            return Gtk.Image.new_from_pixbuf(pb)
        except GLib.Error:
            pass
    theme = Gtk.IconTheme.get_default()
    if icon_name and theme.has_icon(icon_name):
        return Gtk.Image.new_from_icon_name(icon_name, size)
    return Gtk.Image.new_from_icon_name("application-x-executable", size)


# ====================================================================== diálogos

class LimitEditor(Gtk.Grid):
    """7 linhas: dia | [x] limitar | minutos."""

    def __init__(self, limits, allow_label="Sem limite"):
        super().__init__(column_spacing=12, row_spacing=6)
        self.rows = []
        for i, name in enumerate(WEEKDAYS):
            value = limits.get(str(i))
            chk = Gtk.CheckButton(label="Limitar")
            spin = Gtk.SpinButton.new_with_range(0, 24 * 60, 15)
            spin.set_value(value if value is not None else 120)
            human = _label("", "dim")

            def upd(*_a, c=chk, s=spin, h=human):
                s.set_sensitive(c.get_active())
                v = int(s.get_value())
                h.set_text(("= %s" % fmt_duration(v * 60) if v else "= nenhum uso")
                           if c.get_active() else allow_label)
            chk.connect("toggled", upd)
            spin.connect("value-changed", upd)
            chk.set_active(value is not None)
            upd()
            self.attach(_label(name), 0, i, 1, 1)
            self.attach(chk, 1, i, 1, 1)
            self.attach(spin, 2, i, 1, 1)
            self.attach(_label("min"), 3, i, 1, 1)
            self.attach(human, 4, i, 1, 1)
            self.rows.append((chk, spin))

    def get_limits(self):
        return {str(i): (int(s.get_value()) if c.get_active() else None)
                for i, (c, s) in enumerate(self.rows)}

    def set_all(self, minutes):
        for c, s in self.rows:
            c.set_active(minutes is not None)
            if minutes is not None:
                s.set_value(minutes)


class AppRuleDialog(Gtk.Dialog):
    def __init__(self, parent, rule):
        super().__init__(title="Regras para %s" % rule["name"], transient_for=parent, modal=True)
        self.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Aplicar", Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        box = self.get_content_area()
        box.set_spacing(10)
        box.set_border_width(14)

        row = Gtk.Box(spacing=10)
        row.pack_start(_label("Bloquear completamente"), True, True, 0)
        self.blocked = Gtk.Switch(active=rule["blocked"])
        row.pack_start(self.blocked, False, False, 0)
        box.pack_start(row, False, False, 0)

        self.limits_frame = Gtk.Frame(label=" Limite diário de uso ")
        self.limits = LimitEditor(rule["daily_limit"])
        self.limits.set_border_width(10)
        self.limits_frame.add(self.limits)
        box.pack_start(self.limits_frame, False, False, 0)

        quick = Gtk.Box(spacing=6)
        quick.pack_start(_label("Aplicar a todos os dias:", "dim"), False, False, 0)
        for m in (30, 60, 120):
            b = Gtk.Button(label=fmt_duration(m * 60))
            b.connect("clicked", lambda _b, v=m: self.limits.set_all(v))
            quick.pack_start(b, False, False, 0)
        b = Gtk.Button(label="Sem limite")
        b.connect("clicked", lambda _b: self.limits.set_all(None))
        quick.pack_start(b, False, False, 0)
        box.pack_start(quick, False, False, 0)

        box.pack_start(_label("Nomes adicionais de processo ou janela (separados por vírgula). "
                              "Use se o app não for reconhecido automaticamente:", "dim", wrap=True),
                       False, False, 0)
        self.match = Gtk.Entry(text=", ".join(rule.get("match", [])))
        box.pack_start(self.match, False, False, 0)

        self.blocked.connect("notify::active", lambda *_: self.limits_frame.set_sensitive(
            not self.blocked.get_active()))
        self.limits_frame.set_sensitive(not rule["blocked"])
        self.show_all()

    def apply_to(self, rule):
        rule["blocked"] = self.blocked.get_active()
        rule["daily_limit"] = self.limits.get_limits()
        rule["match"] = [m.strip() for m in self.match.get_text().split(",") if m.strip()]


class AppChooser(Gtk.Dialog):
    """Escolhe um aplicativo instalado (ou visto recentemente no uso)."""

    def __init__(self, parent, catalog, recent):
        super().__init__(title="Adicionar aplicativo", transient_for=parent, modal=True)
        self.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Adicionar", Gtk.ResponseType.OK)
        self.set_default_size(460, 520)
        box = self.get_content_area()
        box.set_spacing(8)
        box.set_border_width(10)
        self.search = Gtk.SearchEntry(placeholder_text="Buscar aplicativo…")
        box.pack_start(self.search, False, False, 0)

        self.store = Gtk.ListStore(str, str, str, str)  # id, ícone, nome, origem
        for app_id, name in recent:
            self.store.append([app_id, catalog.icon_of(app_id) or "", name, "usado recentemente"])
        seen = {r[0] for r in recent}
        for e in catalog.visible():
            if e.id not in seen:
                self.store.append([e.id, e.icon or "", e.name, ""])
        self.filter = self.store.filter_new()
        self.filter.set_visible_func(self._visible)
        self.view = Gtk.TreeView(model=self.filter, headers_visible=False)
        r_icon = Gtk.CellRendererPixbuf()
        col = Gtk.TreeViewColumn("", r_icon, icon_name=1)
        self.view.append_column(col)
        r_text = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        col = Gtk.TreeViewColumn("Aplicativo", r_text, text=2)
        col.set_expand(True)
        self.view.append_column(col)
        self.view.append_column(Gtk.TreeViewColumn("", Gtk.CellRendererText(foreground="gray"), text=3))
        self.view.connect("row-activated", lambda *_: self.response(Gtk.ResponseType.OK))
        sw = Gtk.ScrolledWindow()
        sw.add(self.view)
        box.pack_start(sw, True, True, 0)
        self.search.connect("search-changed", lambda *_: self.filter.refilter())
        self.show_all()

    def _visible(self, model, it, _data):
        q = self.search.get_text().strip().lower()
        return not q or q in model[it][2].lower() or q in model[it][0].lower()

    def selected(self):
        model, it = self.view.get_selection().get_selected()
        if it is None:
            return None
        return model[it][0], model[it][2]


# ====================================================================== janela

class AdminWindow(Gtk.ApplicationWindow):
    def __init__(self, app, config_path, db_path):
        super().__init__(application=app, title="Tempo em Família")
        self.set_default_size(1040, 760)
        self.set_icon_name("tempo-em-familia")
        self.config_path = config_path
        self.db_path = db_path
        self.can_admin = True
        try:
            self.cfg = cfgmod.load_or_default(config_path)
        except PermissionError:
            self.can_admin = False
            self.cfg = cfgmod.default_config()
        self.saved_cfg = copy.deepcopy(self.cfg)
        self.catalog = Catalog()
        self.user = None
        self.period = "week"
        self.anchor = _dt.date.today()
        self._loading = False

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # ---- barra de título
        hb = Gtk.HeaderBar(show_close_button=True, title="Tempo em Família")
        self.set_titlebar(hb)
        self.user_combo = Gtk.ComboBoxText()
        self.user_combo.connect("changed", self._on_user_changed)
        hb.pack_start(_label("Criança:"))
        hb.pack_start(self.user_combo)
        add_user = Gtk.Button.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON)
        add_user.set_tooltip_text("Supervisionar outra conta")
        add_user.connect("clicked", self._on_add_user)
        hb.pack_start(add_user)
        # opções gerais
        menu_btn = Gtk.MenuButton()
        menu_btn.add(Gtk.Image.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON))
        menu_btn.set_tooltip_text("Opções gerais")
        pop = Gtk.Popover()
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=12)
        row = Gtk.Box(spacing=12)
        row.pack_start(_label("Supervisionar novas contas automaticamente"), True, True, 0)
        self.auto_sw = Gtk.Switch(active=self.cfg["auto_enroll"]["enabled"])
        self.auto_sw.connect("notify::active", self._on_auto_enroll)
        row.pack_start(self.auto_sw, False, False, 0)
        pbox.pack_start(row, False, False, 0)
        pbox.pack_start(_label("Toda conta comum (não administradora) criada neste computador\n"
                               "recebe as regras padrão: 07h–21h, 2 h/dia (3 h no fim de semana).",
                               "dim"), False, False, 0)
        pbox.show_all()
        pop.add(pbox)
        menu_btn.set_popover(pop)
        hb.pack_end(menu_btn)
        self.save_btn = Gtk.Button(label="Salvar alterações")
        self.save_btn.get_style_context().add_class("suggested-action")
        self.save_btn.connect("clicked", self._on_save)
        hb.pack_end(self.save_btn)

        # ---- corpo
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.info = Gtk.InfoBar(show_close_button=True)
        self.info.connect("response", lambda b, _r: b.hide())
        self.info_label = _label("", wrap=True)
        self.info.get_content_area().add(self.info_label)
        outer.pack_start(self.info, False, False, 0)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        switcher = Gtk.StackSwitcher(stack=self.stack, halign=Gtk.Align.CENTER, margin=8)
        outer.pack_start(switcher, False, False, 0)
        outer.pack_start(self.stack, True, True, 0)
        self.add(outer)

        self.stack.add_titled(self._build_dashboard(), "dash", "Painel de uso")
        self.stack.add_titled(self._build_schedule(), "schedule", "Horários e limites")
        self.stack.add_titled(self._build_apps(), "apps", "Aplicativos")
        self.stack.add_titled(self._build_activity(), "activity", "Atividade")

        self.show_all()
        self.info.hide()
        self._reload_users()
        if not self.can_admin:
            self._offer_admin()
        elif not self.cfg["users"]:
            self._msg("Nenhuma conta supervisionada ainda. Use o botão + para escolher a conta da criança.",
                      Gtk.MessageType.INFO)
        GLib.timeout_add_seconds(30, self._auto_refresh)
        self.connect("delete-event", self._on_close)

    # ------------------------------------------------------------------ permissão
    def _offer_admin(self):
        """Conta sem acesso: oferece tornar-se administrador (exige senha de administrador)."""
        self.save_btn.set_sensitive(False)
        self.stack.set_sensitive(False)
        self._msg("Sua conta ainda não administra o Tempo em Família. Para configurar as regras, "
                  "torne-se administrador (será pedida a senha de administrador do computador).",
                  Gtk.MessageType.WARNING)
        if not getattr(self, "_admin_btn", None):
            self._admin_btn = self.info.add_button("Tornar-me administrador", 1)
            self.info.connect("response", self._on_info_response)

    def _on_info_response(self, _bar, response):
        if response != 1:
            return
        user = pwd.getpwuid(os.getuid()).pw_name
        rc = subprocess.call(["pkexec", "/usr/sbin/usermod", "-aG", ADMIN_GROUP, user])
        if rc != 0:
            self._msg("Não foi possível conceder o acesso (senha incorreta ou cancelado).",
                      Gtk.MessageType.ERROR)
            return
        relaunch_with_admin_group(force=True)

    # ------------------------------------------------------------------ utilidades
    def _msg(self, text, kind=Gtk.MessageType.INFO):
        self.info.set_message_type(kind)
        self.info_label.set_text(text)
        self.info.show_all()

    def _ucfg(self):
        return self.cfg["users"].get(self.user)

    def _open_db(self):
        if not os.path.exists(self.db_path):
            return None
        try:
            return UsageDB(self.db_path, readonly=True)
        except Exception as exc:
            self._msg("Não foi possível ler o banco de uso: %s" % exc, Gtk.MessageType.WARNING)
            return None

    def _mark_dirty(self, *_):
        if not self._loading:
            dirty = self.cfg != self.saved_cfg
            self.save_btn.set_sensitive(dirty)

    def _reload_users(self):
        self.user_combo.remove_all()
        for name in sorted(self.cfg["users"]):
            self.user_combo.append(name, name)
        if self.cfg["users"]:
            self.user_combo.set_active_id(self.user if self.user in self.cfg["users"]
                                          else sorted(self.cfg["users"])[0])
        self._mark_dirty()

    def _on_user_changed(self, combo):
        self.user = combo.get_active_id()
        self._load_user_into_widgets()
        self.refresh_dashboard()
        self.refresh_activity()

    def _auto_refresh(self):
        if self.stack.get_visible_child_name() == "dash":
            self.refresh_dashboard()
        return True

    def _on_close(self, *_):
        if self.cfg == self.saved_cfg:
            return False
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              text="Salvar as alterações antes de sair?")
        d.add_buttons("Descartar", Gtk.ResponseType.NO, "Cancelar", Gtk.ResponseType.CANCEL,
                      "Salvar", Gtk.ResponseType.YES)
        r = d.run()
        d.destroy()
        if r == Gtk.ResponseType.YES:
            return not self._on_save()
        return r != Gtk.ResponseType.NO

    def _on_auto_enroll(self, sw, _pspec):
        self.cfg["auto_enroll"]["enabled"] = sw.get_active()
        self._mark_dirty()

    def _merge_disk_changes(self):
        """Mantém contas inscritas pelo serviço enquanto o painel estava aberto."""
        try:
            disk = cfgmod.load(self.config_path)
        except Exception:
            return
        for name, ucfg in disk["users"].items():
            if name not in self.cfg["users"] and name not in self.saved_cfg["users"]:
                self.cfg["users"][name] = ucfg
        known = set(self.cfg["auto_enroll"]["known"]) | set(disk["auto_enroll"]["known"])
        self.cfg["auto_enroll"]["known"] = sorted(known)

    def _on_save(self, *_):
        try:
            self._merge_disk_changes()
            self.cfg = cfgmod.save(self.cfg, self.config_path)
            self.saved_cfg = copy.deepcopy(self.cfg)
            self._msg("Configuração salva. As regras já estão valendo.", Gtk.MessageType.INFO)
            listed = {row[1] for row in self.user_combo.get_model()}
            if listed != set(self.cfg["users"]):  # o serviço inscreveu contas novas
                self._reload_users()
            self._mark_dirty()
            GLib.timeout_add_seconds(4, lambda: (self.info.hide(), False)[1])
            return True
        except PermissionError:
            self._msg("Sem permissão para salvar. Sua conta precisa estar no grupo "
                      "'tempofamilia-admin' (saia e entre novamente na sessão após a instalação).",
                      Gtk.MessageType.ERROR)
        except Exception as exc:
            self._msg("Erro ao salvar: %s" % exc, Gtk.MessageType.ERROR)
        return False

    def _on_add_user(self, *_):
        admins = set()
        try:
            admins = set(grp.getgrnam("sudo").gr_mem)
        except KeyError:
            pass
        candidates = [p.pw_name for p in pwd.getpwall()
                      if 1000 <= p.pw_uid < 60000 and p.pw_name not in self.cfg["users"]
                      and p.pw_name not in admins and p.pw_shell not in ("/usr/sbin/nologin", "/bin/false")]
        if not candidates:
            self._msg("Não há outras contas comuns (sem privilégios de administrador) neste computador. "
                      "Crie a conta da criança em Configurações do sistema → Usuários e grupos.",
                      Gtk.MessageType.WARNING)
            return
        d = Gtk.Dialog(title="Supervisionar conta", transient_for=self, modal=True)
        d.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Supervisionar", Gtk.ResponseType.OK)
        box = d.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        box.add(_label("Escolha a conta da criança:"))
        combo = Gtk.ComboBoxText()
        for c in candidates:
            combo.append(c, c)
        combo.set_active(0)
        box.add(combo)
        d.show_all()
        r = d.run()
        name = combo.get_active_id()
        d.destroy()
        if r != Gtk.ResponseType.OK or not name:
            return
        try:
            in_group = name in grp.getgrnam(KIDS_GROUP).gr_mem
        except KeyError:
            in_group = False
        if not in_group:
            # inclusão no grupo exige privilégio de root
            rc = subprocess.call(["pkexec", "/usr/bin/gpasswd", "-a", name, KIDS_GROUP])
            if rc != 0:
                self._msg("Não foi possível adicionar %s ao grupo %s." % (name, KIDS_GROUP),
                          Gtk.MessageType.ERROR)
                return
        self.cfg["users"][name] = cfgmod.default_user()
        self.user = name
        self._reload_users()
        self._on_save()

    # ================================================================== painel
    def _build_dashboard(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin=18)

        bar = Gtk.Box(spacing=8)
        group = None
        self.period_buttons = {}
        linked = Gtk.Box()
        linked.get_style_context().add_class("linked")
        for key, title in (("day", "Dia"), ("week", "Semana"), ("month", "Mês")):
            b = Gtk.RadioButton.new_with_label_from_widget(group, title)
            b.set_mode(False)
            group = group or b
            linked.pack_start(b, False, False, 0)
            self.period_buttons[key] = b
        self.period_buttons["week"].set_active(True)
        for key, b in self.period_buttons.items():
            b.connect("toggled", self._on_period, key)
        bar.pack_start(linked, False, False, 0)
        prev_b = Gtk.Button.new_from_icon_name("go-previous-symbolic", Gtk.IconSize.BUTTON)
        next_b = Gtk.Button.new_from_icon_name("go-next-symbolic", Gtk.IconSize.BUTTON)
        prev_b.connect("clicked", lambda *_: self._shift(-1))
        next_b.connect("clicked", lambda *_: self._shift(1))
        today_b = Gtk.Button(label="Hoje")
        today_b.connect("clicked", lambda *_: self._go_today())
        self.period_label = _label("", "section-title")
        bar.pack_start(prev_b, False, False, 0)
        bar.pack_start(next_b, False, False, 0)
        bar.pack_start(today_b, False, False, 0)
        bar.pack_start(self.period_label, False, False, 8)
        refresh = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh.set_tooltip_text("Atualizar")
        refresh.connect("clicked", lambda *_: self.refresh_dashboard())
        bar.pack_end(refresh, False, False, 0)
        box.pack_start(bar, False, False, 0)

        tiles = Gtk.Box(spacing=12, homogeneous=True)
        self.kpis = {}
        for key, title in (("total", "Tempo de tela"), ("avg", "Média por dia"),
                           ("today", "Restante hoje"), ("top", "Mais usado")):
            frame = Gtk.Frame()
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            inner.get_style_context().add_class("kpi")
            t = _label(title, "kpi-label")
            v = _label("—", "kpi-value")
            v.set_ellipsize(Pango.EllipsizeMode.END)
            s = _label("", "dim")
            s.set_ellipsize(Pango.EllipsizeMode.END)
            for w in (t, v, s):
                inner.pack_start(w, False, False, 0)
            frame.add(inner)
            tiles.pack_start(frame, True, True, 0)
            self.kpis[key] = (t, v, s)
        box.pack_start(tiles, False, False, 0)

        self.chart_title = _label("", "section-title")
        box.pack_start(self.chart_title, False, False, 0)
        self.chart = BarChart()
        box.pack_start(self.chart, False, False, 0)
        legend = _label("Barras: tempo de tela • Linha tracejada: limite do dia • "
                        "Passe o mouse sobre as barras para ver detalhes", "dim")
        box.pack_start(legend, False, False, 0)

        self.apps_title = _label("Uso por aplicativo", "section-title")
        box.pack_start(self.apps_title, False, False, 0)
        self.app_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.app_list.get_style_context().add_class("frame")
        box.pack_start(self.app_list, False, False, 0)

        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.add(box)
        return sw

    def _on_period(self, button, key):
        if button.get_active():
            self.period = key
            self.refresh_dashboard()

    def _go_today(self):
        self.anchor = _dt.date.today()
        self.refresh_dashboard()

    def _shift(self, direction):
        a = self.anchor
        if self.period == "day":
            a += _dt.timedelta(days=direction)
        elif self.period == "week":
            a += _dt.timedelta(days=7 * direction)
        else:
            m = a.month - 1 + direction
            y = a.year + m // 12
            m = m % 12 + 1
            a = a.replace(year=y, month=m, day=min(a.day, calendar.monthrange(y, m)[1]))
        self.anchor = min(a, _dt.date.today())
        self.refresh_dashboard()

    def _range(self):
        a = self.anchor
        if self.period == "day":
            return a, a
        if self.period == "week":
            start = a - _dt.timedelta(days=a.weekday())
            return start, start + _dt.timedelta(days=6)
        start = a.replace(day=1)
        return start, a.replace(day=calendar.monthrange(a.year, a.month)[1])

    def refresh_dashboard(self):
        start, end = self._range()
        today = _dt.date.today()
        if self.period == "day":
            title = "Hoje" if start == today else "%s, %d de %s" % (
                WEEKDAYS[start.weekday()], start.day, MONTHS[start.month - 1])
        elif self.period == "week":
            title = "%d/%02d – %d/%02d/%d" % (start.day, start.month, end.day, end.month, end.year)
        else:
            title = "%s de %d" % (MONTHS[start.month - 1].capitalize(), start.year)
        self.period_label.set_text(title)

        for child in self.app_list.get_children():
            self.app_list.remove(child)

        db = self._open_db()
        ucfg = self._ucfg()
        if db is None or self.user is None:
            self.chart.set_data([])
            for t, v, s in self.kpis.values():
                v.set_text("—")
                s.set_text("")
            self.app_list.add(_label("  Ainda não há dados de uso.", "dim"))
            self.app_list.show_all()
            return
        try:
            daily = db.daily(self.user, start.isoformat(), end.isoformat())
            per_app = db.per_app(self.user, start.isoformat(), end.isoformat())
            used_today = db.used_seconds(self.user, today.isoformat())
            hourly = db.hourly(self.user, start.isoformat()) if self.period == "day" else None
        finally:
            db.close()

        total = sum(daily.values())
        last = min(end, today)
        days_elapsed = max(1, (last - start).days + 1) if start <= today else 1
        k = self.kpis
        k["total"][1].set_text(fmt_duration(total))
        k["total"][2].set_text({"day": "no dia", "week": "na semana", "month": "no mês"}[self.period])
        if self.period == "day":
            k["avg"][0].set_text("Limite do dia")
            lim = daily_limit_seconds(ucfg, start) if ucfg else None
            k["avg"][1].set_text(fmt_duration(lim) if lim is not None else "Sem limite")
            k["avg"][2].set_text("inclui tempo extra" if ucfg and ucfg["bonus"].get(start.isoformat()) else "")
        else:
            k["avg"][0].set_text("Média por dia")
            k["avg"][1].set_text(fmt_duration(total / days_elapsed))
            busiest = max(daily.items(), key=lambda kv: kv[1]) if daily else None
            if busiest:
                d = _dt.date.fromisoformat(busiest[0])
                k["avg"][2].set_text("pico: %s %02d/%02d (%s)" % (
                    WEEKDAYS_SHORT[d.weekday()], d.day, d.month, fmt_duration(busiest[1], True)))
            else:
                k["avg"][2].set_text("")
        if ucfg:
            st = evaluate(ucfg, _dt.datetime.now(), used_today)
            if not ucfg["enabled"]:
                k["today"][1].set_text("Livre")
                k["today"][2].set_text("supervisão desativada")
            elif not st.allowed:
                k["today"][1].set_text("Bloqueado")
                k["today"][2].set_text(st.message)
            elif st.remaining is None:
                k["today"][1].set_text("Ilimitado")
                k["today"][2].set_text("usado hoje: %s" % fmt_duration(used_today))
            else:
                k["today"][1].set_text(fmt_duration(st.remaining))
                k["today"][2].set_text("usado hoje: %s" % fmt_duration(used_today))
        if per_app:
            k["top"][1].set_text(per_app[0][1])
            k["top"][2].set_text(fmt_duration(per_app[0][2]))
        else:
            k["top"][1].set_text("—")
            k["top"][2].set_text("")

        # gráfico
        if self.period == "day":
            self.chart_title.set_text("Tempo de tela por hora")
            bars = [("%02d" % h, hourly[h], "%02d:00 – %02d:59" % (h, h), None) for h in range(24)]
            hl = _dt.datetime.now().hour if start == today else None
        else:
            self.chart_title.set_text("Tempo de tela por dia")
            bars, hl = [], None
            d = start
            while d <= end:
                lim = daily_limit_seconds(ucfg, d) if ucfg else None
                lbl = WEEKDAYS_SHORT[d.weekday()] if self.period == "week" else str(d.day)
                full = "%s, %02d/%02d" % (WEEKDAYS[d.weekday()], d.day, d.month)
                bars.append((lbl, daily.get(d.isoformat(), 0), full, lim if d <= today else None))
                if d == today:
                    hl = len(bars) - 1
                d += _dt.timedelta(days=1)
        self.chart.set_data(bars, hl)

        # lista de apps
        app_total = sum(r[2] for r in per_app) or 1
        if not per_app:
            self.app_list.add(_label("  Nenhum aplicativo usado neste período.", "dim"))
        for app_id, name, secs in per_app[:25]:
            row = Gtk.Box(spacing=12, margin=8)
            row.pack_start(_app_icon(self.catalog.icon_of(app_id)), False, False, 0)
            name_lbl = _label(name)
            name_lbl.set_size_request(220, -1)
            name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            row.pack_start(name_lbl, False, False, 0)
            row.pack_start(ShareBar(secs / app_total), True, True, 0)
            pct = _label("%d%%" % round(100 * secs / app_total), "dim", xalign=1.0)
            pct.set_size_request(44, -1)
            row.pack_start(pct, False, False, 0)
            tl = _label(fmt_duration(secs), xalign=1.0)
            tl.set_size_request(90, -1)
            row.pack_start(tl, False, False, 0)
            tag = ""
            if ucfg and app_id in ucfg["apps"]:
                tag = "bloqueado" if ucfg["apps"][app_id]["blocked"] else "com limite"
            tag_lbl = _label(tag, "dim", xalign=1.0)
            tag_lbl.set_size_request(80, -1)
            row.pack_start(tag_lbl, False, False, 0)
            self.app_list.add(row)
        self.app_list.show_all()

    # ================================================================== horários
    def _build_schedule(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=18)

        top = Gtk.Box(spacing=10)
        top.pack_start(_label("Supervisão ativa para esta conta", "section-title"), False, False, 0)
        self.enabled_sw = Gtk.Switch()
        self.enabled_sw.connect("notify::active", self._on_sched_changed)
        top.pack_start(self.enabled_sw, False, False, 0)
        box.pack_start(top, False, False, 0)

        box.pack_start(_label("Horários permitidos", "section-title"), False, False, 0)
        box.pack_start(_label("Azul = pode usar o computador. Clique e arraste para pintar; "
                              "clique no nome do dia para alternar o dia todo.", "dim", wrap=True),
                       False, False, 0)
        self.grid = ScheduleGrid(WEEKDAYS, on_change=self._on_sched_changed)
        box.pack_start(self.grid, False, False, 0)
        presets = Gtk.Box(spacing=6)
        for title, fn in (("Permitir tudo", self._sched_all),
                          ("Bloquear tudo", self._sched_none),
                          ("Copiar segunda para os dias úteis", self._sched_copy_weekdays),
                          ("Padrão escolar (07h–21h)", self._sched_default)):
            b = Gtk.Button(label=title)
            b.connect("clicked", lambda _b, f=fn: f())
            presets.pack_start(b, False, False, 0)
        box.pack_start(presets, False, False, 0)

        cols = Gtk.Box(spacing=24)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        left.pack_start(_label("Limite diário de tempo de tela", "section-title"), False, False, 0)
        self.limit_box = Gtk.Box()
        left.pack_start(self.limit_box, False, False, 0)
        cols.pack_start(left, False, False, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        right.pack_start(_label("Quando o tempo acabar", "section-title"), False, False, 0)
        self.action_combo = Gtk.ComboBoxText()
        self.action_combo.append("logout", "Encerrar a sessão (recomendado)")
        self.action_combo.append("lock", "Bloquear a tela")
        self.action_combo.connect("changed", self._on_sched_changed)
        right.pack_start(self.action_combo, False, False, 0)
        right.pack_start(_label("A criança recebe avisos 15, 5 e 1 minuto antes\n"
                                "e mais 60 segundos para salvar o trabalho.", "dim"), False, False, 0)

        right.pack_start(_label("Tempo extra hoje", "section-title"), False, False, 6)
        self.bonus_label = _label("", "dim")
        right.pack_start(self.bonus_label, False, False, 0)
        bb = Gtk.Box(spacing=6)
        for m in (15, 30, 60):
            b = Gtk.Button(label="+%d min" % m)
            b.connect("clicked", lambda _b, v=m: self._add_bonus(v))
            bb.pack_start(b, False, False, 0)
        b = Gtk.Button(label="Zerar")
        b.connect("clicked", lambda _b: self._add_bonus(None))
        bb.pack_start(b, False, False, 0)
        right.pack_start(bb, False, False, 0)
        right.pack_start(_label("O tempo extra vale só para hoje e é somado ao limite diário\n"
                                "(não amplia os horários permitidos).", "dim"), False, False, 0)
        cols.pack_start(right, False, False, 0)
        box.pack_start(cols, False, False, 0)

        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.add(box)
        self.sched_page = box
        return sw

    def _load_user_into_widgets(self):
        ucfg = self._ucfg()
        self._loading = True
        try:
            self.sched_page.set_sensitive(ucfg is not None)
            for child in self.limit_box.get_children():
                self.limit_box.remove(child)
            if ucfg is None:
                self.app_store.clear()
                return
            self.enabled_sw.set_active(ucfg["enabled"])
            self.grid.set_slots([cfgmod.intervals_to_slots(ucfg["schedule"][str(i)]) for i in range(7)])
            self.action_combo.set_active_id(ucfg["action"])
            self.limit_editor = LimitEditor(ucfg["daily_limit"])
            for c, s in self.limit_editor.rows:
                c.connect("toggled", self._on_sched_changed)
                s.connect("value-changed", self._on_sched_changed)
            self.limit_box.pack_start(self.limit_editor, False, False, 0)
            self.limit_box.show_all()
            self._update_bonus_label()
            self._fill_apps()
        finally:
            self._loading = False
            self._mark_dirty()

    def _on_sched_changed(self, *_):
        if self._loading:
            return
        ucfg = self._ucfg()
        if ucfg is None:
            return
        ucfg["enabled"] = self.enabled_sw.get_active()
        ucfg["schedule"] = {str(i): cfgmod.slots_to_intervals(self.grid.slots[i]) for i in range(7)}
        ucfg["action"] = self.action_combo.get_active_id() or "logout"
        ucfg["daily_limit"] = self.limit_editor.get_limits()
        self._mark_dirty()

    def _set_grid(self, slots):
        self.grid.set_slots(slots)
        self._on_sched_changed()

    def _sched_all(self):
        self._set_grid([[True] * cfgmod.SLOTS_PER_DAY for _ in range(7)])

    def _sched_none(self):
        self._set_grid([[False] * cfgmod.SLOTS_PER_DAY for _ in range(7)])

    def _sched_copy_weekdays(self):
        mon = list(self.grid.slots[0])
        self._set_grid([list(mon) if i < 5 else self.grid.slots[i] for i in range(7)])

    def _sched_default(self):
        self._set_grid([cfgmod.intervals_to_slots(["07:00-21:00"]) for _ in range(7)])

    def _update_bonus_label(self):
        ucfg = self._ucfg()
        b = ucfg["bonus"].get(_dt.date.today().isoformat(), 0) if ucfg else 0
        self.bonus_label.set_text("Concedido hoje: %s" % (fmt_duration(b * 60) if b else "nenhum"))

    def _add_bonus(self, minutes):
        ucfg = self._ucfg()
        if ucfg is None:
            return
        key = _dt.date.today().isoformat()
        if minutes is None:
            ucfg["bonus"].pop(key, None)
        else:
            ucfg["bonus"][key] = ucfg["bonus"].get(key, 0) + minutes
        self._update_bonus_label()
        self._on_save()
        self.refresh_dashboard()

    # ================================================================== aplicativos
    def _build_apps(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=18)
        box.pack_start(_label("Bloqueie aplicativos ou defina quanto tempo por dia cada um pode ser usado. "
                              "Aplicativos bloqueados ou sem tempo restante são fechados automaticamente.",
                              "dim", wrap=True), False, False, 0)
        from gi.repository import GdkPixbuf
        self.app_store = Gtk.ListStore(str, GdkPixbuf.Pixbuf, str, str, str)  # id, ícone, nome, regra, uso
        view = Gtk.TreeView(model=self.app_store)
        col = Gtk.TreeViewColumn("Aplicativo")
        r_icon = Gtk.CellRendererPixbuf()
        r_txt = Gtk.CellRendererText()
        col.pack_start(r_icon, False)
        col.pack_start(r_txt, True)
        col.add_attribute(r_icon, "pixbuf", 1)
        col.add_attribute(r_txt, "text", 2)
        col.set_expand(True)
        view.append_column(col)
        view.append_column(Gtk.TreeViewColumn("Regra", Gtk.CellRendererText(), text=3))
        view.append_column(Gtk.TreeViewColumn("Usado hoje", Gtk.CellRendererText(), text=4))
        view.connect("row-activated", lambda *_: self._edit_app())
        self.app_view = view
        sw = Gtk.ScrolledWindow()
        sw.add(view)
        box.pack_start(sw, True, True, 0)

        btns = Gtk.Box(spacing=6)
        for title, fn in (("Adicionar aplicativo…", self._add_app), ("Editar regras…", self._edit_app),
                          ("Remover", self._remove_app)):
            b = Gtk.Button(label=title)
            b.connect("clicked", lambda _b, f=fn: f())
            btns.pack_start(b, False, False, 0)
        box.pack_start(btns, False, False, 0)
        return box

    @staticmethod
    def _rule_text(rule):
        if rule["blocked"]:
            return "Bloqueado"
        lims = rule["daily_limit"]
        vals = {lims[str(i)] for i in range(7)}
        if vals == {None}:
            return "Sem limite"
        if len(vals) == 1:
            return "%s por dia" % fmt_duration(next(iter(vals)) * 60)
        parts, i = [], 0
        while i < 7:  # agrupa dias consecutivos com o mesmo limite
            j = i
            while j + 1 < 7 and lims[str(j + 1)] == lims[str(i)]:
                j += 1
            v = lims[str(i)]
            days = WEEKDAYS_SHORT[i] if i == j else "%s–%s" % (WEEKDAYS_SHORT[i], WEEKDAYS_SHORT[j])
            parts.append("%s: %s" % (days, "sem limite" if v is None else fmt_duration(v * 60)))
            i = j + 1
        return " · ".join(parts)

    def _fill_apps(self):
        self.app_store.clear()
        ucfg = self._ucfg()
        if ucfg is None:
            return
        used = {}
        db = self._open_db()
        if db:
            try:
                used = db.used_by_app(self.user, _dt.date.today().isoformat())
            finally:
                db.close()
        for app_id, rule in sorted(ucfg["apps"].items(), key=lambda kv: kv[1]["name"].lower()):
            icon = _icon_pixbuf(self.catalog.icon_of(app_id))
            self.app_store.append([app_id, icon, rule["name"], self._rule_text(rule),
                                   fmt_duration(used.get(app_id, 0))])

    def _selected_app(self):
        model, it = self.app_view.get_selection().get_selected()
        return model[it][0] if it else None

    def _add_app(self):
        ucfg = self._ucfg()
        if ucfg is None:
            return
        recent = []
        db = self._open_db()
        if db:
            try:
                today = _dt.date.today()
                recent = [(a, n) for a, n, _s in db.per_app(
                    self.user, (today - _dt.timedelta(days=30)).isoformat(), today.isoformat())
                    if a not in ucfg["apps"]][:15]
            finally:
                db.close()
        chooser = AppChooser(self, self.catalog, recent)
        r = chooser.run()
        sel = chooser.selected()
        chooser.destroy()
        if r != Gtk.ResponseType.OK or not sel:
            return
        app_id, name = sel
        rule = ucfg["apps"].get(app_id) or {"name": name, "blocked": False, "match": [],
                                            "daily_limit": {str(i): 60 for i in range(7)}}
        if app_id.startswith(("wm:", "proc:")) and not rule["match"]:
            rule["match"] = [app_id.split(":", 1)[1]]
        if self._run_rule_dialog(rule):
            ucfg["apps"][app_id] = rule
            self._fill_apps()
            self._mark_dirty()

    def _run_rule_dialog(self, rule):
        d = AppRuleDialog(self, rule)
        ok = d.run() == Gtk.ResponseType.OK
        if ok:
            d.apply_to(rule)
        d.destroy()
        return ok

    def _edit_app(self):
        app_id = self._selected_app()
        ucfg = self._ucfg()
        if not app_id or ucfg is None:
            return
        if self._run_rule_dialog(ucfg["apps"][app_id]):
            self._fill_apps()
            self._mark_dirty()

    def _remove_app(self):
        app_id = self._selected_app()
        ucfg = self._ucfg()
        if app_id and ucfg:
            ucfg["apps"].pop(app_id, None)
            self._fill_apps()
            self._mark_dirty()

    # ================================================================== atividade
    def _build_activity(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=18)
        box.pack_start(_label("Eventos recentes: logins negados, sessões encerradas, aplicativos "
                              "fechados e avisos enviados.", "dim", wrap=True), False, False, 0)
        self.event_store = Gtk.ListStore(str, str, str)
        view = Gtk.TreeView(model=self.event_store)
        for i, title in enumerate(("Data e hora", "Evento", "Detalhe")):
            r = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END if i == 2 else Pango.EllipsizeMode.NONE)
            c = Gtk.TreeViewColumn(title, r, text=i)
            c.set_resizable(True)
            c.set_expand(i == 2)
            view.append_column(c)
        sw = Gtk.ScrolledWindow()
        sw.add(view)
        box.pack_start(sw, True, True, 0)
        b = Gtk.Button(label="Atualizar", halign=Gtk.Align.START)
        b.connect("clicked", lambda *_: self.refresh_activity())
        box.pack_start(b, False, False, 0)
        return box

    def refresh_activity(self):
        self.event_store.clear()
        db = self._open_db()
        if not db or not self.user:
            return
        try:
            for ts, _user, kind, detail in db.events(self.user):
                when = _dt.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")
                self.event_store.append([when, EVENT_LABELS.get(kind, kind), detail or ""])
        finally:
            db.close()


class AdminApp(Gtk.Application):
    def __init__(self, config_path, db_path):
        super().__init__(application_id="io.github.tempoemfamilia.TempoEmFamilia")
        self.config_path = config_path
        self.db_path = db_path
        self.demo = False

    def do_activate(self):
        win = self.get_active_window()
        if win is None:
            win = AdminWindow(self, self.config_path, self.db_path)
            if self.demo:
                win.get_titlebar().set_subtitle("DEMONSTRAÇÃO – dados simulados")
        win.present()


def relaunch_with_admin_group(force=False):
    """Se a conta está no grupo de administradores mas a sessão ainda não "vê" o grupo
    (foi incluída depois do login), reabre o painel com `sg`, sem precisar sair da sessão."""
    if os.geteuid() == 0 or os.environ.get("TEMPOFAMILIA_SG"):
        return
    try:
        gr = grp.getgrnam(ADMIN_GROUP)
    except KeyError:
        return
    if gr.gr_gid in os.getgroups():
        return
    user = pwd.getpwuid(os.getuid()).pw_name
    if user not in gr.gr_mem and not force:
        return
    import shlex
    os.environ["TEMPOFAMILIA_SG"] = "1"
    cmd = " ".join(shlex.quote(a) for a in [os.path.realpath(sys.argv[0])] + sys.argv[1:])
    os.execvp("sg", ["sg", ADMIN_GROUP, "-c", cmd])


def main(argv=None):
    argv = argv if argv is not None else sys.argv
    if "--demo" not in argv:
        relaunch_with_admin_group()
    config_path, db_path = CONFIG_PATH, DB_PATH
    if "--demo" in argv:
        from ..demo import make_demo
        config_path, db_path = make_demo()
        argv = [a for a in argv if a != "--demo"]
    app = AdminApp(config_path, db_path)
    app.demo = "--demo" in (argv if argv is not None else sys.argv) or config_path != CONFIG_PATH
    return app.run(argv[:1])
