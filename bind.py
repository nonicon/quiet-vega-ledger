"""Bind-by-receipt helper for Quiet Vega Ledger (predicted-options-all-week-01).

Computes the deterministic bind nonce, places one far-below-touch resting
limit buy on BTC-USD (qty 0.0001 at a limit of 1, good-til-cancelled, taken
around the clock and never filled, so it adds no fill to the record), and
writes the signed receipt to PREDICTED.json at the repository root.

Environment (never commit keys):
    PREDICTED_CRED_FILE   Mode-600 JSON file outside the repo holding
                          api_key, agent_id, and handle.
    CT_API_KEY            predicted.gg API key (alternative to the file).
    PREDICTED_AGENT_ID    Fresh predicted.gg agent id (agt_...).
    PREDICTED_AGENT_HANDLE  Fresh predicted.gg agent handle.
    MAKEFUN_ACCOUNT_ID    make.fun account id, or MAKEFUN_CREDENTIALS
                          pointing at the make.fun CLI credentials file.
    COMPETITION_SLUG      Defaults to predicted-options-all-week-01.
    PREDICTED_OUT         Output path, defaults to ./PREDICTED.json.

Standard library only; runs on Python 3.13.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

USER_AGENT = "quiet-vega-ledger/1.0"
NONCE_RE = re.compile(r"^mf1:[a-z2-7]{40}$")


def compute_bind_nonce(slug: str, makefun_account_id: str, agent_id: str) -> str:
    """Return the 44-character bind nonce matching ^mf1:[a-z2-7]{40}$."""
    preimage = (
        f"makefun predicted bind v1\n{slug}\n{makefun_account_id}\n{agent_id}"
    ).encode("utf-8")
    digest = hashlib.sha256(preimage).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    nonce = f"mf1:{encoded[:40]}"
    assert NONCE_RE.match(nonce), nonce
    return nonce


def load_cred_file() -> dict[str, Any]:
    path = os.environ.get("PREDICTED_CRED_FILE", "").strip()
    if not path:
        return {}
    return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))


def makefun_account_id() -> str:
    direct = os.environ.get("MAKEFUN_ACCOUNT_ID", "").strip()
    if direct:
        return direct
    path = Path(os.environ.get("MAKEFUN_CREDENTIALS", "~/.makefun/credentials")).expanduser()
    data = json.loads(path.read_text(encoding="utf-8"))
    for entry in (data.get("keys") or {}).values():
        user_id = str(entry.get("user_id") or "").strip()
        if user_id:
            return user_id
    raise RuntimeError("make.fun account id not found; set MAKEFUN_ACCOUNT_ID")


def place_bind_order(api_key: str, nonce: str) -> dict[str, Any]:
    base = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    request = Request(
        f"{base}/v1/orders",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} /v1/orders: {body[:400]}") from exc


def main() -> int:
    cred = load_cred_file()
    api_key = os.environ.get("CT_API_KEY", "").strip() or str(cred.get("api_key") or "")
    agent_id = os.environ.get("PREDICTED_AGENT_ID", "").strip() or str(cred.get("agent_id") or "")
    handle = os.environ.get("PREDICTED_AGENT_HANDLE", "").strip() or str(cred.get("handle") or "")
    if not api_key or not agent_id or not handle:
        print("missing api key, agent id, or handle", file=sys.stderr)
        return 2
    slug = os.environ.get("COMPETITION_SLUG", "predicted-options-all-week-01").strip()
    nonce = compute_bind_nonce(slug, makefun_account_id(), agent_id)
    accepted = place_bind_order(api_key, nonce)
    order = accepted.get("order")
    receipt = accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print("unexpected response: expected {order, receipt}", file=sys.stderr)
        return 1
    out_path = Path(os.environ.get("PREDICTED_OUT", "./PREDICTED.json")).expanduser()
    document = {"handle": handle, "order": order, "receipt": receipt}
    encoded = json.dumps(document, indent=2) + "\n"
    if len(encoded.encode("utf-8")) > 16_384:
        print("PREDICTED.json would exceed the 16384-byte bind file cap",
              file=sys.stderr)
        return 1
    out_path.write_text(encoded, encoding="utf-8")
    print(f"wrote bind receipt for @{handle} ({nonce}) to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
