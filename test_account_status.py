"""Provider status regression tests. No sign-ins, real credentials or network."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import account_status as status
from cli_translation import CODEX, COPILOT
from controls import Config


class AccountTests(unittest.TestCase):
    def test_github_login(self):
        value = status.parse_account(COPILOT, {"isAuthenticated":True,"login":"sample",
                                              "statusMessage":"do not display"})
        self.assertEqual(value.title(),"Signed in as @sample")
        self.assertEqual(value.title("My name"),"Signed in as My name")
        for item in ({"isAuthenticated":False, "login":"old"}, {}, None):
            value = status.parse_account(COPILOT,item)
            self.assertFalse(value.identity)
            self.assertNotIn("Signed in",value.title())

    def test_codex_identity(self):
        value = status.parse_account(CODEX, {"account":{"type":"chatgpt","email":"me@example.org",
                                                      "workspaceName":"Shared workspace"}})
        self.assertEqual(value.title(),"Signed in as me@example.org")
        self.assertEqual(value.title(compact=True),"Signed in as me@…")
        named = status.parse_account(CODEX, {"account":{"type":"chatgpt","displayName":"My Name"}})
        self.assertEqual(named.title(), "Signed in as My Name")
        self.assertEqual(status.parse_account(CODEX, {"account":None}).state,"signed_out")
        self.assertEqual(status.parse_account(CODEX, {"requiresOpenaiAuth":True}).state,"signed_out")
        self.assertEqual(status.parse_account(CODEX, {"account":{"type":"apiKey"}}).state,"api_key")
        self.assertEqual(status.parse_account(CODEX, {}).state,"unavailable")

    def test_separate_names_without_storing_identity(self):
        a=status.Account("signed_in","@sample")
        with tempfile.TemporaryDirectory() as tmp, patch("controls.CONFIG", Path(tmp)/"prefs.json"):
            cfg=Config()
            cfg.accounts._done(COPILOT,a)
            cfg.data["display_names"]={a.alias_key(COPILOT):"Preferred name"}
            cfg.save()
            cfg=Config()
            cfg.accounts._done(COPILOT,a)
            self.assertEqual(cfg.nickname(COPILOT),"Preferred name")
            self.assertNotIn("@sample",json.dumps(cfg.data))
            cfg.accounts._done(CODEX,a)
            self.assertEqual(cfg.nickname(CODEX),"")
            for other in (status.Account("signed_in","@new"), status.Account("signed_out")):
                cfg.accounts._done(COPILOT,other)
                self.assertEqual(cfg.nickname(COPILOT),"")

    def test_post_login_poll_and_delayed_other_provider(self):
        accounts=status.Accounts()
        with patch("account_status.GLib.timeout_add_seconds") as timer:
            accounts._done(CODEX,status.Account("signed_out"))
            accounts.after_login(CODEX)
            timer.assert_called_once()
            accounts._done(COPILOT,status.Account("signed_in","@account"))
            self.assertIn(CODEX,accounts.pending)
            accounts._done(CODEX,status.Account("signed_in","new@example.org"))
            self.assertFalse(accounts._poll(CODEX))
            self.assertEqual(accounts.get(COPILOT).identity,"@account")

    def test_client_protocols(self):
        for framed in (True,False):
            with self.subTest(framed=framed):
                a,b=os.pipe()
                with os.fdopen(a,"rb") as reader, os.fdopen(b,"wb") as writer:
                    proc=SimpleNamespace(stdout=reader,stdin=writer)
                    status._send(proc,framed,"first",1,{"name":"ဦး"})
                    status._send(proc,framed,"second",2,{})
                    writer.close()
                    msgs=list(status._messages(proc,framed,time.monotonic()+2))
                    self.assertEqual([i["id"] for i in msgs],[1,2])
                    self.assertEqual(msgs[0]["params"],{"name":"ဦး"})

    def test_client_error_is_not_exposed(self):
        with patch("cli_translation.executable",return_value="codex"), \
             patch("subprocess.Popen",side_effect=OSError("private account details")):
            self.assertEqual(status.lookup(CODEX).title(),"Can’t check account")


if __name__ == "__main__":
    unittest.main()
