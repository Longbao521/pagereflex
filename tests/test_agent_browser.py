"""Exercise the v0.45.1 CLI wire format without a running Chrome or daemon."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from benchmarks.shops.agent_browser import AgentBrowser
from pagereflex.ax import BrowserError


def reply(data=None):
    return subprocess.CompletedProcess([], 0, json.dumps(dict(success=True, data=data)), "")


class AgentBrowserTests(unittest.TestCase):
    def setUp(self):
        mock = patch("benchmarks.shops.agent_browser.subprocess.run", return_value=reply())
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def test_commands_and_ref_order_preserve_ambiguity(self):
        self.run.side_effect = [
            reply(), reply(), reply(dict(refs={
                "e21": dict(role="button", name="搜索"),
                "e2": dict(role="searchbox", name="搜索商品"),
                "e4": dict(role="heading", name="结果"),
                "e7": dict(role="button", name="搜索"),
                "e8": dict(role="link", name="晴川 R2"),
            })), reply(), reply(), reply(dict(result={"status": True})), reply()
        ]
        with AgentBrowser(9222) as driver:
            driver.open("http://shop-a.test:1234/")
            self.assertEqual(driver.snapshot(), [
                dict(ref="e2", role="searchbox", name="搜索商品"),
                dict(ref="e7", role="button", name="搜索"),
                dict(ref="e8", role="link", name="晴川 R2"),
                dict(ref="e21", role="button", name="搜索"),
            ])
            driver.act("e2", "晴川 R2")
            driver.act("e7")
            self.assertEqual(driver.js("({status:true})"), {"status": True})
        calls = self.run.call_args_list
        self.assertEqual([c.args[0][4:] for c in calls], [
            ["connect", "9222"], ["open", "http://shop-a.test:1234/"], ["snapshot", "-i"],
            ["fill", "@e2", "晴川 R2"], ["click", "@e7"], ["eval", "--stdin"], ["close"]
        ])
        self.assertEqual(calls[5].kwargs["input"], "({status:true})")
        self.assertEqual(len({c.args[0][2] for c in calls}), 1)
        for c in calls:
            self.assertFalse(c.kwargs.get("shell"))
            self.assertEqual(c.args[0][:2], ["agent-browser", "--session"])
            self.assertEqual(c.args[0][3], "--json")

    def test_config_and_environment_do_not_follow_host_or_neighbor(self):
        with patch.dict(os.environ, dict(HTTPS_PROXY="secret", OPENAI_API_KEY="secret",
                                         AGENT_BROWSER_CDP="secret")):
            with AgentBrowser(9000), AgentBrowser(9001):
                first, second = self.run.call_args_list
                self.assertNotEqual(first.args[0][2], second.args[0][2])
                homes = []
                for c in (first, second):
                    env = c.kwargs["env"]
                    self.assertNotIn("secret", env.values())
                    home = Path(env["HOME"])
                    homes.append(home)
                    self.assertEqual(env["HOME"], env["AGENT_BROWSER_SOCKET_DIR"])
                    self.assertEqual(Path(env["AGENT_BROWSER_CONFIG"]).read_text(), "{}")
                self.assertNotEqual(*homes)
            self.assertFalse(any(home.exists() for home in homes))

    def test_driver_errors_never_include_page_data_or_arguments(self):
        failures = [
            subprocess.CompletedProcess([], 1, "secret", "secret"),
            subprocess.CompletedProcess([], 0, '{"success":false,"error":"secret"}', ""),
            subprocess.CompletedProcess([], 0, "secret", ""),
            reply(dict(unserializable="secret", result=None)),
            subprocess.TimeoutExpired(["secret"], timeout=15),
            OSError("secret"),
        ]
        for failure in failures:
            self.run.side_effect = [reply(), failure, reply()]
            with self.subTest(failure=failure), self.assertRaises(BrowserError) as ctx:
                with AgentBrowser(9222) as driver:
                    driver.js("secret")
            self.assertIn("eval", str(ctx.exception))
            self.assertNotIn("secret", str(ctx.exception))
            self.assertEqual(self.run.call_args.args[0][-1], "close")

    def test_attach_failure_also_closes_and_removes_directory(self):
        self.run.side_effect = [subprocess.TimeoutExpired([], timeout=15), OSError()]
        with self.assertRaisesRegex(BrowserError, "connect timed out"):
            with AgentBrowser(9000):
                self.fail()
        self.assertEqual(self.run.call_args.args[0][-1], "close")
        self.assertFalse(Path(self.run.call_args.kwargs["cwd"]).exists())

    def test_ref_or_flag_injection_and_bad_snapshot_fail_closed(self):
        with AgentBrowser(9222) as driver:
            for ref in ("@e1", "e1 foo", "button", "--session", "e1\n"):
                with self.assertRaises(BrowserError):
                    driver.act(ref)
            with self.assertRaises(BrowserError):
                driver.act("e1", "--headed")
            self.assertEqual(self.run.call_count, 1)
            for data in ({}, {"refs": []}, {"refs": {"foo": {}}}, {"refs": {"e2": {}}}):
                self.run.return_value = reply(data)
                with self.assertRaises(BrowserError):
                    driver.snapshot()
        with self.assertRaises(BrowserError):
            driver.snapshot()
