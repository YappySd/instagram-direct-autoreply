"""Отправляет в запущенный сервис подписанный вебхук, как это делает Meta.

python tools/send_webhook.py "Скільки коштує плед?"
python tools/send_webhook.py --payload LEAD "🛒 Замовити"
python tools/send_webhook.py --user 222 "покличте менеджера"
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import time
import uuid

import httpx


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("text")
    p.add_argument("--user", default="1180000000000099", help="IGSID клиента")
    p.add_argument("--payload", help="payload быстрого ответа, например LEAD или INTENT:delivery")
    p.add_argument("--url", default="http://localhost:8000/webhook")
    p.add_argument("--secret", default=os.environ.get("META_APP_SECRET", "demo-secret"))
    p.add_argument("--account", default=os.environ.get("IG_ACCOUNT_ID", "17841400000000001"))
    args = p.parse_args()

    message = {"mid": f"m_{uuid.uuid4().hex[:12]}", "text": args.text}
    if args.payload:
        message["quick_reply"] = {"payload": args.payload}
    now = int(time.time() * 1000)
    body = json.dumps(
        {
            "object": "instagram",
            "entry": [
                {
                    "id": args.account,
                    "time": now,
                    "messaging": [
                        {
                            "sender": {"id": args.user},
                            "recipient": {"id": args.account},
                            "timestamp": now,
                            "message": message,
                        }
                    ],
                }
            ],
        },
        ensure_ascii=False,
    ).encode()
    sig = "sha256=" + hmac.new(args.secret.encode(), body, hashlib.sha256).hexdigest()
    resp = httpx.post(args.url, content=body, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    print(resp.status_code, resp.text)


if __name__ == "__main__":
    main()
