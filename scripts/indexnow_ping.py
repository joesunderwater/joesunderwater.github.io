#!/usr/bin/env python3
"""Notify IndexNow of page URLs changed in the latest git commit.

Fails softly: print a warning and exit 1 on errors so publish.sh can
continue after a successful push. Exit 0 if there is nothing to send
or the request is accepted.
"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
# api.indexnow.org fans out to participating engines; Bing is also tried directly, and Yandex
# (which accepts our key) is notified separately so one 403 does not hide the others.
ENDPOINTS = [
    "https://api.indexnow.org/indexnow",
    "https://www.bing.com/indexnow",
    "https://yandex.com/indexnow",
]


def load_config() -> dict:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    cfg["base_url"] = (cfg.get("base_url") or "").rstrip("/")
    cfg["base_path"] = (cfg.get("base_path") or "").rstrip("/")
    return cfg


def changed_files() -> list[str]:
    try:
        out = subprocess.check_output(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"],
            cwd=ROOT,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        print(f"IndexNow: could not list changed files ({exc})", file=sys.stderr)
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def file_to_url(cfg: dict, rel: str) -> str | None:
    """Map a repo path under docs/ to its public URL."""
    path = rel.replace("\\", "/")
    prefix = (cfg.get("output_dir") or "docs").rstrip("/") + "/"
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix):]
    if rest.endswith(".txt") and rest[:-4] == (cfg.get("indexnow_key") or ""):
        return None
    if rest in {".nojekyll", "CNAME", "robots.txt", "favicon.svg"}:
        return None
    if rest.endswith(".xml"):
        return f"{cfg['base_url']}{cfg['base_path']}/{rest}"
    if rest.endswith("/index.html"):
        rest = rest[: -len("index.html")]
    elif rest == "index.html":
        rest = ""
    elif rest.endswith(".html"):
        rest = rest[: -len(".html")] + "/"
    else:
        # Images, CSS, icons: skip. IndexNow is for pages.
        return None
    if rest and not rest.startswith("/"):
        rest = "/" + rest
    if rest and not rest.endswith("/"):
        rest += "/"
    if not rest:
        rest = "/"
    return f"{cfg['base_url']}{cfg['base_path']}{rest}"


def main() -> int:
    cfg = load_config()
    key = (cfg.get("indexnow_key") or "").strip()
    if not key:
        print("IndexNow: no indexnow_key in config.json; skipping.")
        return 0
    if not cfg.get("base_url"):
        print("IndexNow: no base_url in config.json; skipping.")
        return 0

    urls = []
    seen = set()
    for rel in changed_files():
        url = file_to_url(cfg, rel)
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    if not urls:
        print("IndexNow: no page URLs changed; skipping.")
        return 0

    host = cfg["base_url"].split("://", 1)[-1].split("/", 1)[0]
    key_location = f"{cfg['base_url']}{cfg['base_path']}/{key}.txt"
    payload = {
        "host": host,
        "key": key,
        "keyLocation": key_location,
        "urlList": urls,
    }
    data = json.dumps(payload).encode("utf-8")
    accepted = 0
    for endpoint in ENDPOINTS:
        req = urllib.request.Request(
            endpoint,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status = resp.getcode()
        except urllib.error.HTTPError as exc:
            print(f"IndexNow: HTTP {exc.code} from {endpoint} ({len(urls)} URL(s)).", file=sys.stderr)
            continue
        except Exception as exc:  # noqa: BLE001 - fail softly on any network error
            print(f"IndexNow: request to {endpoint} failed ({exc}).", file=sys.stderr)
            continue
        if 200 <= status < 300:
            accepted += 1
            print(f"IndexNow: {endpoint} accepted {len(urls)} URL(s) (HTTP {status}).")
        else:
            print(f"IndexNow: {endpoint} unexpected HTTP {status}.", file=sys.stderr)
    # Success if at least one participating engine accepted the batch.
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
