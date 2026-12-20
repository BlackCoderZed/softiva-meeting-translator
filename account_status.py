"""Read only the signed-in identity reported by the providers' official clients."""
import hashlib
import json
import os
import select
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

from gi.repository import GLib, GObject
import cli_translation as cli


@dataclass(frozen=True)
class Account:
    state: str
    identity: str = ""
    name: str = ""

    def alias_key(self, provider):
        if self.state != "signed_in" or not self.identity:
            return None
        # The settings file need not store the account email or login.
        return hashlib.sha256((provider+"\0"+self.identity.casefold()).encode()).hexdigest()

    def title(self, alias="", compact=False):
        if self.state != "signed_in":
            return {"checking":"Checking account…", "signed_out":"Signed out",
                    "unavailable":"Can’t check account", "missing":"Client not installed",
                    "api_key":"Using an API key", "other":"Using external credentials"}[self.state]
        name = alias or self.name or self.identity
        if compact and "@" in name[1:]:
            name = name.partition("@")[0] + "@…"
        return "Signed in as " + name if name else "Signed in"


def clean(value):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:180]


def parse_account(provider, data):
    if not isinstance(data, dict):
        return Account("unavailable")
    if provider == cli.COPILOT:
        if data.get("isAuthenticated") is False:
            return Account("signed_out")
        if data.get("isAuthenticated") is not True:
            return Account("unavailable")
        login = clean(data.get("login")).lstrip("@")
        return Account("signed_in", "@"+login if login else "", clean(data.get("displayName")))
    account = data.get("account")
    if account is None and ("account" in data or data.get("requiresOpenaiAuth") is True):
        return Account("signed_out")
    if not isinstance(account, dict):
        return Account("unavailable")
    if account.get("type") == "apiKey":
        return Account("api_key")
    if account.get("type") != "chatgpt":
        return Account("other")
    return Account("signed_in", clean(account.get("email")),
                   clean(account.get("displayName")) or clean(account.get("name")))


def _send(proc, framed, method, number=None, params=None):
    payload = {"jsonrpc":"2.0", "method":method}
    if number is not None:
        payload["id"] = number
    if params is not None:
        payload["params"] = params
    raw = json.dumps(payload).encode()
    if framed:
        raw = f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw
    else:
        raw += b"\n"
    proc.stdin.write(raw)
    proc.stdin.flush()


def _messages(proc, framed, deadline):
    # Copilot SDK uses Content-Length framing. Codex uses newline-delimited JSON.
    data = b""
    while time.monotonic() < deadline:
        remaining = max(0, deadline - time.monotonic())
        if not select.select([proc.stdout], [], [], remaining)[0]:
            break
        chunk = os.read(proc.stdout.fileno(), 65536)
        if not chunk:
            break
        data += chunk
        if len(data) > 1024*1024:
            raise ValueError("Oversized status message")
        while data:
            if framed:
                header, sep, body = data.partition(b"\r\n\r\n")
                if not sep:
                    break
                fields = dict(line.split(b":",1) for line in header.lower().splitlines())
                n = int(fields[b"content-length"])
                if n <= 0 or n > 1024*1024:
                    raise ValueError("Invalid status message length")
                if len(body)<n:
                    break
                raw, data = body[:n], body[n:]
            else:
                if b"\n" not in data:
                    break
                raw, data = data.split(b"\n",1)
            if raw.strip():
                yield json.loads(raw)


def lookup(provider):
    """No prompts, model launches, raw credential reads or transcript uploads."""
    try:
        client = cli.executable(provider)
    except cli.Problem:
        return Account("missing")
    gh = provider == cli.COPILOT
    args = ([client, "--headless", "--stdio", "--no-auto-update", "--log-level=none",
             "--disable-client-telemetry", "--disable-builtin-mcps"] if gh else
            [client, "app-server", "--listen", "stdio://"])
    try:
        with tempfile.TemporaryDirectory(prefix="softiva-account-") as tmp:
            with subprocess.Popen(args, cwd=tmp, env=cli.cli_env(provider),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as proc:
                try:
                    if gh:
                        _send(proc, True, "auth.getStatus", 2, {})
                    else:
                        _send(proc, False, "initialize", 1,
                              {"clientInfo":{"name":"softiva", "version":"1.0"}})
                    for msg in _messages(proc, gh, time.monotonic()+10):
                        if not isinstance(msg,dict) or "method" in msg:
                            continue
                        if msg.get("id")==1 and not gh:
                            if "error" in msg:
                                break
                            _send(proc, False, "initialized")
                            _send(proc, False, "account/read", 2, {"refreshToken":False})
                        elif msg.get("id")==2:
                            return parse_account(provider, msg.get("result"))
                finally:
                    proc.stdin.close()
                    try:
                        proc.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        proc.terminate()
                        try:
                            proc.wait(timeout=.7)
                        except subprocess.TimeoutExpired:
                            proc.kill()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return Account("unavailable")


class Accounts(GObject.Object):
    """Share account state between the main window and the provider editor."""
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    def __init__(self):
        super().__init__()
        self.results = {}
        self.checked_at = {}
        self.busy = set()
        self.pending = {}

    def get(self, provider):
        return self.results.get(provider, Account("checking"))

    def refresh(self, provider, force=False):
        if provider not in cli.CLIENTS or provider in self.busy:
            return
        if not force and time.monotonic()-self.checked_at.get(provider, -100)<12:
            return
        self.busy.add(provider)
        self.emit("changed", provider)
        def check():
            try:
                result = lookup(provider)
            except Exception:
                result = Account("unavailable")
            GLib.idle_add(self._done, provider, result)
        threading.Thread(target=check, daemon=True).start()

    def _done(self, provider, result):
        self.busy.discard(provider)
        self.checked_at[provider] = time.monotonic()
        self.results[provider] = result
        if provider in self.pending:
            before, deadline = self.pending[provider]
            if (result.state=="signed_in" and result!=before) or time.monotonic()>=deadline:
                self.pending.pop(provider)
        self.emit("changed", provider)

    def after_login(self, provider):
        if provider not in self.pending:
            GLib.timeout_add_seconds(4, self._poll, provider)
        self.pending[provider] = self.get(provider), time.monotonic()+120
        self.emit("changed", provider)

    def _poll(self, provider):
        if provider not in self.pending:
            return False
        self.refresh(provider, force=True)
        return True
