#!/usr/bin/env python3
"""Forward one ntfy AgentPing event to a Feishu custom-bot webhook.

The ntfy CLI invokes this program for each message and supplies the original
AgentPing event JSON in ``NTFY_MESSAGE``.  Delivery credentials come from the
service environment and are never passed on the command line.
"""

import json
import os
import sys

from feishu_send import build_card, send, sign_body


VALID_STATES = {"finished", "waiting", "failed", "started"}


def _text(event: dict, key: str) -> str | None:
    value = event.get(key)
    return value if isinstance(value, str) and value else None


def main() -> int:
    webhook = os.environ.get("AGENTPING_FEISHU_WEBHOOK", "").strip()
    secret = os.environ.get("AGENTPING_FEISHU_SECRET", "").strip() or None
    if not webhook:
        print("agentping-feishu-forward: webhook is not configured", file=sys.stderr)
        return 2

    try:
        event = json.loads(os.environ.get("NTFY_MESSAGE", ""))
    except (TypeError, ValueError) as exc:
        print(f"agentping-feishu-forward: invalid event JSON: {exc}", file=sys.stderr)
        return 2
    if not isinstance(event, dict):
        print("agentping-feishu-forward: event must be a JSON object", file=sys.stderr)
        return 2

    state = event.get("state")
    if state not in VALID_STATES:
        print(f"agentping-feishu-forward: invalid state: {state!r}", file=sys.stderr)
        return 2

    dur = event.get("dur")
    if not isinstance(dur, int) or isinstance(dur, bool) or dur < 0:
        dur = None

    body = build_card(
        state=state,
        task=_text(event, "task"),
        detail=_text(event, "detail"),
        host=_text(event, "host"),
        agent=_text(event, "agent"),
        session=_text(event, "session"),
        dur=dur,
    )
    result = send(webhook, sign_body(body, secret))
    if result.get("code") != 0:
        print(
            "agentping-feishu-forward: delivery failed: "
            + json.dumps(result, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
