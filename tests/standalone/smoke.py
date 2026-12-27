"""Exercise the installed package against real local Chromium and the two stores."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from benchmarks.shops.binding_fixture import fixture, storefront
from benchmarks.shops.scenario import paged_fixture
from benchmarks.shops.server import Shops


def run():
    cli = os.environ.get("PAGEREFLEX_CLI", str(Path("runtime/cli.js").resolve()))
    adapters = os.environ.get("PAGEREFLEX_TEST_ADAPTERS", "").split()
    with tempfile.TemporaryDirectory() as temp, Shops(
        paged_fixture(phase="recheck"), hosts={"a": "127.0.0.1", "b": "localhost"}
    ) as shops:
        env = dict(os.environ, PAGEREFLEX_HOME=temp)

        def call(*args, error=None):
            proc = subprocess.run([cli, *args], encoding="utf-8", env=env, cwd=temp,
                                  capture_output=True, timeout=90)
            if error:
                assert proc.returncode and error in proc.stderr and not proc.stdout, proc
                return
            if proc.returncode:
                raise RuntimeError((args, proc.stderr))
            return json.loads(proc.stdout)

        assert call("doctor")["driver"] == "cdp"
        origin = shops.origins["a"]
        for i, driver in enumerate(["cdp", "cdp", *adapters, "cdp"]):
            n = min(i + 1, 3)
            result = call("quote", origin, "--model", f"晴川 R{n}", "--spec", "标准版", "--driver", driver)
            assert result["verified"] and result["offer"]["price"] == 1899 + (n - 1) * 300, result
            assert (result["mode"] == "reused") == (i >= 2), result
            assert len([e for e in shops.events if e["event"] == "quote_requested"]) == i + 1
            print(driver, result["mode"], result["route"], result["offer"]["sku"], flush=True)
        assert call("wiki", origin, "--capability", "public-quote")["pages"]
        assert "晴川" in call("read", origin)["text"]
        result = call("quote", shops.origins["b"], "--model", "星河 T3", "--spec", "256 GB")
        assert result["offer"]["sku"] == "B-T3-256", result
        print("shop B verified", flush=True)

        # A previously learned path opens the wrong panel. Stop without querying
        # the price, then reject the same binding before dispatch on a fresh visit.
        item = fixture(101, "known", True, "swapped_handlers")
        shops.reset(item)
        with storefront("swapped_handlers", item):
            for reason in ("wrong disclosure effect", "blocked binding"):
                call("quote", origin, "--model", item.model, "--spec", item.spec, error=reason)
        assert not any(e["event"] == "quote_requested" for e in shops.events)
        print("contradicted path quarantined", flush=True)


if __name__ == "__main__":
    run()
