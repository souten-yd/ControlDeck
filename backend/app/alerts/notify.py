"""通知チャンネルへの送信。"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import smtplib
import socket
import ssl
from email.message import EmailMessage

import httpx

from app.security.offline import ExternalResearchBlocked
from app.web_collector import egress

logger = logging.getLogger("control_deck.alerts")


async def send_notification(channel_type: str, destination: str, title: str, message: str, *,
                            kind: str = "alert", urgent: bool = False, link: str = "/") -> bool:
    if channel_type == "push":
        # 宛先を持たない。監視を見られる人（system.view）の、通知を受け取る端末すべてへ送る。
        from app.alerts.events import notify_event

        try:
            # 種類の有効・無効とお休みモードを通す入口から送る（kind は呼び出し元が決める）
            result = await asyncio.to_thread(
                notify_event, kind, title=title, body=message, url=link if link.startswith("/") and not link.startswith("//") else "/",
                permission="system.view",
                urgent=urgent, wait=True,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("通知送信失敗 (%s, %s)", channel_type, type(e).__name__)
            return False
        # 種類を切っている・お休み中の人しかいないときは「届かなかった」ではなく、送らない選択なので成功とする
        return result["users"] == 0 or result.get("sent", 0) > 0
    if channel_type == "email":
        try:
            settings = json.loads(destination)
            await asyncio.to_thread(_send_email, settings, title, message)
            return True
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError, smtplib.SMTPException,
                egress.EgressRejected, ExternalResearchBlocked) as e:
            # destination、SMTP応答、認証情報はlogへ残さない。
            logger.warning("通知送信失敗 (%s, %s)", channel_type, type(e).__name__)
            return False
    if channel_type == "discord":
        payload = {"content": f"**{title}**\n{message}"}
    elif channel_type == "slack":
        payload = {"text": f"*{title}*\n{message}"}
    else:  # generic webhook
        payload = {"title": title, "message": message}
    try:
        # 出口は egress の 1 か所。Webhook の URL は管理者が設定するが、内部のアドレス（ループバック・LAN・メタデータ）へは
        # 出さない。LAN の機器（Gotify・Home Assistant など）へ送るときは設定 egress.lan_allowed_hosts に書く。リダイレクトは辿らない。
        async with egress.guarded_client(timeout=15, policy=egress.configured_lan_policy()) as client:
            r = await client.post(destination, json=payload)
        return r.status_code < 400
    except (egress.EgressRejected, ExternalResearchBlocked) as e:
        logger.warning("通知送信を止めました (%s, %s)", channel_type, type(e).__name__)   # URL は載せない（token を含みうる）
        return False
    except httpx.HTTPError as e:
        # Webhook URLにはtokenが含まれ得るため例外本文を出さない。
        logger.warning("通知送信失敗 (%s, %s)", channel_type, type(e).__name__)
        return False


SMTP_PORTS = frozenset({25, 465, 587, 2525})


class _PinnedSMTP(smtplib.SMTP):
    """host は名前（STARTTLS の証明書の照合に使う）のまま、接続は検査済みのアドレスへ固定する。"""

    def __init__(self, *args, pinned: str, **kwargs):
        self._pinned = pinned
        super().__init__(*args, **kwargs)

    def _get_socket(self, host, port, timeout):
        return super()._get_socket(self._pinned, port, timeout)


class _PinnedSMTPSSL(smtplib.SMTP_SSL):
    def __init__(self, *args, pinned: str, **kwargs):
        self._pinned = pinned
        super().__init__(*args, **kwargs)

    def _get_socket(self, host, port, timeout):
        sock = socket.create_connection((self._pinned, port), timeout, self.source_address)
        return self.context.wrap_socket(sock, server_hostname=self._host)


def _send_email(settings: dict, title: str, message: str) -> None:
    host = settings["host"]
    port = int(settings["port"])
    security = settings["security"]
    username = settings.get("username", "")
    password = settings.get("password", "")
    sender = settings["from_address"]
    recipients = settings["to_addresses"]
    if security not in {"starttls", "tls", "none"} or not isinstance(recipients, list) or not recipients:
        raise ValueError("invalid email destination")

    email = EmailMessage()
    email["Subject"] = title
    email["From"] = sender
    email["To"] = ", ".join(recipients)
    email.set_content(message)

    # 出口は egress の 1 か所（Webhook と同じ）。内部のアドレス（ループバック・メタデータ・許可していない LAN）へは
    # 接続しない。LAN の SMTP サーバーは設定 egress.lan_allowed_hosts に書く。検査したアドレスへ固定して接続する
    # （名前を引き直させない）。ポートは SMTP の標準のものだけ。2026-11-29 安全の監査 7
    policy = dataclasses.replace(egress.configured_lan_policy(), ports=SMTP_PORTS)
    pinned = egress.resolve_public_sync(str(host), port, policy)[0]
    context = ssl.create_default_context()
    if security == "tls":
        smtp: smtplib.SMTP = _PinnedSMTPSSL(host, port, timeout=15, context=context, pinned=pinned)
    else:
        smtp = _PinnedSMTP(host, port, timeout=15, pinned=pinned)
    with smtp:
        smtp.ehlo()
        if security == "starttls":
            smtp.starttls(context=context)
            smtp.ehlo()
        if username:
            smtp.login(username, password)
        smtp.send_message(email)
