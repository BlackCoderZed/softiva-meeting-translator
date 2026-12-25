#!/usr/bin/python3
"""softiva-meeting-translator — live meeting captions and recording for GTK 4."""
import collections
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gtk, GLib, Gdk, Gio, Graphene, Pango
import cli_translation as cli
import burmese
from controls import Choice, Config, Settings, add, box, button, icon, label
from providers import ROOT, LANGS, RATE, Problem
from recorder import devices, Session, timestamp

SAVE = Path(os.environ.get("SOFTIVA_RECORDINGS") or Path.home()/"Meetings"/"Softiva")


def illustration(name, size):
    image = Gtk.Image.new_from_file(str(ROOT/name))
    image.set_pixel_size(size)
    return image


def line(name, title, control):
    return add(box(gap=9), icon(name), label(title, "field", True), control)


def toggle(description, active):
    w = Gtk.Switch(active=active, valign=Gtk.Align.CENTER, tooltip_text=description)
    w.update_property([Gtk.AccessibleProperty.LABEL], [description])
    return w


class Waveform(Gtk.Widget):
    def __init__(self, levels):
        super().__init__(hexpand=True, height_request=44)
        self.levels = levels
        self.on = Gdk.RGBA()
        self.on.parse("#a69aff")
        self.off = Gdk.RGBA()
        self.off.parse("#555779")

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        bars = max(1, min(160, width//6))
        for i, level in enumerate(list(self.levels)[-bars:]):
            x = round((i+.5)*width/bars)
            h = round(1.5+level*(height*.42))
            rect = Graphene.Rect().init(x-1, height//2-h, 3, h*2)
            snapshot.append_color(self.on if level>.01 else self.off, rect)


@dataclass
class CaptionRow:
    at: str
    original: str
    widget: Gtk.Box
    translation: str = ""


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="softiva-meeting-translator", default_width=1010, default_height=730)
        self.add_css_class("softiva")
        self.cfg = Config()
        self.state, self.session, self.float = "ready", None, None
        self.last_path = None
        self.lines = []
        self.latest_translation = 0
        self.levels = collections.deque([0.0]*160, maxlen=160)
        self.header()
        self.warning = label("", "warning", True, True)
        self.banner = add(box(gap=10, css="notice"), self.warning,
                          button("window-close", "", lambda: self.banner.hide(), "small", "Dismiss"))
        self.banner.hide()
        panel = add(box(gap=18), self.sidebar(), self.transcript())
        panel.set_vexpand(True)
        self.set_child(add(box(True, 16, "body"), self.banner, panel, self.transport()))
        self.refresh()
        self.source.connect("notify::selected", self.spoken_changed)
        self.update_profiles()
        self.sync()
        self.connect("close-request", self.closing)
        self.cfg.accounts.connect("changed", self.account_changed)
        self.connect("notify::is-active", self.focus_changed)
        GLib.timeout_add(100, self.tick)

    def header(self):
        bar = Gtk.HeaderBar(show_title_buttons=True)
        bar.add_css_class("header")
        bar.set_title_widget(box())
        self.title_entry = Gtk.Entry(placeholder_text="Untitled meeting", width_chars=16,
                                     max_length=100, tooltip_text="Meeting title")
        self.title_entry.add_css_class("title-entry")
        bar.pack_start(add(box(gap=10), illustration("logo.svg", 33), label("softiva-meeting-translator", "brand"),
                           Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), self.title_entry))
        self.privacy = label("", "pill")
        self.privacy.set_valign(Gtk.Align.CENTER)
        self.settings = button("preferences-system", "AI settings", self.open_settings)
        bar.pack_end(add(box(gap=8), self.privacy, button("folder", "Recordings", self.library),
                         self.settings))
        self.set_titlebar(bar)

    def sidebar(self):
        self.output = Choice([])
        self.mic = Choice([])
        self.refresh_button = button("view-refresh", "", self.refresh, "small", "Refresh audio devices")
        self.source = Choice({"auto": "Auto-detect", **LANGS}, self.cfg.data.get("source"), True)
        self.target = Choice(LANGS, self.cfg.data.get("target","en"), True)
        self.translation = toggle("Translate new captions", self.cfg.data.get("enabled", True))
        self.mic_on = toggle("Record microphone independently of the meeting app", False)
        self.mic.set_sensitive(False)
        self.mic_on.connect("notify::active", self.mic_changed)
        self.translation.connect("notify::active", self.translation_changed)
        self.target.connect("notify::selected", self.change_target)
        self.speech_info = label("", "tiny", wrap=True)
        self.trans_info = label("", "tiny", wrap=True)
        self.identity = label("", "account-summary", True)
        self.identity.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.identity.set_max_width_chars(24)
        self.account_link = Gtk.Button(child=add(box(gap=7), icon("avatar-default", 15), self.identity))
        self.account_link.add_css_class("account-link")
        self.account_link.set_tooltip_text("Manage translation account")
        self.account_link.connect("clicked", lambda *_: Settings(self, "translation").present())
        self.mic_hint = label("Only speaker audio will be recorded.", "tiny", wrap=True)
        self.audio_controls = add(box(True, 7),
            add(box(), label("AUDIO SOURCES", "eyebrow", True), self.refresh_button),
            add(box(gap=9), icon("audio-speakers"), label("Meeting audio", "field")),
            self.output, line("audio-input-microphone", "Microphone", self.mic_on),
            self.mic, self.mic_hint)
        self.language_controls = add(box(True, 7), label("LANGUAGES", "eyebrow"),
            label("Spoken language", "field"), self.source, self.speech_info,
            line("media-view-subtitles", "Translation", self.translation), self.target, self.trans_info, self.account_link)
        side = add(box(True, 12, "inset"), self.audio_controls, Gtk.Separator(), self.language_controls)
        side.add_css_class("card")
        wrapper = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                    child=side, min_content_width=291)
        wrapper.set_hexpand(False)
        self.output.connect("notify::selected", self.mic_changed)
        return wrapper

    def transcript(self):
        self.copy_btn = button("edit-copy", "", self.copy_text, "small", "Copy transcript")
        self.pop_btn = button("view-dual", "", self.pop_out, "small", "Open a compact caption window")
        self.copy_btn.set_sensitive(False)
        self.heading = label("Live transcript", "heading", True)
        top = add(box(gap=5, css="panelhead"), self.heading, self.copy_btn, self.pop_btn)
        self.content = box(True, 15, "feed")
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         child=self.content, vexpand=True, hexpand=True)
        self.adjust = self.scroll.get_vadjustment()
        self.follow = True
        self.adjust.connect("value-changed", self.track_position)
        self.adjust.connect("changed", self.scroll_bottom)
        self.empty_title = label("Ready to listen", "empty")
        self.empty_note = label("Start recording to see live captions here.", "muted", wrap=True)
        self.empty_note.set_justify(Gtk.Justification.CENTER)
        empty = add(box(True, 9), Gtk.Picture.new_for_filename(str(ROOT/"ready.svg")),
                    self.empty_title, self.empty_note)
        for child in empty:
            child.set_halign(Gtk.Align.CENTER)
        empty.set_halign(Gtk.Align.CENTER)
        empty.set_valign(Gtk.Align.CENTER)
        self.stack = Gtk.Stack(vexpand=True, hexpand=True)
        self.stack.add_named(empty, "empty")
        self.stack.add_named(self.scroll, "captions")
        self.stack.set_visible_child_name("empty")
        self.info = label("Get permission from everyone before recording.", "muted", True, True)
        self.open_btn = button("folder-open","Open files",self.open_last,"soft")
        self.open_btn.hide()
        bottom = add(box(gap=9, css="foot"), icon("security-high"), self.info, self.open_btn)
        return add(box(True, 0, "card"), top, Gtk.Separator(), self.stack, Gtk.Separator(), bottom)

    def transport(self):
        self.clock = label("00:00:00", "clock")
        self.status = label("Ready", "status")
        self.wave = Waveform(self.levels)
        self.start_btn = button("media-record", "Start recording", self.start, "start")
        self.pause_btn = button("media-playback-pause", "Pause", self.pause, "pause")
        self.resume_btn = button("media-playback-start", "Resume", self.resume, "pause")
        self.stop_btn = button("media-playback-stop", "Stop", self.stop, "stop")
        self.cancel_btn = button("", "Skip pending captions", self.cancel_pending, "pause")
        return add(box(gap=16, css="console"), add(box(True, 1), self.clock, self.status), self.wave,
                   self.start_btn, self.pause_btn, self.resume_btn, self.stop_btn, self.cancel_btn)

    def refresh(self):
        try:
            outputs, mics = devices()
        except Problem as exc:
            self.warn(str(exc))
            outputs, mics = {}, {}
        self.output.set_values({**outputs, "": "Off  ·  microphone only"},
                               self.output.value() if self.output.value() is not None else self.cfg.data.get("output"))
        self.mic.set_values(mics or {"": "No microphone available"},
                            self.mic.value() or self.cfg.data.get("mic"))
        self.mic_on.set_sensitive(bool(mics))
        if not mics:
            self.mic_on.set_active(False)
        if not outputs:
            self.warn("No speaker monitor found. Check PipeWire or PulseAudio, then refresh audio devices.")
        self.mic_changed()

    def mic_changed(self, *_):
        on = self.mic_on.get_active()
        self.mic.set_sensitive(on)
        self.mic_hint.set_text("Captures even when muted in your meeting app." if on else
                               ("Only speaker audio will be recorded." if self.output.value() else
                                "Turn on the microphone to record."))
        self.mic_hint.set_css_classes(["warning" if on else "tiny"])

    def spoken_changed(self, *_):
        self.cfg.select_local_language(self.source.value())
        self.update_speech_label()
        self.update_privacy()

    def update_speech_label(self):
        p = self.cfg.profile("speech")
        if p.name == burmese.NAME:
            note = "Burmese ASR  ·  On device"
        elif p.name == "Whisper" and not p.model:
            note = "Whisper Base  ·  On device"
        else:
            note = p.name + "  ·  " + Path(p.model).name
        self.speech_info.set_text(note)

    def focus_changed(self, *_):
        if self.is_active():
            provider = self.cfg.profile("translation").name
            self.cfg.accounts.refresh(provider, force=provider in self.cfg.accounts.pending)

    def account_changed(self, accounts, name):
        if name != self.cfg.profile("translation").name:
            return
        self.account_link.set_visible(name in cli.CLIENTS)
        if name not in cli.CLIENTS:
            self.identity.set_text("")
            return
        account = accounts.get(name)
        self.identity.set_text(account.title(self.cfg.nickname(name), compact=True))
        if account.state == "signed_in":
            self.account_link.add_css_class("connected")
        else:
            self.account_link.remove_css_class("connected")

    def update_profiles(self):
        t = self.cfg.profile("translation")
        self.update_speech_label()
        self.account_changed(self.cfg.accounts, t.name)
        self.cfg.accounts.refresh(t.name)
        self.trans_info.set_text("Whisper  ·  English only" if t.name=="Whisper" else
                                 t.name+"  ·  "+(t.model or "CLI default"))
        if t.name=="Whisper":
            self.target.set_values({"en":"English"})
            self.target.set_tooltip_text("Choose a chat provider in AI settings for more languages.")
        else:
            self.target.set_values(LANGS, self.cfg.data.get("target", "en"))
            self.target.set_tooltip_text("Language for translated captions")
        self.update_privacy()

    def update_privacy(self):
        enabled = self.translation.get_active()
        self.target.set_sensitive(enabled and self.state != "finishing")
        self.trans_info.set_sensitive(enabled)
        parts, remote = [], False
        for role in ("speech", "translation"):
            if role == "translation" and not enabled:
                continue
            p = self.cfg.profile(role)
            if p.name in ("Whisper", burmese.NAME):
                continue
            route = "Audio" if role=="speech" else "Text"
            destination = p.name if p.name in cli.CLIENTS else p.url
            parts.append(f"{route} → {destination}")
            remote |= not p.local
        self.privacy.set_text("Remote AI" if remote else "Local server" if parts else "On device")
        self.privacy.set_css_classes(["pill", "remote"] if remote else ["pill"])
        self.privacy.set_tooltip_text("\n".join(parts) or "All processing stays on this computer.")
        if self.state in ("ready","recording","paused"):
            note = "  •  ".join(parts)
            if self.state == "ready":
                note = (note + "\n" if note else "") + "Get permission from everyone before recording."
            self.info.set_text(note or "Saving audio and captions on this computer.")

    def change_target(self, *_):
        if self.target.value() and self.cfg.profile("translation").name!="Whisper":
            self.cfg.data["target"] = self.target.value()
        if self.translation.get_active():
            self.translation_changed()

    def translation_changed(self, *_):
        self.update_privacy()
        self.latest_translation = 0
        if self.session and self.state in ("recording","paused"):
            try:
                if self.translation.get_active():
                    self.session.set_translation(self.cfg.provider("translation"), self.target.value())
                else:
                    self.session.set_translation()
            except Problem as exc:
                self.warn(str(exc))
                self.translation.set_active(False)
        self.cfg.data["enabled"] = self.translation.get_active()

    def open_settings(self):
        Settings(self).present()

    def save(self):
        self.cfg.data.update(enabled=self.translation.get_active(), source=self.source.value(),
                             output=self.output.value(), mic=self.mic.value())
        try:
            self.cfg.save()
        except OSError:
            self.warn("Couldn't save preferences. Current settings remain active.")

    def start(self, synthetic=False):
        self.banner.hide()
        sources = [self.output.value()]
        if self.mic_on.get_active():
            sources.append(self.mic.value())
        self.inputs = [v for v in sources if v]
        if synthetic:
            self.inputs = ["test"]
        if not self.inputs:
            self.warn("Select a meeting output or turn on your microphone.")
            return
        try:
            speech = self.cfg.provider("speech")
            translator = self.cfg.provider("translation") if self.translation.get_active() else None
            title = self.title_entry.get_text().strip() or "Untitled meeting"
            self.save()
            self.session = Session(SAVE, title, speech, self.source.value(),
                                   lambda *args: GLib.idle_add(self.receive, *args))
            if translator:
                self.session.set_translation(translator, self.target.value())
            self.session.resume(self.inputs, synthetic)
        except (Problem, OSError, GLib.Error) as exc:
            self.warn(str(exc))
            if self.session:
                self.stop()
            return
        while self.content.get_first_child():
            self.content.remove(self.content.get_first_child())
        self.lines.clear()
        self.latest_translation = 0
        self.follow = True
        self.copy_btn.set_sensitive(False)
        self.stack.set_visible_child_name("empty")
        self.open_btn.hide()
        self.last_path = None
        self.state = "recording"
        self.heading.set_text("Live transcript")
        self.sync()

    def pause(self):
        self.session.pause()
        self.state = "paused"
        self.sync()

    def resume(self):
        try:
            self.session.resume(self.inputs)
            self.state = "recording"
            self.sync()
        except (Problem, GLib.Error) as exc:
            self.warn(str(exc))
            self.stop()

    def stop(self):
        self.state = "finishing"
        try:
            self.session.stop()
        except OSError:
            self.warn("Recording could not be finalized. Check free disk space.")
        self.sync()

    def cancel_pending(self):
        self.session.cancel.set()
        self.cancel_btn.set_sensitive(False)
        self.status.set_text("Finishing current clip…")

    def sync(self):
        idle = self.state == "ready"
        active = self.state in ("recording","paused")
        for w in (self.title_entry, self.audio_controls, self.settings, self.source):
            w.set_sensitive(idle)
        self.account_link.set_sensitive(idle)
        self.translation.set_sensitive(self.state != "finishing")
        self.start_btn.set_visible(idle)
        self.stop_btn.set_visible(active)
        self.pause_btn.set_visible(self.state=="recording")
        self.resume_btn.set_visible(self.state=="paused")
        self.cancel_btn.set_visible(self.state=="finishing")
        self.cancel_btn.set_sensitive(True)
        self.status.set_css_classes(["status","live"] if self.state=="recording" else ["status"])
        self.status.set_text({"ready": "Saved" if self.last_path else "Ready", "recording":"Recording",
                              "paused":"Paused", "finishing":"Finishing captions…"}[self.state])
        if not idle:
            self.empty_title.set_text({"recording":"Listening…", "paused":"Paused",
                                       "finishing":"Finishing captions…"}[self.state])
            self.empty_note.set_text("Captions appear after a few seconds of speech.")
        self.update_privacy()
        if self.last_path and idle:
            self.info.set_text("Recording saved on this computer.")
        self.update_float()

    def tick(self):
        s = self.session
        if s:
            self.clock.set_text(timestamp(s.frames/RATE))
            if self.state=="recording":
                try:
                    s.check_audio()
                except Problem as exc:
                    self.warn(str(exc))
                    self.stop()
                if self.state=="recording":
                    n = s.queued
                    self.status.set_text("Recording" if n<2 else f"Recording  ·  {n} clips queued")
        if s or any(self.levels):
            self.levels.append(s.level if s else 0)
            self.wave.queue_draw()
        return True

    def receive(self, event, payload):
        if event == "fallback":
            self.speech_info.set_text(payload+"  ·  On device")
            self.warn(f"The local server rejected audio (415). Retrying on {payload} for this meeting. "
                      "Use LM Studio on the Translation tab.")
        elif event == "warning":
            self.warn(payload)
        elif event == "finished":
            self.clock.set_text(timestamp(self.session.frames/RATE))
            self.last_path = payload
            self.session = None
            self.state = "ready"
            self.update_speech_label()
            self.open_btn.show()
            self.heading.set_text("Transcript")
            self.empty_title.set_text("Recording saved")
            self.empty_note.set_text("No captions were generated.")
            self.sync()
        elif event == "original":
            at, text = payload
            if self.lines:
                self.content.append(Gtk.Separator())
            row = add(box(True,5), label(at, "stamp"), label(text, "original", wrap=True))
            row.get_last_child().set_selectable(True)
            self.lines.append(CaptionRow(at, text, row))
            self.content.append(row)
            self.stack.set_visible_child_name("captions")
            self.copy_btn.set_sensitive(True)
            self.update_float()
        elif event == "translation":
            number, text = payload
            line = self.lines[number - 1]
            line.translation = text
            translated = label(text, "translated", wrap=True)
            translated.set_selectable(True)
            line.widget.append(translated)
            self.latest_translation = max(self.latest_translation, number)
            self.update_float()

    def track_position(self, adj):
        self.follow = adj.get_upper() - adj.get_value() - adj.get_page_size() < 42

    def scroll_bottom(self, adj):
        if self.follow:
            adj.set_value(max(0, adj.get_upper()-adj.get_page_size()))

    def pop_out(self):
        if not self.float:
            self.float = Gtk.Window(title="softiva-meeting-translator captions", transient_for=self, default_width=580,
                                    default_height=160, hide_on_close=True)
            self.float.add_css_class("softiva")
            self.original = label("", "original floating",wrap=True)
            self.translated = label("", "translated floating",wrap=True)
            self.float.set_child(add(box(True, 9, "inset"),self.original,self.translated))
        self.update_float()
        self.float.present()

    def update_float(self):
        if self.float:
            original = self.lines[-1].original if self.lines else self.empty_title.get_text()
            translated = self.lines[-1].translation if self.lines else ""
            # A slower translation may arrive after the next original. Keep it
            # readable with its own timestamp instead of pairing unrelated text.
            if self.latest_translation and self.latest_translation < len(self.lines) and self.session:
                previous = self.lines[self.latest_translation - 1]
                original = f"[{self.lines[-1].at}] {original}"
                translated = f"[{previous.at}] {previous.translation}"
            self.original.set_text(original)
            self.translated.set_text(translated)
            self.translated.set_visible(bool(translated))

    def copy_text(self):
        self.get_clipboard().set("\n\n".join(
            f"[{line.at}] {line.original}\n{line.translation}".rstrip() for line in self.lines))
        self.copy_btn.set_child(icon("object-select"))
        GLib.timeout_add(1500, lambda: self.copy_btn.set_child(icon("edit-copy")))

    def library(self):
        try:
            SAVE.mkdir(mode=0o700, exist_ok=True, parents=True)
            Gio.AppInfo.launch_default_for_uri(SAVE.resolve().as_uri(), None)
        except (OSError, GLib.Error) as exc:
            self.warn(str(exc))

    def open_last(self):
        try:
            Gio.AppInfo.launch_default_for_uri(self.last_path.resolve().as_uri(), None)
        except GLib.Error as exc:
            self.warn(str(exc))

    def warn(self, message):
        self.warning.set_text(message)
        self.banner.show()

    def closing(self, *_):
        if self.session:
            if self.state != "finishing":
                self.stop()
            self.warn("Recording stopped. Wait for captions to finish before closing.")
            return True
        self.save()
        if self.float:
            self.float.destroy()
        return False


def theme():
    provider = Gtk.CssProvider()
    provider.load_from_path(str(ROOT/"style.css"))
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_USER + 10)


def activate(app):
    Gtk.Window.set_default_icon_name("io.softiva.MeetingTranslator")
    if not app.get_active_window():
        theme()
        Window(app).present()
    else:
        app.get_active_window().present()


if __name__ == "__main__":
    GLib.set_application_name("softiva-meeting-translator")
    GLib.set_prgname("io.softiva.MeetingTranslator")
    os.umask(0o077)
    app = Gtk.Application(application_id="io.softiva.MeetingTranslator")
    app.connect("activate", activate)
    sys.exit(app.run(sys.argv))
