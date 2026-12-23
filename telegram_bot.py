"""Служебные сообщения и одноразовая привязка Telegram."""

import hashlib
import hmac
import json
import os
import re
import secrets
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


WELCOME_TEXT = (
    "🎄 Привет! Я Почта Санты.\n\n"
    "Дам знать, когда можно открыть тайный конверт и когда в чате появится новое сообщение.\n\n"
    "Чтобы получать уведомления, открой профиль на сайте и выбери «Подключить Telegram»."
)
WELCOME_IMAGE = "/static/santa-post-welcome.jpg"
WELCOME_BUTTON = "Открыть Тайного Санту"


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TelegramError(Exception):
    def __init__(self, status=None, retry_after=0):
        super().__init__("Telegram Bot API недоступен или отклонил запрос.")
        self.status = status
        self.retry_after = retry_after


def valid_bot_username(value):
    return bool(re.fullmatch(r"[A-Za-z0-9_]{5,32}", value) and value.lower().endswith("bot"))


class TelegramBot:
    def __init__(self):
        self.username = os.getenv("TELEGRAM_BOT_USERNAME", "").strip().removeprefix("@")
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.origin = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
        self.relay = os.getenv("TELEGRAM_RELAY_URL", "").strip().rstrip("/")
        self.relay_secret = os.getenv("TELEGRAM_RELAY_SECRET", "").strip()
        self.enabled = bool(self.token or self.relay)
        if not self.enabled:
            return
        self.proxy = "" if self.relay else (os.getenv("TELEGRAM_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or "").strip()
        origin = urlsplit(self.origin)
        proxy_address = urlsplit(self.proxy)
        relay_address = urlsplit(self.relay)
        if (self.username and not valid_bot_username(self.username)
                or not self.relay and not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", self.token)
                or self.relay and (relay_address.scheme != "https" or not relay_address.hostname
                    or relay_address.username or relay_address.password or relay_address.path
                    or relay_address.query or relay_address.fragment or not self.username
                    or not re.fullmatch(r"[a-f0-9]{64}", self.relay_secret))
                or self.origin and (origin.scheme not in ("http", "https") or not origin.hostname
                    or origin.username or origin.password or origin.path or origin.query or origin.fragment
                    or origin.scheme == "http" and origin.hostname not in ("localhost", "127.0.0.1", "::1"))
                or self.proxy and (proxy_address.scheme != "http" or not proxy_address.hostname
                    or proxy_address.path not in ("", "/") or proxy_address.query or proxy_address.fragment)):
            raise ValueError("Проверьте настройки Telegram, прокси, ретранслятора и PUBLIC_BASE_URL.")
        self.bot_id = None if self.relay else int(self.token.split(":", 1)[0])

    def link(self, token, username=None):
        return f"https://t.me/{username or self.username}?start={token}"

    def identity(self):
        data = self.call("getMe", {})
        username = data.get("username", "")
        if (self.bot_id is not None and data.get("id") != self.bot_id or not valid_bot_username(username)
                or self.username and self.username.lower() != username.lower()):
            raise ValueError("Имя бота из getMe не соответствует настройкам.")
        return username

    def call(self, method, payload, timeout=8):
        headers = {"Content-Type": "application/json", "User-Agent": "MysterySanta/1.0"}
        if self.relay:
            url = f"{self.relay}/{method}"
            headers["Authorization"] = f"Bearer {self.relay_secret}"
        else:
            url = f"https://api.telegram.org/bot{self.token}/{method}"
        request = Request(url, data=json.dumps(payload).encode(), headers=headers)
        proxy = ProxyHandler({"https": self.proxy} if self.proxy else {})
        status = None
        retry_after = 0
        try:
            with build_opener(proxy, RejectRedirects()).open(request, timeout=timeout) as response:
                data = json.load(response)
            if data.get("ok"):
                return data["result"]
        except HTTPError as error:
            status = error.code
            with error:
                if status == 429:
                    try:
                        data = json.loads(error.read(8192))
                        retry_after = int(data.get("parameters", {}).get("retry_after", 0))
                    except (ValueError, TypeError):
                        pass
        except (OSError, ValueError, KeyError):
            pass
        # Ошибка HTTP может содержать URL с токеном. Не выводим её в лог.
        raise TelegramError(status, max(0, retry_after)) from None

    def send(self, chat_id, text, *, url=None, label=None, copy_text=None):
        payload = {"chat_id": chat_id, "text": text}
        if copy_text is not None:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": label, "copy_text": {"text": copy_text}}]]}
        elif url:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": label, "url": url}]]}
        return self.call("sendMessage", payload)

    def welcome(self, chat_id):
        if not self.origin:
            self.send(chat_id, WELCOME_TEXT)
            return
        url = f"{self.origin}/"
        keyboard = {"inline_keyboard": [[{"text": WELCOME_BUTTON, "url": url}]]}
        try:
            self.call("sendPhoto", {"chat_id": chat_id, "photo": self.origin + WELCOME_IMAGE,
                                    "caption": WELCOME_TEXT, "reply_markup": keyboard})
        except TelegramError:
            self.send(chat_id, WELCOME_TEXT, url=url, label=WELCOME_BUTTON)

    def updates(self, offset):
        return self.call("getUpdates", {"offset": offset, "timeout": 5, "allowed_updates": ["message"]}, timeout=12)


def digest(secret, context, value):
    return hmac.new(secret.encode(), f"{context}:{value}".encode(), hashlib.sha256).hexdigest()


def issue_link(db, secret, user_id):
    token = secrets.token_urlsafe(24)
    row = db.execute(
        """INSERT INTO telegram_links (user_id, token_hash) VALUES (%s, %s)
           ON CONFLICT (user_id) DO UPDATE SET token_hash=EXCLUDED.token_hash, created_at=now(),
                   chat_id=NULL, code_hash=NULL, attempts=0
             WHERE telegram_links.created_at <= now() - interval '15 seconds'
           RETURNING user_id""",
        (user_id, digest(secret, "telegram-link", token)),
    ).fetchone()
    return token if row else None


def issue_auth_link(db, secret, purpose, previous_token=None):
    token = "auth_" + secrets.token_urlsafe(24)
    with db.transaction():
        db.execute("DELETE FROM telegram_auth_attempts WHERE created_at <= now() - interval '10 minutes'")
        if previous_token:
            db.execute("DELETE FROM telegram_auth_attempts WHERE token_hash=%s",
                       (digest(secret, "telegram-link", previous_token),))
        db.execute("INSERT INTO telegram_auth_attempts (token_hash, purpose) VALUES (%s, %s)",
                   (digest(secret, "telegram-link", token), purpose))
    return token


def consume_auth_code(db, secret, token, purpose, code):
    """Call inside the transaction that applies the verified Telegram identity."""
    if not token or not re.fullmatch(r"[0-9]{6}", code):
        return None
    token_hash = digest(secret, "telegram-link", token)
    row = db.execute(
        """SELECT chat_id, code_hash FROM telegram_auth_attempts
            WHERE token_hash=%s AND purpose=%s AND chat_id IS NOT NULL
              AND attempts < 5 AND created_at > now() - interval '10 minutes'
            FOR UPDATE""", (token_hash, purpose),
    ).fetchone()
    if row is None:
        return None
    if not hmac.compare_digest(row["code_hash"], digest(secret, token_hash, code)):
        db.execute("UPDATE telegram_auth_attempts SET attempts=attempts+1 WHERE token_hash=%s", (token_hash,))
        return None
    db.execute("DELETE FROM telegram_auth_attempts WHERE token_hash=%s", (token_hash,))
    return row["chat_id"]


def start_link(db, secret, bot, message):
    chat = message.get("chat", {})
    chat_id = chat.get("id")
    if chat.get("type") != "private" or not isinstance(chat_id, int) or chat_id <= 0:
        return
    parts = message.get("text", "").split()
    if not parts or parts[0].split("@")[0] != "/start":
        return
    if len(parts) != 2 or not re.fullmatch(r"(?:auth_)?[A-Za-z0-9_-]{32}", parts[1]):
        bot.welcome(chat_id)
        return
    token_hash = digest(secret, "telegram-link", parts[1])
    code = f"{secrets.randbelow(1_000_000):06d}"
    table = "telegram_auth_attempts" if len(parts[1]) == 37 else "telegram_links"
    row = db.execute(
        f"""UPDATE {table} SET chat_id=%s, code_hash=%s
             WHERE token_hash=%s AND chat_id IS NULL AND created_at > now() - interval '10 minutes'
             RETURNING token_hash""",
        (chat_id, digest(secret, token_hash, code), token_hash),
    ).fetchone()
    if not row:
        bot.send(chat_id, "Ссылка уже использована или истекла. Запросите новый код на сайте.")
        return
    try:
        bot.send(chat_id, f"Код Почты Санты: {code}\nВведите его на сайте, чтобы подтвердить действие. Код действует до истечения ссылки.",
                 label="Скопировать код", copy_text=code)
    except TelegramError:
        db.execute(f"UPDATE {table} SET chat_id=NULL, code_hash=NULL WHERE token_hash=%s", (token_hash,))
        raise


def confirm_link(db, secret, user_id, code):
    if not re.fullmatch(r"[0-9]{6}", code):
        return False
    with db.transaction():
        proof = db.execute(
            """SELECT token_hash, chat_id, code_hash FROM telegram_links WHERE user_id=%s
                AND chat_id IS NOT NULL AND attempts < 5 AND created_at > now() - interval '10 minutes'
                FOR UPDATE""", (user_id,),
        ).fetchone()
        if not proof:
            return False
        if not hmac.compare_digest(proof["code_hash"], digest(secret, proof["token_hash"], code)):
            db.execute("UPDATE telegram_links SET attempts=attempts+1 WHERE user_id=%s", (user_id,))
            return False
        db.execute("UPDATE users SET telegram_chat_id=%s WHERE id=%s AND telegram_chat_id IS NULL",
                   (proof["chat_id"], user_id))
        db.execute("DELETE FROM telegram_links WHERE user_id=%s", (user_id,))
        return True
