import datetime as dt
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tempofamilia import config as c  # noqa: E402
from tempofamilia import pamcheck  # noqa: E402
from tempofamilia.apps import Catalog, Identifier, Proc  # noqa: E402
from tempofamilia.db import UsageDB  # noqa: E402
from tempofamilia.policy import evaluate, evaluate_app, next_allowed_start  # noqa: E402

MON = dt.date(2026, 12, 21)  # segunda-feira


def at(day, hh, mm=0):
    return dt.datetime.combine(day, dt.time(hh, mm))


class IntervalTests(unittest.TestCase):
    def test_roundtrip(self):
        slots = c.intervals_to_slots(["07:00-12:00", "13:30-24:00"])
        self.assertEqual(sum(slots), 10 + 21)
        self.assertEqual(c.slots_to_intervals(slots), ["07:00-12:00", "13:30-24:00"])

    def test_invalid(self):
        for bad in ("25:00-26:00", "10:00-09:00", "abc", "07:60-08:00"):
            with self.assertRaises(ValueError):
                c.parse_interval(bad)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.u = c.default_user()  # 07-21, 120 min dias úteis, 180 fim de semana

    def test_outside_schedule(self):
        st = evaluate(self.u, at(MON, 6, 30), 0)
        self.assertFalse(st.allowed)
        self.assertEqual(st.reason, "schedule")
        self.assertIn("hoje às 07:00", st.message)
        st = evaluate(self.u, at(MON, 21, 0), 0)
        self.assertFalse(st.allowed)
        self.assertIn("amanhã às 07:00", st.message)

    def test_limit_remaining(self):
        st = evaluate(self.u, at(MON, 10), 30 * 60)
        self.assertTrue(st.allowed)
        self.assertEqual(st.reason, "limit")
        self.assertAlmostEqual(st.remaining, 90 * 60)

    def test_window_shorter_than_limit(self):
        st = evaluate(self.u, at(MON, 20, 30), 0)
        self.assertEqual(st.reason, "schedule")
        self.assertAlmostEqual(st.remaining, 30 * 60)

    def test_limit_exhausted_and_bonus(self):
        self.assertFalse(evaluate(self.u, at(MON, 10), 120 * 60).allowed)
        self.u["bonus"][MON.isoformat()] = 30
        st = evaluate(self.u, at(MON, 10), 120 * 60)
        self.assertTrue(st.allowed)
        self.assertAlmostEqual(st.remaining, 30 * 60)

    def test_no_limit_and_midnight_chain(self):
        self.u["daily_limit"] = {d: None for d in c.DAYS}
        self.u["schedule"]["0"] = ["22:00-24:00"]
        self.u["schedule"]["1"] = ["00:00-01:00", "08:00-09:00"]
        st = evaluate(self.u, at(MON, 23), 0)
        self.assertTrue(st.allowed)
        self.assertAlmostEqual(st.remaining, 2 * 3600)

    def test_disabled(self):
        self.u["enabled"] = False
        self.assertTrue(evaluate(self.u, at(MON, 3), 99999).allowed)

    def test_no_window_all_week(self):
        self.u["schedule"] = {d: [] for d in c.DAYS}
        st = evaluate(self.u, at(MON, 10), 0)
        self.assertFalse(st.allowed)
        self.assertEqual(next_allowed_start(self.u, at(MON, 10)), "")

    def test_apps(self):
        rule = {"name": "Jogo", "blocked": False, "match": [],
                "daily_limit": {d: (30 if d == "0" else None) for d in c.DAYS}}
        self.assertTrue(evaluate_app(rule, MON, 10 * 60).allowed)
        self.assertFalse(evaluate_app(rule, MON, 30 * 60).allowed)
        self.assertTrue(evaluate_app(rule, MON + dt.timedelta(days=1), 999 * 60).allowed)
        rule["blocked"] = True
        self.assertEqual(evaluate_app(rule, MON, 0).reason, "blocked")


class ConfigAndDBTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cfg_path = os.path.join(self.dir, "config.json")
        self.db_path = os.path.join(self.dir, "usage.db")

    def test_save_load(self):
        cfg = c.default_config()
        cfg["users"]["kid"] = c.default_user()
        cfg["users"]["kid"]["apps"]["firefox"] = {"name": "Firefox", "blocked": True}
        c.save(cfg, self.cfg_path)
        back = c.load(self.cfg_path)
        self.assertTrue(back["users"]["kid"]["apps"]["firefox"]["blocked"])
        self.assertEqual(back["users"]["kid"]["apps"]["firefox"]["daily_limit"]["3"], None)
        self.assertEqual(oct(os.stat(self.cfg_path).st_mode & 0o777), "0o660")

    def test_invalid_config_rejected(self):
        with self.assertRaises(ValueError):
            c.normalize({"users": {"kid": {"action": "explodir"}}})

    def test_usage_queries(self):
        db = UsageDB(self.db_path)
        t = at(MON, 10, 15).timestamp()
        db.add_usage("kid", t, 600, ["firefox"])
        db.add_usage("kid", t + 60, 300, ["firefox", "vlc"])
        db.add_usage("kid", at(MON, 15).timestamp(), 120)
        db.add_usage("kid", at(MON + dt.timedelta(days=1), 9).timestamp(), 60, ["vlc"])
        db.set_app_names({"firefox": ("Firefox", None)})
        self.assertEqual(db.used_seconds("kid", MON.isoformat()), 1020)
        self.assertEqual(db.used_by_app("kid", MON.isoformat()), {"firefox": 900, "vlc": 300})
        self.assertEqual(db.hourly("kid", MON.isoformat())[10], 900)
        self.assertEqual(db.daily("kid", MON.isoformat(), (MON + dt.timedelta(days=6)).isoformat()),
                         {MON.isoformat(): 1020, (MON + dt.timedelta(days=1)).isoformat(): 60})
        apps = db.per_app("kid", MON.isoformat(), (MON + dt.timedelta(days=1)).isoformat())
        self.assertEqual(apps[0], ("firefox", "Firefox", 900))
        self.assertEqual(apps[1], ("vlc", "vlc", 360))
        db.add_event("kid", "app_blocked", "Firefox")
        db.close()
        ro = UsageDB(self.db_path, readonly=True)
        self.assertEqual(ro.events("kid")[0][2], "app_blocked")
        ro.close()

    def test_pamcheck(self):
        cfg = c.default_config()
        cfg["users"]["kid"] = c.default_user()
        c.save(cfg, self.cfg_path)
        ok, _ = pamcheck.check("kid", self.cfg_path, self.db_path, now=at(MON, 10))
        self.assertTrue(ok)
        ok, msg = pamcheck.check("kid", self.cfg_path, self.db_path, now=at(MON, 23))
        self.assertFalse(ok)
        self.assertIn("Fora do horário", msg)
        ok, _ = pamcheck.check("pai", self.cfg_path, self.db_path, now=at(MON, 23))
        self.assertTrue(ok)  # contas não supervisionadas nunca são bloqueadas
        db = UsageDB(self.db_path)
        db.add_usage("kid", at(MON, 9).timestamp(), 2 * 3600)
        db.close()
        ok, msg = pamcheck.check("kid", self.cfg_path, self.db_path, now=at(MON, 10))
        self.assertFalse(ok)
        self.assertIn("acabou", msg)


class IdentifierTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        files = {
            "firefox.desktop": "Exec=firefox %u\nStartupWMClass=firefox",
            "google-chrome.desktop": "Exec=/usr/bin/google-chrome-stable %U\nStartupWMClass=Google-chrome",
            "org.mozilla.Thunderbird.desktop": "Exec=/usr/bin/flatpak run --branch=stable org.mozilla.Thunderbird",
            "cinnamon-settings.desktop": "Exec=cinnamon-settings\nName[pt_BR]=Configurações",
            "python3.desktop": "Exec=python3\nNoDisplay=true",
        }
        for name, body in files.items():
            with open(os.path.join(d, name), "w") as fh:
                fh.write("[Desktop Entry]\nType=Application\nName=%s\n%s\n" % (name, body))
        import tempofamilia.apps as apps_mod
        self._dirs = apps_mod.APP_DIRS
        apps_mod.APP_DIRS = []
        self.cat = Catalog([d])
        self.ident = Identifier(self.cat, {"minecraft": {"match": ["java-minecraft", "Minecraft*"]}})

    def tearDown(self):
        import tempofamilia.apps as apps_mod
        apps_mod.APP_DIRS = self._dirs

    def proc(self, exe, argv, comm=None, cgroup=""):
        return Proc(1, 1000, exe, comm or os.path.basename(exe)[:15], argv, cgroup)

    def test_processes(self):
        p = self.proc("/usr/lib/firefox/firefox", ["/usr/lib/firefox/firefox", "-contentproc"])
        self.assertEqual(self.ident.identify_proc(p), "firefox")
        p = self.proc("/usr/bin/python3.12", ["/usr/bin/python3", "/usr/bin/cinnamon-settings"])
        self.assertEqual(self.ident.identify_proc(p), "cinnamon-settings")
        p = self.proc("/usr/bin/python3.12", ["python3", "-c", "x"])
        self.assertIsNone(self.ident.identify_proc(p))
        p = self.proc("/app/lib/thunderbird/thunderbird", ["thunderbird"],
                      cgroup="0::/user.slice/app-flatpak-org.mozilla.Thunderbird-1234.scope")
        self.assertEqual(self.ident.identify_proc(p), "org.mozilla.Thunderbird")
        p = self.proc("/usr/bin/java-minecraft", ["java-minecraft"])
        self.assertEqual(self.ident.identify_proc(p), "minecraft")

    def test_windows(self):
        self.assertEqual(self.ident.identify_window(("google-chrome", "Google-chrome"), None), "google-chrome")
        self.assertIsNone(self.ident.identify_window(("nemo-desktop", "Nemo-desktop"), None))
        self.assertEqual(self.ident.identify_window(("foo", "Foo"), None), "wm:Foo")
        self.assertEqual(self.cat.name_of("cinnamon-settings"), "Configurações")


class AutoEnrollTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cfg_path = os.path.join(self.dir, "config.json")
        cfg = c.default_config()
        cfg["users"]["lucas"] = c.default_user()
        cfg["auto_enroll"] = {"enabled": True, "known": ["responsavel", "lucas"]}
        c.save(cfg, self.cfg_path)
        os.environ["TEMPOFAMILIA_RUN_DIR"] = self.dir
        from tempofamilia import daemon
        self.d = daemon.Daemon(self.cfg_path, os.path.join(self.dir, "usage.db"))
        self.d.reload_config()

    def test_new_regular_account_enrolled(self):
        accounts = {"responsavel": True, "lucas": False, "ana": False, "tio": True}
        self.assertEqual(self.d.auto_enroll(accounts), ["ana"])
        disk = c.load(self.cfg_path)
        self.assertIn("ana", disk["users"])
        self.assertNotIn("tio", disk["users"])  # administrador nunca é supervisionado
        self.assertIn("ana", disk["auto_enroll"]["known"])
        self.assertEqual(self.d.db.events("ana")[0][2], "auto_enrolled")
        # segunda passada: nada novo
        self.assertEqual(self.d.auto_enroll(accounts), [])

    def test_removed_account_not_reenrolled(self):
        self.d.auto_enroll({"ana": False})
        cfg = c.load(self.cfg_path)
        del cfg["users"]["ana"]
        c.save(cfg, self.cfg_path)
        self.d.cfg_mtime = None
        self.d.reload_config()
        self.assertEqual(self.d.auto_enroll({"ana": False}), [])

    def test_disabled(self):
        cfg = c.load(self.cfg_path)
        cfg["auto_enroll"]["enabled"] = False
        c.save(cfg, self.cfg_path)
        self.d.cfg_mtime = None
        self.d.reload_config()
        self.assertEqual(self.d.auto_enroll({"ana": False}), [])

    def test_real_accounts_scan(self):
        accts = c.regular_accounts()
        self.assertTrue(all(isinstance(v, bool) for v in accts.values()))


if __name__ == "__main__":
    unittest.main()
