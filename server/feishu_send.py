#!/usr/bin/env python3
"""Feishu custom-bot webhook sender: plain text and state cards.

Config (env):
  FEISHU_WEBHOOK  full https://open.feishu.cn/open-apis/bot/v2/hook/... URL
  FEISHU_SECRET   signing secret (optional; omit if signature check is off)
  FEISHU_TITLE    default title for plain-text mode (post message)

Examples:
  feishu_send.py "任务完成"
  feishu_send.py --state failed --task "gradle :app:assembleRelease" --detail "Unresolved reference" --host mac --agent opencode
  feishu_send.py --state finished --task "fix login bug" --dur 93000 --dry-run
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

# open.feishu.cn 的证书链里带上了自签名的根证书（DigiCert Global Root G2），
# OpenSSL 3.x 会报 "self-signed certificate in certificate chain"；curl(SecureTransport) 容忍。
# 本机 python 的默认 cafile（brew openssl@4）又不存在，所以必须显式指定一个存在的 CA bundle。
CA_CANDIDATES = [
    os.environ.get("SSL_CERT_FILE"),
    "/etc/ssl/cert.pem",
    "/usr/local/etc/openssl@3/cert.pem",
    "/usr/local/etc/openssl/cert.pem",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/certs/ca-certificates.crt",
]

# 状态 -> (卡片 header 颜色, 副标题, 是否值得推送)
STATE_STYLE = {
    "finished": ("green", "完成"),
    "waiting": ("orange", "等待处理"),
    "failed": ("red", "失败"),
    "started": ("grey", "开始"),
}

MAX_DETAIL_CHARS = 600


def ssl_context() -> ssl.SSLContext:
    for path in CA_CANDIDATES:
        if path and os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    try:
        import certifi  # optional

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def gen_sign(timestamp: str, secret: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def _fmt_dur(ms: int) -> str:
    seconds = ms / 1000.0
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(int(seconds), 60)
    if minutes < 60:
        return f"{minutes}m{rest:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def build_card(
    state: str,
    task: str | None = None,
    detail: str | None = None,
    host: str | None = None,
    agent: str | None = None,
    session: str | None = None,
    dur: int | None = None,
    title: str | None = None,
) -> dict:
    color, label = STATE_STYLE.get(state, ("blue", state))

    elements = []
    meta = "   ".join(
        part
        for part in (
            f"**host** `{host}`" if host else "",
            f"**agent** `{agent}`" if agent else "",
            f"**session** `{session}`" if session else "",
        )
        if part
    )
    if meta:
        elements.append({"tag": "markdown", "content": meta})
        elements.append({"tag": "hr"})

    if task:
        elements.append({"tag": "markdown", "content": f"**{task}**"})
    if detail:
        body = detail if len(detail) <= MAX_DETAIL_CHARS else detail[:MAX_DETAIL_CHARS] + " …"
        elements.append({"tag": "markdown", "content": body})
    if dur is not None:
        elements.append({"tag": "markdown", "content": f"耗时 `{_fmt_dur(dur)}`"})
    if not elements:
        elements.append({"tag": "markdown", "content": "（无内容）"})

    return {
        "msg_type": "interactive",
        "card": {
            "schema": "2.0",
            "config": {"update_multi": True},
            "header": {
                "title": {"tag": "plain_text", "content": title or f"agentping · {state}"},
                "subtitle": {"tag": "plain_text", "content": label},
                "template": color,
            },
            "body": {"direction": "vertical", "elements": elements},
        },
    }


def build_text(text: str, title: str | None) -> dict:
    if not title:
        return {"msg_type": "text", "content": {"text": text}}
    # text 类型没有独立标题，用 post(富文本) 才能带标题
    return {
        "msg_type": "post",
        "content": {
            "post": {"zh_cn": {"title": title, "content": [[{"tag": "text", "text": text}]]}}
        },
    }


def sign_body(body: dict, secret: str | None) -> dict:
    if secret:
        ts = str(int(time.time()))
        body["timestamp"] = ts
        body["sign"] = gen_sign(ts, secret)
    return body


def send(webhook: str, body: dict, retries: int = 3) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    ctx = ssl_context()
    delay = 1.0
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(
            webhook, data, {"Content-Type": "application/json; charset=utf-8"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
                out = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            out = {"code": -1, "msg": f"http {e.code}: {e.read()[:200]!r}"}
        except Exception as e:  # network / timeout
            out = {"code": -1, "msg": f"{type(e).__name__}: {e}"}
        last = out
        # 11232 = 触发限流; 9499/19021 等属于配置错误，重试无意义
        if out.get("code") == 0:
            return out
        if out.get("code") != 11232:
            return out
        time.sleep(delay)
        delay *= 2
    return last or {}


def build_body(args: argparse.Namespace, secret: str | None) -> dict:
    if args.state:
        task = args.task or args.text
        body = build_card(
            state=args.state,
            task=task,
            detail=args.detail,
            host=args.host,
            agent=args.agent,
            session=args.session,
            dur=args.dur,
            title=args.title,
        )
    else:
        text = args.text or args.task or ""
        title = args.title or os.environ.get("FEISHU_TITLE") or None
        body = build_text(text, title)
    return sign_body(body, secret)


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Send a message or state card to a Feishu custom bot.")
    p.add_argument("text", nargs="?", help="message text (plain mode) / task fallback (card mode)")
    p.add_argument("--state", choices=sorted(STATE_STYLE), help="send a card for this state")
    p.add_argument("--task", help="task summary shown in bold")
    p.add_argument("--detail", help="extra detail")
    p.add_argument("--host", help="host name")
    p.add_argument("--agent", help="agent name")
    p.add_argument("--session", help="session id")
    p.add_argument("--dur", type=int, help="duration in milliseconds")
    p.add_argument("--title", help="override the header/title")
    p.add_argument("--dry-run", action="store_true", help="print the request body, do not send")
    return p.parse_args(argv)


def main() -> int:
    args = parse_args(sys.argv[1:])
    webhook = os.environ.get("FEISHU_WEBHOOK", "").strip()
    secret = os.environ.get("FEISHU_SECRET", "").strip() or None
    if not webhook:
        print("FEISHU_WEBHOOK not set", file=sys.stderr)
        return 2

    body = build_body(args, secret)
    if args.dry_run or os.environ.get("DRY_RUN"):
        print(json.dumps(body, ensure_ascii=False, indent=2))
        return 0

    out = send(webhook, body)
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("code") == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
