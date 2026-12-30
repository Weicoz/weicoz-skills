"""Opt-in isolated browser regression. Requires a preinstalled playwright-cli."""
import json
from pathlib import Path
import subprocess
import tempfile
import uuid


def run():
    base = Path(__file__).resolve().parent
    html = (base / "sample.html").read_text(encoding="utf-8")
    code = (base / "browser.js").read_text(encoding="utf-8").replace("__EXAMPLE__", json.dumps(html))
    with tempfile.TemporaryDirectory() as directory:
        def cli(*args):
            return subprocess.check_output(
                ["playwright-cli", "-s=" + session, "--raw", *args],
                text=True, cwd=directory, timeout=100)

        session = "ui-" + uuid.uuid4().hex[:10]
        cli("open", "about:blank")
        try:
            raw = cli("run-code", code)
            if not raw.lstrip().startswith("["):
                raise ValueError(raw[:600])
            rows = json.loads(raw)
            if len(rows) != 20 or sum(bool(r.get("caught")) for r in rows) != 18:
                raise ValueError("缺正反例")
            return rows
        finally:
            cli("close")


if __name__ == "__main__":
    try:
        print(json.dumps(run(), ensure_ascii=False))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit("隔离页面检查失败，请核对本地 playwright-cli 和失败项 " + str(error)[:650])
