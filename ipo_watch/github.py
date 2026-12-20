"""GitHub Issue に予定表を置き、やることがある日はコメントで知らせる（GITHUB_TOKEN だけで動く）."""
from __future__ import annotations

import json
import os
import urllib.request

API = "https://api.github.com"
LABEL = "ipo-watch"
TITLE = "IPO カレンダー（自動更新）"


def _call(method: str, path: str, body: dict | None = None):
    token = os.environ["GITHUB_TOKEN"]
    req = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
        return json.loads(data) if data else None


def ensure_issue(repo: str, body: str, label: str = LABEL, title: str = TITLE) -> int:
    """ラベル付きの開いた Issue があれば本文を上書き、無ければ作る。番号を返す."""
    found = _call("GET", f"/repos/{repo}/issues?state=open&labels={label}&per_page=10") or []
    if found:
        num = found[0]["number"]
        _call("PATCH", f"/repos/{repo}/issues/{num}", {"body": body})
        return num
    try:
        _call("POST", f"/repos/{repo}/labels", {"name": label, "color": "1d76db"})
    except Exception:
        pass  # 既にある
    return _call("POST", f"/repos/{repo}/issues", {"title": title, "body": body, "labels": [label]})["number"]


def comment(repo: str, num: int, body: str) -> None:
    _call("POST", f"/repos/{repo}/issues/{num}/comments", {"body": body})
