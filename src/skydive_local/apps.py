"""Installed applications (freedesktop .desktop entries) and Arabic/English name matching."""

from __future__ import annotations

import difflib
import os
from dataclasses import dataclass, field

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from .textnorm import key_form  # noqa: E402

# Spoken/colloquial names -> candidate desktop ids or executables (first installed wins).
ALIASES: dict[tuple[str, ...], tuple[str, ...]] = {
    ("firefox", "فايرفوكس", "فيرفوكس", "فاير فوكس", "فايرفكس", "فيرفكس", "فايرفوكس براوزر", "موزيلا", "mozilla"):
        ("firefox_firefox.desktop", "firefox.desktop", "firefox-esr.desktop"),
    ("browser", "web browser", "the internet", "internet", "متصفح", "المتصفح", "براوزر", "الانترنت", "النت",
     "متصفح الانترنت", "متصفح الويب"): ("__default_browser__",),
    ("chrome", "google chrome", "كروم", "جوجل كروم", "غوغل كروم", "قوقل كروم"):
        ("google-chrome.desktop", "chromium_chromium.desktop", "chromium.desktop", "chromium-browser.desktop"),
    ("chromium", "كروميوم"): ("chromium_chromium.desktop", "chromium.desktop", "chromium-browser.desktop"),
    ("terminal", "console", "command line", "shell", "طرفيه", "الطرفيه", "تيرمنال", "التيرمنال", "ترمنال", "الترمنال",
     "سطر الاوامر", "الشاشه السوداء", "كونسول"): ("org.gnome.Terminal.desktop", "org.gnome.Ptyxis.desktop", "xterm.desktop"),
    ("files", "file manager", "my files", "nautilus", "الملفات", "ملفات", "مدير الملفات", "مستكشف الملفات", "المستكشف"):
        ("org.gnome.Nautilus.desktop",),
    ("calculator", "calc", "حاسبه", "الحاسبه", "اله حاسبه", "الاله الحاسبه", "الحاسبة", "كالكوليتر", "الكالكوليتر",
     "حاسوبه", "اله الحاسبه"): ("org.gnome.Calculator.desktop", "gnome-calculator.desktop"),
    ("text editor", "editor", "notepad", "notes", "gedit", "gnome text editor", "محرر النصوص", "محرر نصوص", "المحرر",
     "محرر", "المفكره", "مفكره", "نوت باد", "النوت باد", "النوتس", "الملاحظات", "ملاحظات", "محرر الكتابه"):
        ("org.gnome.TextEditor.desktop", "org.gnome.gedit.desktop", "gedit.desktop"),
    ("settings", "system settings", "control center", "preferences", "الاعدادات", "اعدادات", "الضبط", "الاعدادات النظام",
     "اعدادات النظام", "السيتنجز", "سيتنجز"): ("gnome-control-center.desktop", "org.gnome.Settings.desktop"),
    ("code", "vs code", "vscode", "visual studio code", "visual studio", "في اس كود", "فيجوال ستوديو كود", "فيجوال ستوديو",
     "الفي اس كود", "كود"): ("code.desktop", "code_code.desktop", "codium.desktop"),
    ("software", "app store", "app center", "ubuntu software", "متجر التطبيقات", "مركز التطبيقات", "المتجر"):
        ("snap-store_snap-store.desktop", "snap-store_ubuntu-software.desktop", "org.gnome.Software.desktop"),
    ("system monitor", "task manager", "مراقب النظام", "مدير المهام", "التاسك مانجر"): ("org.gnome.SystemMonitor.desktop",
                                                                                    "gnome-system-monitor.desktop"),
    ("camera", "cheese", "الكاميرا", "كاميرا"): ("org.gnome.Cheese.desktop", "org.gnome.Snapshot.desktop"),
    ("word", "writer", "libreoffice writer", "وورد", "الوورد", "ورد", "رايتر"): ("libreoffice-writer.desktop",),
    ("excel", "spreadsheet", "calc spreadsheet", "libreoffice calc", "اكسل", "الاكسل", "جدول بيانات"): ("libreoffice-calc.desktop",),
    ("powerpoint", "presentation", "impress", "باوربوينت", "البوربوينت", "عرض تقديمي"): ("libreoffice-impress.desktop",),
    ("email", "mail", "thunderbird", "البريد", "الايميل", "ايميل", "البريد الالكتروني"):
        ("thunderbird_thunderbird.desktop", "thunderbird.desktop", "org.gnome.Evolution.desktop"),
    ("music", "rhythmbox", "مشغل الموسيقي", "الاغاني"): ("org.gnome.Rhythmbox3.desktop", "rhythmbox.desktop"),
    ("videos", "video player", "totem", "مشغل الفيديو", "الفيديوهات"): ("org.gnome.Totem.desktop", "vlc.desktop"),
    ("vlc", "في ال سي", "فلك"): ("vlc.desktop", "vlc_vlc.desktop"),
    ("blender", "بلندر", "بليندر"): ("blender.desktop",),
    ("gimp", "جيمب", "جمب"): ("gimp.desktop", "gimp_gimp.desktop"),
    ("telegram", "تيليجرام", "تلجرام", "تليجرام"): ("telegram-desktop_telegram-desktop.desktop", "org.telegram.desktop.desktop"),
    ("slack", "سلاك"): ("slack_slack.desktop", "slack.desktop"),
    ("spotify", "سبوتيفاي"): ("spotify_spotify.desktop", "spotify.desktop"),
    ("anydesk", "اني ديسك", "اني دسك"): ("anydesk.desktop",),
    ("screenshot", "screenshot tool", "اداه تصوير الشاشه"): ("org.gnome.Screenshot.desktop",),
    ("fixture", "test fixture", "skydive test fixture", "test app", "تطبيق الاختبار", "تطبيق التجربه", "شباك التجربه"):
        ("skydive-test-fixture.desktop",),
}


@dataclass
class App:
    id: str
    name: str
    names: list[str] = field(default_factory=list)  # all spellings we match against
    info: Gio.DesktopAppInfo | None = None

    def launch(self, env_unset: tuple[str, ...] = ("NO_AT_BRIDGE",)) -> None:
        ctx = Gio.AppLaunchContext()
        for var in env_unset:
            ctx.unsetenv(var)
        assert self.info is not None
        self.info.launch([], ctx)


class AppIndex:
    def __init__(self):
        self.apps: list[App] = []
        self.by_id: dict[str, App] = {}
        self.refresh()

    def refresh(self) -> None:
        self.apps, self.by_id = [], {}
        ctx = GLib.MainContext.default()
        for _ in range(50):  # let GIO's desktop-file monitors deliver pending changes
            if not ctx.iteration(False):
                break
        infos = list(Gio.AppInfo.get_all())
        known = {i.get_id() for i in infos}
        # GIO's cache can lag behind launchers created moments ago; rescan the folders
        # the user can write to (XDG_DATA_HOME and any writable XDG_DATA_DIRS entry).
        dirs = [GLib.get_user_data_dir()] + [d for d in GLib.get_system_data_dirs() if os.access(d, os.W_OK)]
        for d in dict.fromkeys(os.path.join(d, "applications") for d in dirs):
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                if fn.endswith(".desktop") and fn not in known:
                    extra = Gio.DesktopAppInfo.new_from_filename(os.path.join(d, fn))
                    if extra is not None:
                        infos.append(extra)
                        known.add(fn)
        for info in infos:
            if not isinstance(info, Gio.DesktopAppInfo):
                continue
            base = os.path.basename(info.get_filename() or "")
            if not info.should_show() and (info.get_id() or base) != "skydive-test-fixture.desktop":
                continue
            names = {info.get_name() or "", info.get_display_name() or "", info.get_generic_name() or ""}
            names |= set(info.get_keywords() or [])
            exe = os.path.basename((info.get_executable() or "").split()[0]) if info.get_executable() else ""
            if exe and exe not in ("env", "sh", "bash", "flatpak", "snap"):
                names.add(exe)
            fn = info.get_filename()
            if fn:
                kf = GLib.KeyFile()
                try:
                    kf.load_from_file(fn, GLib.KeyFileFlags.KEEP_TRANSLATIONS)
                    for key in ("Name", "GenericName", "Keywords"):
                        try:
                            v = kf.get_locale_string("Desktop Entry", key, "ar")
                        except GLib.Error:
                            continue
                        names |= {x for x in v.split(";") if x}
                except GLib.Error:
                    pass
            app_id = info.get_id() or os.path.basename(info.get_filename() or "")
            app = App(app_id, info.get_name() or "", sorted(n for n in names if n), info)
            self.apps.append(app)
            self.by_id[app.id] = app

    def default_browser(self) -> App | None:
        info = Gio.AppInfo.get_default_for_type("x-scheme-handler/https", False)
        return self.by_id.get(info.get_id()) if info else None

    def resolve(self, spoken: str) -> tuple[App | None, list[App]]:
        """Best app for a spoken/typed name, plus near alternatives."""
        q = key_form(spoken)
        if not q:
            return None, []
        for spellings, ids in ALIASES.items():
            if q in {key_form(s) for s in spellings}:
                for app_id in ids:
                    if app_id == "__default_browser__":
                        b = self.default_browser()
                        if b:
                            return b, []
                        continue
                    if app_id in self.by_id:
                        return self.by_id[app_id], []
        scored: list[tuple[float, App]] = []
        for app in self.apps:
            best = 0.0
            for n in app.names:
                k = key_form(n)
                if not k:
                    continue
                if k == q:
                    s = 1.0
                elif k.startswith(q) or q.startswith(k) and len(k) >= 4:
                    s = 0.88
                elif len(q) >= 4 and q in k:
                    s = 0.8
                else:
                    s = difflib.SequenceMatcher(None, q, k).ratio() * 0.9
                best = max(best, s)
            if best >= 0.72:
                scored.append((best, app))
        scored.sort(key=lambda t: -t[0])
        if not scored:
            return None, []
        top = scored[0]
        alts = [a for s, a in scored[1:4] if s >= top[0] - 0.05]
        return top[1], alts


def canonical(spoken: str) -> str:
    """Alias-group key for a spoken app name (for comparing transcripts), else its key form."""
    q = key_form(spoken)
    for spellings, ids in ALIASES.items():
        if q in {key_form(s) for s in spellings}:
            return ids[0]
    return q
