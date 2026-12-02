from __future__ import annotations

import getpass
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from kiteconnect import KiteConnect


def main() -> int:
    load_dotenv()
    api_key = os.getenv("KITE_API_KEY", "").strip()
    api_secret = os.getenv("KITE_API_SECRET", "").strip()
    if not api_key or not api_secret:
        print("Set KITE_API_KEY and KITE_API_SECRET in .env first.", file=sys.stderr)
        return 2
    print("Open this URL in your browser and complete manual Kite login:")
    print(f"https://kite.zerodha.com/connect/login?v=3&api_key={api_key}")
    print("Copy the request_token from the registered redirect URL.")
    request_token = getpass.getpass("Paste request_token (input hidden): ").strip()
    if not request_token:
        print("No request_token entered.", file=sys.stderr)
        return 2
    kite = KiteConnect(api_key=api_key)
    try:
        session = kite.generate_session(request_token, api_secret=api_secret)
    except Exception as exc:
        # Do not print credentials or the request/access token.
        print(f"Token exchange failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    access_token = session.get("access_token")
    if not access_token:
        print("Kite response did not include an access_token.", file=sys.stderr)
        return 1
    secrets_dir = Path(".secrets")
    secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(secrets_dir, 0o700)
    except OSError:
        pass
    token_path = secrets_dir / "access_token.json"
    temporary = secrets_dir / "access_token.json.tmp"
    payload = {"access_token": access_token,
               "created_at_utc": datetime.now(timezone.utc).isoformat(),
               "note": "Short-lived; obtain a fresh token by manual Kite login each trading day."}
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(token_path)
    try:
        os.chmod(token_path, 0o600)
    except OSError:
        pass
    print(f"Access token stored locally at {token_path}. Token value was not printed.")
    print("Do not share this file. This helper does not place orders.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
