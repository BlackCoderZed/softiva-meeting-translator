"""GTK controls and provider configuration."""
import json
import os
import threading
from dataclasses import asdict
from pathlib import Path
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Pango

import cli_translation as cli
from account_status import Accounts
import burmese
from providers import AUTH, Profile, Provider, Problem, SPEECH, TRANSLATION

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config"))/"softiva-meeting-translator"/"settings.json"


def box(vertical=False, gap=0, css=""):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                spacing=gap)
    if css:
        b.add_css_class(css)
    return b


def add(parent, *children):
    for child in children:
        parent.append(child)
    return parent


def label(text, css="", grow=False, wrap=False):
    w = Gtk.Label(label=text, xalign=0, hexpand=grow, wrap=wrap,
                  wrap_mode=Pango.WrapMode.WORD_CHAR)
    for style in css.split():
        w.add_css_class(style)
    return w


def icon(name, size=16):
    return Gtk.Image(icon_name=name+"-symbolic", pixel_size=size)


def button(name, text, action, css="plain", tip=""):
    b = Gtk.Button()
    if name and text:
        b.set_child(add(box(gap=8), icon(name), label(text)))
    elif name:
        b.set_child(icon(name))
    else:
        b.set_label(text)
    b.add_css_class(css)
    if tip:
        b.set_tooltip_text(tip)
        b.update_property([Gtk.AccessibleProperty.LABEL], [tip])
    b.connect("clicked", lambda *_: action())
    return b


class Choice(Gtk.DropDown):
    def __init__(self, values, selected=None, search=False):
        super().__init__(hexpand=True, enable_search=search)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.setup_label)
        factory.connect("bind", self.bind_label)
        self.set_factory(factory)
        self.set_values(values, selected)

    def setup_label(self, factory, row):
        row.set_child(Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=23, xalign=0))

    def bind_label(self, factory, row):
        text = row.get_item().get_string()
        row.get_child().set_text(text)
        row.get_child().set_tooltip_text(text)

    def set_values(self, values, selected=None):
        self.values = list(values)
        names = list(values.values()) if isinstance(values, dict) else self.values
        self.set_model(Gtk.StringList.new(names))
        self.set_selected(self.values.index(selected) if selected in self.values else 0)

    def value(self):
        n = self.get_selected()
        return self.values[n] if n < len(self.values) else None


class Config:
    """Keys live only in memory. Persist non-secret preferences atomically."""
    def __init__(self):
        self.keys = {}
        self.accounts = Accounts()
        try:
            self.data = json.loads(CONFIG.read_text())
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

        if self.data.get("source") == "my":
            self.select_local_language("my")

    def select_local_language(self, language):
        p = self.profile("speech")
        if language == "my" and p.name == "Whisper" and (
                not p.model or Path(p.model).name == "ggml-base-q5_1.bin"):
            self.data["speech"] = burmese.NAME
        elif language != "my" and p.name == burmese.NAME:
            self.data["speech"] = "Whisper"

    def profile(self, role, name=None):
        name = name or self.data.get(role, "Whisper")
        if name not in (SPEECH if role == "speech" else TRANSLATION):
            name = "Whisper"
        try:
            return Profile(**self.data[role+"_"+name])
        except (TypeError, KeyError):
            return Profile.default(name, role)

    def nickname(self, provider):
        key = self.accounts.get(provider).alias_key(provider)
        return self.data.get("display_names", {}).get(key, "") if key else ""

    def save(self):
        CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        tmp.replace(CONFIG)

    def provider(self, role):
        p = self.profile(role)
        return Provider(p, self.keys.get(p.identity, ""))


class Editor(Gtk.Box):
    def __init__(self, cfg, role):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.cfg, self.role = cfg, role
        active = cfg.profile(role)
        self.provider = Choice(SPEECH if role == "speech" else TRANSLATION, active.name)
        self.url = Gtk.Entry()
        self.model = Gtk.Entry(hexpand=True)
        self.fetch = button("view-refresh", "Load models", self.models, "soft")
        self.picker = Choice([])
        self.auth = Choice(AUTH)
        self.key = Gtk.PasswordEntry(show_peek_icon=True)
        self.note = label("", "muted", wrap=True)
        self.status = label("", "warning", wrap=True)
        self.account_signal = None
        self.name_key = None
        self.badge = label("", "avatar")
        self.badge.set_xalign(.5)
        self.badge.set_valign(Gtk.Align.CENTER)
        self.identity = label("", "field", True)
        self.identity.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.identity.set_max_width_chars(30)
        self.identity_detail = label("", "muted", True, True)
        self.check_account = button("view-refresh", "", self.refresh_account, "small", "Refresh sign-in status")
        self.sign_in = button("", "Sign in", self.login, "soft")
        self.test = button("", "Test translation", self.check_translation, "soft")
        self.alias = Gtk.Entry(max_length=48, placeholder_text="Display name on this device (optional)")
        self.alias.set_tooltip_text("Shown in Softiva only. Clear the field to use the provider identity.")
        self.account = add(box(True, 10, "account-card"),
            add(box(gap=11), self.badge,
                add(box(True, 3), self.identity, self.identity_detail), self.check_account),
            self.alias, add(box(gap=8), self.sign_in, self.test))
        self.test_note = label("The test translates “Good morning” into Spanish and uses account quota.",
                               "muted", wrap=True)
        self.key_status = label("", "muted", wrap=True)
        self.connect("map", self.on_map)
        self.connect("unmap", self.on_unmap)
        self.url_title = label("API base URL", "field")
        self.auth_title = label("Authentication", "field")
        self.model_title = label("Model", "field")
        self.key_title = label("API key or token", "field")
        self.browse = button("folder-open", "", self.choose_file, "soft", "Browse for a Whisper .bin file")
        add(self, label("Provider", "field"), self.provider, self.note,
            self.url_title, self.url, self.model_title,
            add(box(gap=8), self.model, self.fetch, self.browse), self.picker,
            self.auth_title, self.auth, self.key_title, self.key, self.key_status, self.account, self.test_note, self.status)
        self.provider.connect("notify::selected", self.load)
        self.auth.connect("notify::selected", self.credentials)
        self.url.connect("changed", self.credentials)
        self.key.connect("changed", self.show_key_state)
        self.picker.connect("notify::selected", self.pick_model)
        self.load()

    def on_map(self, *_):
        if self.account_signal is None:
            self.account_signal = self.cfg.accounts.connect("changed", self.show_account)
        self.show_account(self.cfg.accounts, self.provider.value())
        self.refresh_account()

    def on_unmap(self, *_):
        if self.account_signal is not None:
            self.cfg.accounts.disconnect(self.account_signal)
            self.account_signal = None

    def refresh_account(self):
        self.cfg.accounts.refresh(self.provider.value(), force=True)

    def show_account(self, accounts, name):
        if name != self.provider.value() or name not in cli.CLIENTS:
            return
        result = accounts.get(name)
        key = result.alias_key(name)
        if key != self.name_key:
            self.name_key = key
            self.alias.set_text(self.cfg.nickname(name))
        self.alias.set_visible(bool(key))
        alias = self.cfg.nickname(name)
        title = result.title(alias)
        self.identity.set_text(title)
        self.identity.set_tooltip_text(title)
        ok = result.state == "signed_in"
        subtitle = {
            "signed_out": "Sign in to use this provider.",
            "checking": "Checking the provider’s sign-in status.",
            "unavailable": "Check the provider connection and refresh.",
            "missing": f"Install the {cli.CLIENTS[name]} client to sign in.",
            "api_key": "The client is configured for API access.",
            "other": "The client manages this connection.",
        }.get(result.state, name)
        if ok and result.identity and (alias or result.name):
            subtitle = result.identity
        pending = name in accounts.pending
        if pending:
            subtitle = "Complete sign-in in your browser or terminal. This view updates automatically."
        self.identity_detail.set_text(subtitle)
        initial = (alias or result.name or result.identity).lstrip("@")[:1].upper()
        self.badge.set_text((initial or "✓") if ok else ("…" if result.state=="checking" else "–"))
        self.badge.set_css_classes(["avatar", "connected"] if ok else ["avatar"])
        self.sign_in.set_label("Sign in again" if ok else "Sign in")
        self.sign_in.set_css_classes(["plain" if ok else "soft"])
        self.sign_in.set_sensitive(result.state not in ("checking","missing"))
        self.check_account.set_sensitive(name not in accounts.busy)
        self.test.set_sensitive(result.state not in ("checking","signed_out","missing"))
        self.test_note.set_visible(self.test.get_sensitive())

    def show_key_state(self, *_):
        p = self.profile()
        visible = p.auth != "None" and p.name not in cli.CLIENTS
        self.key_status.set_visible(visible)
        if visible:
            if self.key.get_text().strip():
                message = "Key entered for this session"
            elif p.env and os.environ.get(p.env, "").strip():
                message = "Key available from " + p.env
            else:
                message = "API key required"
            self.key_status.set_text(message)

    def save_nickname(self):
        name = self.provider.value()
        if self.name_key and self.name_key == self.cfg.accounts.get(name).alias_key(name):
            value = self.alias.get_text().strip()
            if value:
                self.cfg.data.setdefault("display_names", {})[self.name_key] = value
            else:
                self.cfg.data.get("display_names", {}).pop(self.name_key, None)

    def pick_model(self, *_):
        if self.picker.value():
            self.model.set_text(self.picker.value())

    def choose_file(self):
        chooser = Gtk.FileChooserNative.new("Select a multilingual Whisper model", self.get_root(),
                                            Gtk.FileChooserAction.OPEN, "Choose", "Cancel")
        def chosen(dialog, result):
            if result == Gtk.ResponseType.ACCEPT and dialog.get_file().get_path():
                self.model.set_text(dialog.get_file().get_path())
            dialog.destroy()
        chooser.connect("response", chosen)
        chooser.show()

    def load(self, *_):
        p = self.cfg.profile(self.role, self.provider.value())
        builtin = p.name in ("Whisper", burmese.NAME)
        self.model.get_parent().set_visible(p.name != burmese.NAME)
        self.model_title.set_visible(p.name != burmese.NAME)
        account = p.name in cli.CLIENTS
        self.account.set_visible(account)
        self.test_note.set_visible(False)
        self.name_key = None
        self.alias.set_text("")
        for w in (self.url, self.url_title, self.fetch, self.auth, self.auth_title):
            w.set_visible(not builtin and not account)
        self.browse.set_visible(builtin)
        self.url.set_text(p.url)
        self.url.set_editable(p.name not in ("Groq", "OpenAI"))
        self.model.set_text(p.model)
        self.model.set_placeholder_text("Bundled Whisper Base" if builtin else "Enter the model ID")
        self.model_title.set_text("Multilingual model file (.bin)" if builtin else "Model ID")
        self.auth.set_selected(AUTH.index(p.auth))
        self.auth.set_sensitive(p.name not in ("Groq", "OpenAI"))
        if account:
            self.model.set_placeholder_text("Use the CLI default")
            self.model_title.set_text("Model ID (optional)")
            note = "Each translated caption sends text to this provider and uses your account quota."
        elif p.name == burmese.NAME:
            note = ("Dedicated offline Burmese speech recognition. This selects Burmese as "
                    "the spoken language. Choose a chat model for translation into another language.")
        elif builtin:
            note = ("Runs on your CPU. Leave the path empty for Whisper Base. Choosing Burmese with the bundled model switches to Burmese ASR."
                    if self.role == "speech" else
                    "Translates speech into English on this computer. For other languages, choose a chat provider.")
        elif self.role == "speech" and p.name == "Custom":
            note = ("Requires an audio transcription endpoint accepting multipart WAV uploads. "
                    "For LM Studio, select it on the Translation tab and use Burmese ASR or Whisper here.")
        elif self.role == "speech":
            note = "Sends short audio clips to the selected transcription endpoint."
        elif p.name in ("LM Studio", "Ollama"):
            note = "Start your local server, load a chat model and select its ID. Only transcript text goes to this server."
        else:
            note = "Sends transcript text to an OpenAI-compatible chat endpoint."
        self.note.set_text(note)
        self.credentials()
        if account:
            self.show_account(self.cfg.accounts, p.name)
            if self.get_mapped():
                self.cfg.accounts.refresh(p.name)

    def message(self, text, warn=True):
        self.status.set_css_classes(["warning" if warn else "muted"])
        self.status.set_text(text)

    def login(self):
        try:
            cli.login(self.provider.value())
            self.message("")
            self.cfg.accounts.after_login(self.provider.value())
        except Problem as exc:
            self.message(str(exc))

    def check_translation(self):
        p = self.profile()
        self.account.set_sensitive(False)
        self.message("Waiting for a sample translation…", False)
        def finish(message, error):
            self.account.set_sensitive(True)
            self.cfg.accounts.refresh(p.name, force=True)
            if p == self.profile():
                self.message(message, error)
            elif self.status.get_text().startswith("Waiting for"):
                self.message("")
        def run():
            try:
                translated = Provider(p).translate(b"", "Good morning", "en", "es")
                GLib.idle_add(finish, "Sample translation   ·   " + translated, False)
            except Problem as exc:
                GLib.idle_add(finish, str(exc), True)
        threading.Thread(target=run, daemon=True).start()

    def profile(self):
        return Profile(self.provider.value(), self.url.get_text().strip().rstrip("/"),
                       self.model.get_text().strip(), self.auth.value())

    def credentials(self, *_):
        p = self.profile()
        self.message("")
        self.picker.set_visible(False)
        enabled = p.auth != "None" and p.name != "Whisper"
        self.key.set_visible(enabled)
        self.key_title.set_visible(enabled)
        self.key.set_text(self.cfg.keys.get(p.identity, "") if enabled else "")
        self.show_key_state()
        self.key.set_property("placeholder-text", "Session only" + (f"  ·  or set {p.env}" if p.env else ""))

    def models(self):
        profile, key = self.profile(), self.key.get_text()
        self.fetch.set_sensitive(False)
        self.status.set_text("Checking available models…")
        def done(ids, error):
            self.fetch.set_sensitive(True)
            if self.profile().identity != profile.identity:
                return
            self.status.set_text(error)
            if ids:
                self.picker.set_values(ids, self.model.get_text())
                self.pick_model()
                self.picker.set_visible(True)
        def run():
            try:
                ids = Provider(profile, key, listing=True).models()
                GLib.idle_add(done, ids, "")
            except Problem as exc:
                GLib.idle_add(done, [], str(exc))
        threading.Thread(target=run, daemon=True).start()


class Settings(Gtk.Window):
    def __init__(self, parent, role="speech"):
        super().__init__(title="AI settings", modal=True, transient_for=parent,
                         default_width=530, default_height=640)
        self.add_css_class("softiva")
        self.parent_window = parent
        self.connect("notify::is-active", self.focus_changed)
        self.cfg = parent.cfg
        body = box(True, 16, "settings")
        self.stack = Gtk.Stack(vexpand=True)
        self.editors = {}
        for key, title in (("speech", "Speech recognition"), ("translation", "Translation")):
            editor = Editor(self.cfg, key)
            self.editors[key] = editor
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=editor)
            self.stack.add_titled(scroll, key, title)
        self.stack.set_visible_child_name(role)
        switcher = Gtk.StackSwitcher(stack=self.stack, halign=Gtk.Align.CENTER)
        add(body, switcher, self.stack, Gtk.Separator(),
            add(box(gap=10), label("Typed keys last until you quit. CLI sign-ins are managed separately.", "muted", True, True),
                button("", "Cancel", self.close, "plain"), button("", "Apply", self.apply, "primary")))
        self.set_child(body)

    def focus_changed(self, *_):
        if self.is_active() and self.stack.get_visible_child_name() == "translation":
            name = self.editors["translation"].provider.value()
            self.cfg.accounts.refresh(name, force=True)

    def apply(self):
        editor = self.editors["translation"]
        if editor.provider.value() in cli.CLIENTS:
            editor.show_account(self.cfg.accounts, editor.provider.value())
        entries = {}
        for role, editor in self.editors.items():
            p = editor.profile()
            try:
                p.validate()
            except Problem as exc:
                self.stack.set_visible_child_name(role)
                editor.message(str(exc))
                return
            entries[role] = (p, editor.key.get_text().strip())
        first, second = entries.values()
        if first[0].identity == second[0].identity and first[1] and second[1] and first[1] != second[1]:
            self.editors[self.stack.get_visible_child_name()].status.set_text(
                "Both tabs use the same endpoint. Use the same key or leave one blank.")
            return
        for role, (p, key) in entries.items():
            self.cfg.data[role] = p.name
            self.cfg.data[role+"_"+p.name] = asdict(p)
            if key:
                self.cfg.keys[p.identity] = key
            elif not any(other.identity == p.identity and val for other, val in entries.values()):
                self.cfg.keys.pop(p.identity, None)
        self.editors["translation"].save_nickname()
        source = self.parent_window.source
        speech = entries["speech"][0]
        if speech.name == burmese.NAME:
            source.set_selected(source.values.index("my"))
        elif speech.name == "Whisper" and source.value() == "my":
            self.cfg.select_local_language("my")
        self.parent_window.update_profiles()
        self.parent_window.save()
        self.close()
