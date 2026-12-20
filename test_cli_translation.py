"""Test the CLI contracts without using an account, network or meeting audio."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cli_translation as cli
from providers import Provider, Profile, SPEECH, TRANSLATION, Problem


class ClientTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"client"
        self.path.write_text("""#!/usr/bin/python3
import json, sys, os
from pathlib import Path
args = sys.argv[1:]
assert not any("sensitive" in a for a in args)
assert "OPENAI_API_KEY" not in os.environ
assert "COPILOT_ALLOW_ALL" not in os.environ
assert not list(Path.cwd().glob("*.wav"))
prompt = sys.stdin.read()
assert "Spanish" in prompt
assert json.loads(prompt.splitlines()[-1])["speech"] == "sensitive /run $1"
if "exec" in args:
    assert "--sandbox" in args and args[args.index("--sandbox")+1]=="read-only"
    assert "--ephemeral" in args and "--ignore-user-config" in args
    assert "--no-subagents" in args and "shell_tool" in args
    assert args[-1]=="-"
    output=Path(args[args.index("--output-last-message")+1])
    output.write_text("Buenas tardes")
    print("noise on stdout")
else:
    assert "--silent" in args and "--sync-session=off" in args
    assert "--available-tools=report_intent" in args
    assert "--disable-builtin-mcps" in args and "--allow-all" not in args
    assert args[args.index("--model")+1]=="example-2"
    print("Buenas tardes")
""")
        self.path.chmod(0o700)
        values = {"SOFTIVA_CODEX_CLI":str(self.path),"SOFTIVA_COPILOT_CLI":str(self.path),
                  "OPENAI_API_KEY":"example","COPILOT_ALLOW_ALL":"1"}
        env=patch.dict(os.environ,values)
        env.start()
        self.addCleanup(env.stop)

    def test_codex_and_copilot(self):
        for name in cli.CLIENTS:
            with self.subTest(name=name):
                self.assertNotIn(name,SPEECH)
                self.assertIn(name,TRANSLATION)
                profile = Profile.default(name,"translation")
                if name==cli.COPILOT:
                    profile=Profile(name,"","example-2","None")
                self.assertFalse(profile.local)
                adapter=Provider(profile)
                self.assertEqual(adapter.translate(b"private audio","sensitive /run $1","en","es"),
                                 "Buenas tardes")

    def test_client_login(self):
        with patch("cli_translation.shutil.which",return_value="/usr/bin/xdg-terminal-exec"), \
             patch("subprocess.Popen") as launch:
            for name in cli.CLIENTS:
                cli.login(name)
                self.assertEqual(launch.call_args.args[0][-2:],[str(self.path),"login"])

    def test_reject_invalid_options(self):
        with self.assertRaises(Problem):
            Provider(Profile(cli.CODEX,"","--help","None"))
        with self.assertRaises(Problem):
            Provider(Profile(cli.COPILOT,"https://example.com","","None"))
        with patch.dict(os.environ, {"SOFTIVA_COPILOT_CLI":"/path/to/no/file"}):
            with self.assertRaisesRegex(Problem, "Install"):
                Provider(Profile.default(cli.COPILOT,"translation"))

    def test_failure_is_redacted(self):
        adapter=Provider(Profile.default(cli.CODEX,"translation"))
        with patch("subprocess.run",return_value=subprocess.CompletedProcess([],1,b"",b"401 secret-code")):
            with self.assertRaisesRegex(Problem, "Sign in") as error:
                adapter.translate(b"","text","en","es")
            self.assertNotIn("secret-code", str(error.exception))
        with patch("subprocess.run",side_effect=subprocess.TimeoutExpired([],55)):
            with self.assertRaisesRegex(Problem,"timed out"):
                adapter.translate(b"","text","en","es")


if __name__=="__main__":
    unittest.main()
