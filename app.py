"""Тайный Санта — Flask + PostgreSQL (без ORM)."""

import os
import random
import re
import secrets
from time import sleep, time
from threading import Thread
from http.client import HTTPException
from datetime import date, datetime, timedelta
from functools import wraps
from io import BytesIO
from urllib.parse import urlsplit

from PIL import Image, ImageOps

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pickup_catalog import PROVIDERS, find_points
from telegram_bot import (
    TelegramBot, TelegramError, confirm_link, consume_auth_code, issue_auth_link, issue_link, start_link,
)

from flask import (
    Flask, abort, flash, g, redirect, render_template, request, send_file, session, url_for,
)
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(BASE_DIR, ".env"), interpolate=False, encoding="utf-8-sig")


def database_url():
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    if os.environ.get("POSTGRES_PASSWORD"):
        return make_conninfo(
            dbname=os.environ.get("PGDATABASE", "santa"),
            host=os.environ.get("PGHOST", "127.0.0.1"),
            user=os.environ.get("PGUSER", "santa"),
            password=os.environ.get("PGPASSWORD") or os.environ["POSTGRES_PASSWORD"],
        )
    return make_conninfo(dbname=os.environ.get("PGDATABASE", "santa"))


app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-insecure-key-change-me"),
    DATABASE_URL=database_url(),
    MAX_CONTENT_LENGTH=9 * 1024 * 1024,
    YANDEX_MAPS_API_KEY=os.getenv("YANDEX_MAPS_API_KEY", "").strip(),
    SESSION_COOKIE_HTTPONLY=True,
    PERMANENT_SESSION_LIFETIME=timedelta(days=3),
    SESSION_REFRESH_EACH_REQUEST=False,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE") == "1",
    WTF_CSRF_TIME_LIMIT=None,  # токен живёт столько же, сколько сессия
)
bot = TelegramBot()
app.config["TELEGRAM_ENABLED"] = bot.enabled
if bot.enabled and app.secret_key == "dev-only-insecure-key-change-me":
    raise ValueError("Для привязки Telegram задайте SECRET_KEY.")
csrf = CSRFProtect(app)
app.jinja_env.globals["pickup_providers"] = PROVIDERS

# За reverse proxy (Caddy/nginx): доверяем ОДНОМУ прокси заголовкам
# X-Forwarded-For/Proto/Host — тогда ссылки-приглашения строятся с https://
# и правильным доменом. Без прокси не включать: заголовки можно подделать.
if os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")
INVITE_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
BUDGET_PATTERN = re.compile(r"[0-9]{1,50}")
MIN_PASSWORD = 8
MAX_PASSWORD = 256
LEGAL_VERSION = "2026-12-15"
MIN_MEMBERS = 3
DRAW_ATTEMPTS = 1000
MAX_PICKUP_POINT = 300
MAX_WISHES = 2000
MAX_MESSAGE = 1000

# Хэш-заглушка: проверяем пароль даже для несуществующего логина,
# чтобы время ответа не выдавало, существует ли пользователь.
_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")


# --------------------------------------------------------------------------- #
# База данных
# --------------------------------------------------------------------------- #

def get_db():
    if "db" not in g:
        g.db = psycopg.connect(app.config["DATABASE_URL"], autocommit=True, row_factory=dict_row)
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
        schema = f.read()
    with psycopg.connect(app.config["DATABASE_URL"]) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(190328471)")
        conn.execute(schema)


def query_one(sql, params=()):
    return get_db().execute(sql, params).fetchone()


def query_all(sql, params=()):
    return get_db().execute(sql, params).fetchall()


# --------------------------------------------------------------------------- #
# Хелперы
# --------------------------------------------------------------------------- #

def plural_ru(n, forms):
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return forms[0]
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return forms[1]
    return forms[2]


@app.template_filter("rubles")
def rubles(value):
    if BUDGET_PATTERN.fullmatch(value):
        return f"{int(value):,}".replace(",", "\u202f") + "\u00a0₽"
    return value


@app.template_filter("ru_date")
def ru_date(value):
    try:
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return value


@app.template_filter("postal_date")
def postal_date(value):
    months = ("января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря")
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return value
    year = f" {day.year}" if day.year != date.today().year else ""
    return f"{day.day} {months[day.month - 1]}{year}"


@app.template_filter("ru_dt")
def ru_dt(value):
    try:
        return datetime.fromisoformat(value).strftime("%d.%m %H:%M")
    except (TypeError, ValueError):
        return value


@app.before_request
def load_user():
    g.user = None
    uid = session.get("user_id")
    if uid is not None:
        g.user = query_one(
            """SELECT id, username, display_name, telegram_chat_id, telegram_messages, telegram_draw,
                      avatar IS NOT NULL AS has_avatar FROM users WHERE id = %s""", (uid,)
        )
        if g.user is None:
            session.clear()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.method == "GET" and request.endpoint in ("chat_santa", "chat_recipient", "group_detail"):
                session.pop("pending_invite", None)
                session["pending_page"] = [request.endpoint, kwargs["group_id"]]
            if request.endpoint != "index":
                flash("Сначала войдите.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def login_user(user_id):
    """Ротация сессии при входе с сохранением ожидающей ссылки."""
    pending_page = session.get("pending_page")
    session.clear()
    session["user_id"] = user_id
    session.permanent = True
    if pending_page:
        session["pending_page"] = pending_page


def redirect_after_auth(invite_token=None):
    session.pop("pending_invite", None)
    pending_page = session.pop("pending_page", None)
    if invite_token:
        return redirect(url_for("join", invite_token=invite_token))
    if pending_page:
        endpoint, group_id = pending_page
        return redirect(url_for(endpoint, group_id=group_id))
    return redirect(url_for("index"))


def load_invitation(token):
    if not token or not INVITE_RE.fullmatch(token):
        return None
    return query_one(
        """SELECT gr.id, gr.title, gr.budget, gr.exchange_date, gr.status,
                  u.display_name AS owner_name
             FROM "groups" gr JOIN users u ON u.id = gr.owner_id
            WHERE gr.invite_token = %s""",
        (token,),
    )


def auth_invitation():
    token = request.args.get("invite") or session.get("pending_invite")
    invitation = load_invitation(token)
    return (token, invitation) if invitation else (None, None)


def pasted_invite_token(value):
    try:
        candidate = urlsplit(value)
        origin = urlsplit(request.host_url)
    except ValueError:
        return None
    prefix = url_for("join", invite_token="")
    if (candidate.scheme != origin.scheme or candidate.netloc.lower() != origin.netloc.lower()
            or candidate.query or candidate.fragment or not candidate.path.startswith(prefix)):
        return None
    token = candidate.path[len(prefix):]
    return token if INVITE_RE.fullmatch(token) else None


def load_group_for_member(group_id):
    """Группа + пожелания текущего пользователя. Не участник -> 404."""
    group = query_one(
        """SELECT gr.*, m.wishes AS my_wishes, m.pickup_point AS my_pickup_point, m.pickup_coords AS my_pickup_coords, m.provider_points
             FROM "groups" gr
             JOIN memberships m ON m.group_id = gr.id AND m.user_id = %s
            WHERE gr.id = %s""",
        (g.user["id"], group_id),
    )
    if group is None:
        abort(404)
    return group


def require_owner_open(group):
    if group["owner_id"] != g.user["id"]:
        abort(403)
    if group["status"] != "open":
        flash("Жеребьёвка уже проведена — изменения невозможны.", "warning")
        return False
    return True


def build_cycle(member_ids, excluded_pairs, attempts=DRAW_ATTEMPTS):
    """Один гамильтонов цикл: каждый дарит следующему, последний — первому.

    Возвращает список (santa_id, recipient_id) или None, если за `attempts`
    перемешиваний не удалось обойти исключения.
    """
    rng = random.SystemRandom()
    ids = list(member_ids)
    n = len(ids)
    if n < 2:
        return None
    for _ in range(attempts):
        rng.shuffle(ids)
        pairs = [(ids[i], ids[(i + 1) % n]) for i in range(n)]
        if all(frozenset(p) not in excluded_pairs for p in pairs):
            return pairs
    return None


# --------------------------------------------------------------------------- #
# Авторизация
# --------------------------------------------------------------------------- #

def telegram_username():
    if bot.username or not bot.enabled:
        return bot.username
    identity = query_one("SELECT username FROM telegram_bot_identity WHERE bot_id=%s", (bot.bot_id,))
    return identity["username"] if identity else ""


@app.post("/auth/telegram/<purpose>/begin")
def telegram_auth_begin(purpose):
    if purpose not in ("login", "register"):
        abort(404)
    invite_token, _ = auth_invitation()
    if g.user:
        return redirect_after_auth(invite_token)
    username = telegram_username()
    if not bot.enabled or not username:
        flash("Telegram пока недоступен. Попробуйте чуть позже.", "error")
        endpoint = "register" if purpose == "register" else "telegram_login"
        return redirect(url_for(endpoint, invite=invite_token))

    key = f"telegram_auth_{purpose}"
    previous = session.get(key, {})
    if previous.get("issued_at", 0) > time() - 15:
        token = previous["token"]
    else:
        token = issue_auth_link(get_db(), app.secret_key, purpose, previous.get("token"))
        session[key] = {"token": token, "issued_at": time()}
    response = redirect(bot.link(token, username))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.route("/login/telegram", methods=["GET", "POST"])
def telegram_login():
    invite_token, invitation = auth_invitation()
    if g.user:
        return redirect_after_auth(invite_token)
    ready = bool(bot.enabled and telegram_username())
    if request.method == "POST":
        if not ready:
            abort(503)
        pending = session.get("telegram_auth_login", {})
        with get_db().transaction():
            chat_id = consume_auth_code(get_db(), app.secret_key, pending.get("token"), "login",
                                       request.form.get("telegram_code", "").strip())
            user = query_one("SELECT id FROM users WHERE telegram_chat_id=%s", (chat_id,)) if chat_id else None
        if user:
            login_user(user["id"])
            flash("", "celebrate-login")
            return redirect_after_auth(invite_token)
        if chat_id:
            session.pop("telegram_auth_login", None)
            flash("Этот Telegram ещё не связан с аккаунтом. Зарегистрируйтесь или привяжите его в профиле.", "error")
        else:
            flash("Код неверный или истёк. Откройте бота и запросите новый код.", "error")
    return render_template("telegram_login.html", invitation=invitation, invite_token=invite_token,
                           telegram_ready=ready)


@app.route("/register", methods=["GET", "POST"])
def register():
    invite_token, invitation = auth_invitation()
    if g.user:
        return redirect_after_auth(invite_token)
    telegram_ready = bool(bot.enabled and telegram_username())
    form = {"username": "", "display_name": "", "personal_data": False, "privacy_policy": False,
            "advertising": False, "telegram_alerts": False}
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        display_name = request.form.get("display_name", "").strip()
        password = request.form.get("password", "")
        personal_data = request.form.get("personal_data") == "on"
        privacy_policy = request.form.get("privacy_policy") == "on"
        telegram_code = request.form.get("telegram_code", "").strip()
        advertising = request.form.get("advertising") == "on"
        telegram_alerts = request.form.get("telegram_alerts") == "on"
        form = {"username": username, "display_name": display_name,
                "personal_data": personal_data, "privacy_policy": privacy_policy,
                "advertising": advertising, "telegram_alerts": telegram_alerts}

        errors = []
        if not USERNAME_RE.fullmatch(username):
            errors.append("Логин: 3–30 символов, только латиница, цифры и «_».")
        if not 1 <= len(display_name) <= 50:
            errors.append("Имя должно содержать от 1 до 50 символов.")
        if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
            errors.append(f"Пароль должен содержать от {MIN_PASSWORD} до {MAX_PASSWORD} символов.")
        if not personal_data:
            errors.append("Для регистрации подтвердите согласие на обработку персональных данных.")

        if not privacy_policy:
            errors.append("Подтвердите, что вы ознакомились с политикой обработки данных.")
        if not telegram_ready:
            errors.append("Telegram пока недоступен. Регистрация откроется, когда бот подключится.")
        elif not re.fullmatch(r"[0-9]{6}", telegram_code):
            errors.append("Введите шестизначный код из Telegram.")

        if not errors:
            pending = session.get("telegram_auth_register", {})
            password_hash = generate_password_hash(password)
            user = None
            try:
                with get_db().transaction():
                    chat_id = consume_auth_code(get_db(), app.secret_key, pending.get("token"),
                                                "register", telegram_code)
                    if chat_id is None:
                        errors.append("Код Telegram неверный или истёк. Запросите новый код у бота.")
                    else:
                        user = query_one(
                            """INSERT INTO users (username, display_name, password_hash,
                                                  telegram_chat_id, telegram_messages, telegram_draw)
                               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                            (username, display_name, password_hash, chat_id, telegram_alerts, telegram_alerts),
                        )
                        purposes = ["personal_data", "privacy_policy"]
                        if advertising:
                            purposes.append("advertising")
                        get_db().execute(
                            """INSERT INTO user_consents (user_id, purpose, version)
                               SELECT %s, purpose, %s FROM unnest(%s::text[]) AS purpose""",
                            (user["id"], LEGAL_VERSION, purposes),
                        )
            except psycopg.errors.UniqueViolation as error:
                if error.diag.constraint_name == "users_telegram_chat_id_key":
                    errors.append("Этот Telegram уже связан с аккаунтом. Войдите через Telegram.")
                else:
                    errors.append("Такой логин уже занят.")
            else:
                if user:
                    login_user(user["id"])
                    flash(f"Добро пожаловать, {display_name}!", "celebrate-registration")
                    return redirect_after_auth(invite_token)
        for error in errors:
            flash(error, "error")
    return render_template("register.html", form=form, invitation=invitation, invite_token=invite_token,
                           telegram_ready=telegram_ready)


@app.route("/login", methods=["GET", "POST"])
def login():
    invite_token, invitation = auth_invitation()
    if g.user:
        return redirect_after_auth(invite_token)
    identifier = ""
    if request.method == "POST":
        identifier = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = None
        if "@" in identifier and len(identifier) <= 254:
            user = query_one("SELECT id, password_hash FROM users WHERE email = %s", (identifier.lower(),))
        elif USERNAME_RE.fullmatch(identifier):
            user = query_one(
                'SELECT id, password_hash FROM users WHERE lower(username COLLATE "C") = lower(%s COLLATE "C")',
                (identifier,),
            )
        password_hash = user["password_hash"] if user else None
        if len(password) <= MAX_PASSWORD and check_password_hash(password_hash or _DUMMY_HASH, password) and password_hash:
            login_user(user["id"])
            flash("", "celebrate-login")
            return redirect_after_auth(invite_token)
        flash("Неверный логин или пароль.", "error")
    return render_template("login.html", username=identifier, invitation=invitation, invite_token=invite_token)


PUBLIC_DOCUMENTS = {
    "privacy": ("Политика обработки персональных данных", "privacy.html"),
    "personal-data": ("Согласие на обработку персональных данных", "personal_data.html"),
    "advertising": ("Согласие на получение рекламы", "advertising.html"),
}


@app.get("/documents/<slug>")
def legal_document(slug):
    document = PUBLIC_DOCUMENTS.get(slug)
    if document is None:
        abort(404)
    title, template = document
    operator = {field: os.getenv(f"LEGAL_{field.upper()}", "").strip()
                for field in ("operator", "address", "contact", "hosting", "telegram_provider", "transfer", "retention")}
    return render_template(f"legal/{template}", title=title, operator=operator,
                           draft=not all(operator.values()), version=LEGAL_VERSION)


@app.route("/profile/telegram", methods=["GET", "POST"], endpoint="telegram_setup")
@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    owner = g.user["id"]
    setup = request.endpoint == "telegram_setup"
    bot_username = telegram_username()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "name":
            name = request.form.get("display_name", "").strip()
            if not 1 <= len(name) <= 50:
                flash("Имя должно содержать от 1 до 50 символов.", "error")
            else:
                get_db().execute("UPDATE users SET display_name = %s WHERE id = %s", (name, owner))
                flash("Имя сохранено.", "success")
            return redirect(url_for("profile"))
        if action == "avatar":
            photo = request.files.get("avatar")
            if not photo:
                flash("Выберите фото в формате JPEG или PNG.", "error")
            else:
                try:
                    avatar = _clean_image(photo, avatar=True)
                except ValueError as error:
                    flash(str(error), "error")
                else:
                    get_db().execute("UPDATE users SET avatar = %s WHERE id = %s", (avatar, owner))
                    flash("Фото профиля обновлено.", "success")
            return redirect(url_for("profile", photo=1))
        if action == "remove_avatar":
            get_db().execute("UPDATE users SET avatar = NULL WHERE id = %s", (owner,))
            flash("Фото профиля удалено.", "success")
            return redirect(url_for("profile"))
        if action == "withdraw_advertising":
            get_db().execute(
                """UPDATE user_consents SET withdrawn_at = now()
                    WHERE user_id = %s AND purpose = 'advertising' AND withdrawn_at IS NULL""",
                (owner,),
            )
            flash("Согласие на рекламные сообщения отозвано.", "success")
            return redirect(url_for("profile"))
        if action == "telegram_disconnect":
            with get_db().transaction():
                get_db().execute("UPDATE users SET telegram_chat_id=NULL WHERE id=%s", (owner,))
                get_db().execute("DELETE FROM telegram_links WHERE user_id=%s", (owner,))
                get_db().execute("DELETE FROM telegram_notifications WHERE user_id=%s", (owner,))
                get_db().execute(
                    """UPDATE user_consents SET withdrawn_at=now()
                        WHERE user_id=%s AND purpose='advertising' AND withdrawn_at IS NULL""", (owner,),
                )
            session.pop("telegram_link", None)
            flash("Telegram отключён.", "success")
            return redirect(url_for("profile", _anchor="profile-telegram"))
        if not app.config["TELEGRAM_ENABLED"]:
            abort(400)
        if action == "preferences":
            get_db().execute("UPDATE users SET telegram_messages=%s, telegram_draw=%s WHERE id=%s",
                             (request.form.get("telegram_messages") == "on",
                              request.form.get("telegram_draw") == "on", owner))
            flash("Настройки уведомлений сохранены.", "success")
        elif action in ("telegram_begin", "telegram_open") and bot_username and not g.user["telegram_chat_id"]:
            token = issue_link(get_db(), app.secret_key, owner)
            if token:
                session["telegram_link"] = {"token": token, "expires": time() + 600}
            elif action == "telegram_open":
                pending = session.get("telegram_link", {})
                if pending.get("expires", 0) > time():
                    token = pending["token"]
            if token and action == "telegram_open":
                return redirect(bot.link(token) if bot.username else bot.link(token, bot_username))
            if not token:
                flash("Новую ссылку можно создать через 15 секунд.", "warning")
        elif action == "telegram_confirm" and not g.user["telegram_chat_id"]:
            try:
                confirmed = confirm_link(get_db(), app.secret_key, owner, request.form.get("code", "").strip())
            except psycopg.errors.UniqueViolation:
                flash("Этот Telegram уже связан с другим аккаунтом.", "error")
            else:
                if confirmed:
                    session.pop("telegram_link", None)
                    flash("Telegram подтверждён.", "success")
                else:
                    flash("Код неверен или истёк. Проверьте его или создайте новую ссылку.", "error")
        else:
            abort(400)
        return redirect(url_for("telegram_setup") if setup else url_for("profile", _anchor="profile-telegram"))

    advertising_consent = query_one(
        """SELECT id FROM user_consents WHERE user_id=%s AND purpose='advertising'
            AND version=%s AND withdrawn_at IS NULL""", (owner, LEGAL_VERSION),
    )
    response = app.make_response(render_template(
        "telegram_setup.html" if setup else "profile.html",
        bot_username=bot_username, bot_url=f"https://t.me/{bot_username or 'PochtaSantyBot'}",
        advertising_consent=advertising_consent,
    ))
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/profile/avatar")
@login_required
def profile_avatar():
    row = query_one("SELECT avatar FROM users WHERE id = %s", (g.user["id"],))
    if not row or not row["avatar"]:
        abort(404)
    response = send_file(BytesIO(row["avatar"]), mimetype="image/jpeg")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Вы вышли. До встречи под ёлкой!", "success")
    return redirect(url_for("login"))


# --------------------------------------------------------------------------- #
# Группы
# --------------------------------------------------------------------------- #

@app.route("/", methods=["GET", "POST"])
@login_required
def index():
    invite_value = ""
    invite_error = None
    if request.method == "POST":
        invite_value = request.form.get("invite_url", "").strip()
        token = pasted_invite_token(invite_value) if len(invite_value) <= 512 else None
        if token and load_invitation(token):
            return redirect(url_for("join", invite_token=token))
        invite_error = ("Приглашение не найдено. Проверьте ссылку у организатора." if token else
                        "Вставьте полную ссылку-приглашение с сайта «Тайный Санта».")
    groups = query_all(
        """SELECT gr.id, gr.title, gr.budget, gr.exchange_date, gr.status,
                  gr.owner_id = %s AS is_owner,
                  (SELECT COUNT(*) FROM memberships mm WHERE mm.group_id = gr.id) AS members
             FROM "groups" gr
             JOIN memberships m ON m.group_id = gr.id
            WHERE m.user_id = %s
            ORDER BY gr.exchange_date, gr.id""",
        (g.user["id"], g.user["id"]),
    )
    return render_template("index.html", groups=groups, invite_value=invite_value,
                           invite_error=invite_error), 422 if invite_error else 200


def read_pickup_coords(field="pickup_coords"):
    value = request.form.get(field, "")
    if not value:
        return ""
    if not re.fullmatch(r"-?[0-9]{1,2}(?:\.[0-9]{1,6})?,-?[0-9]{1,3}(?:\.[0-9]{1,6})?", value):
        abort(400)
    lat, lon = map(float, value.split(","))
    if abs(lat) > 85.051129 or abs(lon) > 180:
        abort(400)
    return value


def read_provider_points():
    points = {}
    for provider in PROVIDERS:
        address = request.form.get(f"{provider}_address", "").strip()
        coords = read_pickup_coords(f"{provider}_coords")
        if len(address) > MAX_PICKUP_POINT:
            abort(400)
        if address or coords:
            points[provider] = {"address": address, "coords": coords}
    return points


@app.get("/pickup-points/<provider>")
@login_required
def pickup_catalog(provider):
    if provider not in PROVIDERS:
        abort(404)
    try:
        west, south, east, north = (round(float(v), 4) for v in request.args.get("bbox", "").split(","))
    except ValueError:
        abort(400)
    if not (-180 <= west < east <= 180 and -85.1 <= south < north <= 85.1
            and east - west <= 1 and north - south <= 1):
        abort(400)
    try:
        return {"points": find_points(provider, (west, south, east, north), int(time()) // 600)}
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        return {"error": "Каталог временно недоступен."}, 503


@app.route("/groups/new", methods=["GET", "POST"])
@login_required
def group_new():
    form = {"title": "", "budget": "", "exchange_date": "", "wishes": "", "pickup_point": ""}
    if request.method == "POST":
        form = {k: request.form.get(k, "").strip() for k in form}
        form["pickup_coords"] = read_pickup_coords()
        form["provider_points"] = read_provider_points()
        errors = []
        if not 1 <= len(form["title"]) <= 100:
            errors.append("Название: от 1 до 100 символов.")
        if form["budget"] and not BUDGET_PATTERN.fullmatch(form["budget"]):
            errors.append("Бюджет: введите целую сумму в рублях цифрами.")
        if len(form["wishes"]) > MAX_WISHES:
            errors.append(f"Пожелания: не длиннее {MAX_WISHES} символов.")
        if len(form["pickup_point"]) > MAX_PICKUP_POINT:
            errors.append(f"Адрес ПВЗ: не длиннее {MAX_PICKUP_POINT} символов.")
        try:
            ex_date = date.fromisoformat(form["exchange_date"])
            if ex_date < date.today():
                errors.append("Дата обмена не может быть в прошлом.")
        except ValueError:
            errors.append("Укажите корректную дату обмена.")

        if not errors:
            db = get_db()
            with db.transaction():
                cur = db.execute(
                    """INSERT INTO "groups" (owner_id, title, budget, exchange_date, invite_token)
                       VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                    (g.user["id"], form["title"], form["budget"],
                     ex_date.isoformat(), secrets.token_urlsafe(16)),
                )
                group_id = cur.fetchone()["id"]
                db.execute(
                    "INSERT INTO memberships (group_id, user_id, wishes, pickup_point, pickup_coords, provider_points) VALUES (%s, %s, %s, %s, %s, %s)",
                    (group_id, g.user["id"], form["wishes"], form["pickup_point"], form["pickup_coords"], Jsonb(form["provider_points"])),
                )
            flash("Игра создана! Отправьте друзьям ссылку-приглашение.", "success")
            return redirect(url_for("group_detail", group_id=group_id))
        for e in errors:
            flash(e, "error")
    return render_template("group_new.html", form=form, today=date.today().isoformat())


@app.route("/join/<invite_token>", methods=["GET", "POST"])
def join(invite_token):
    group = load_invitation(invite_token)
    if group is None:
        abort(404)

    if g.user is None:
        session["pending_invite"] = invite_token
        return render_template("join.html", group=group, wishes="")

    if query_one(
        "SELECT 1 FROM memberships WHERE group_id = %s AND user_id = %s",
        (group["id"], g.user["id"]),
    ):
        return redirect(url_for("group_detail", group_id=group["id"]))

    if group["status"] != "open":
        return render_template("join.html", group=group, wishes="")

    wishes = ""
    pickup_point = ""
    pickup_coords = ""
    provider_points = {}
    if request.method == "POST":
        wishes = request.form.get("wishes", "").strip()
        pickup_coords = read_pickup_coords()
        provider_points = read_provider_points()
        pickup_point = request.form.get("pickup_point", "").strip()
        if len(wishes) > MAX_WISHES:
            flash(f"Пожелания: не длиннее {MAX_WISHES} символов.", "error")
        elif len(pickup_point) > MAX_PICKUP_POINT:
            flash(f"Адрес ПВЗ: не длиннее {MAX_PICKUP_POINT} символов.", "error")
        else:
            db = get_db()
            try:
                with db.transaction():
                    # Повторная проверка статуса внутри транзакции:
                    # параллельная жеребьёвка не даст «проскочить».
                    cur = db.execute(
                        """INSERT INTO memberships (group_id, user_id, wishes, pickup_point, pickup_coords, provider_points)
                           SELECT id, %s, %s, %s, %s, %s FROM "groups" WHERE id = %s AND status = 'open' FOR UPDATE""",
                        (g.user["id"], wishes, pickup_point, pickup_coords, Jsonb(provider_points), group["id"]),
                    )
            except psycopg.errors.UniqueViolation:
                return redirect(url_for("group_detail", group_id=group["id"]))
            if cur.rowcount == 0:
                return redirect(url_for("join", invite_token=invite_token))
            flash(f"Вы в игре «{group['title']}»! 🎁", "success")
            return redirect(url_for("group_detail", group_id=group["id"]))
    return render_template("join.html", group=group, wishes=wishes, pickup_point=pickup_point, pickup_coords=pickup_coords, provider_points=provider_points)


@app.route("/groups/<int:group_id>")
@login_required
def group_detail(group_id):
    group = load_group_for_member(group_id)
    is_owner = group["owner_id"] == g.user["id"]
    members = query_all(
        """SELECT u.id, u.display_name
             FROM memberships m JOIN users u ON u.id = m.user_id
            WHERE m.group_id = %s
            ORDER BY lower(u.display_name COLLATE "C")""",
        (group_id,),
    )
    ctx = {"group": group, "is_owner": is_owner, "members": members,
           "min_members": MIN_MEMBERS}

    if group["status"] == "open":
        ctx["invite_url"] = url_for("join", invite_token=group["invite_token"], _external=True)
        if is_owner:
            ctx["exclusions"] = query_all(
                """SELECT e.id, ua.display_name AS a_name, ub.display_name AS b_name
                     FROM exclusions e
                     JOIN users ua ON ua.id = e.user_a_id
                     JOIN users ub ON ub.id = e.user_b_id
                    WHERE e.group_id = %s
                    ORDER BY e.id""",
                (group_id,),
            )
    else:
        # Только ТОТ, кому дарю я. Кто дарит мне — не запрашиваем вовсе.
        ctx["recipient"] = query_one(
            """SELECT u.display_name, m.wishes, m.pickup_point, m.pickup_coords, m.provider_points
                 FROM assignments a
                 JOIN users u ON u.id = a.recipient_id
                 JOIN memberships m ON m.group_id = a.group_id AND m.user_id = a.recipient_id
                WHERE a.group_id = %s AND a.santa_id = %s""",
            (group_id, g.user["id"]),
        )
        days_left = (date.fromisoformat(group["exchange_date"]) - date.today()).days
        ctx["days_left"] = days_left
        ctx["days_word"] = plural_ru(days_left, ("день", "дня", "дней"))
    return render_template("group.html", **ctx)


@app.route("/groups/<int:group_id>/pickup-point", methods=["POST"])
@login_required
def update_pickup_point(group_id):
    load_group_for_member(group_id)
    provider_points = Jsonb(read_provider_points()) if "provider_fields" in request.form else None
    pickup_coords = read_pickup_coords()
    pickup_point = request.form.get("pickup_point", "").strip()
    if len(pickup_point) > MAX_PICKUP_POINT:
        flash(f"Адрес ПВЗ: не длиннее {MAX_PICKUP_POINT} символов.", "error")
    else:
        get_db().execute(
            "UPDATE memberships SET pickup_point = %s, pickup_coords = %s, provider_points = COALESCE(%s, provider_points) WHERE group_id = %s AND user_id = %s",
            (pickup_point, pickup_coords, provider_points, group_id, g.user["id"]),
        )
        flash("Пункты выдачи сохранены.", "success")
    return redirect(url_for("group_detail", group_id=group_id))


@app.route("/groups/<int:group_id>/wishes", methods=["POST"])
@login_required
def update_wishes(group_id):
    group = load_group_for_member(group_id)
    if group["status"] != "open":
        flash("После жеребьёвки пожелания менять нельзя.", "warning")
        return redirect(url_for("group_detail", group_id=group_id))
    wishes = request.form.get("wishes", "").strip()
    if len(wishes) > MAX_WISHES:
        flash(f"Пожелания: не длиннее {MAX_WISHES} символов.", "error")
    else:
        get_db().execute(
            "UPDATE memberships SET wishes = %s WHERE group_id = %s AND user_id = %s",
            (wishes, group_id, g.user["id"]),
        )
        flash("Пожелания сохранены.", "success")
    return redirect(url_for("group_detail", group_id=group_id))


@app.route("/groups/<int:group_id>/exclusions", methods=["POST"])
@login_required
def add_exclusion(group_id):
    group = load_group_for_member(group_id)
    if not require_owner_open(group):
        return redirect(url_for("group_detail", group_id=group_id))
    try:
        a = int(request.form.get("user_a", ""))
        b = int(request.form.get("user_b", ""))
    except ValueError:
        abort(400)
    if a == b:
        flash("Выберите двух разных участников.", "error")
        return redirect(url_for("group_detail", group_id=group_id))

    count = query_one(
        "SELECT COUNT(*) AS c FROM memberships WHERE group_id = %s AND user_id IN (%s, %s)",
        (group_id, a, b),
    )["c"]
    if count != 2:
        abort(400)
    a, b = min(a, b), max(a, b)
    try:
        get_db().execute(
            "INSERT INTO exclusions (group_id, user_a_id, user_b_id) VALUES (%s, %s, %s)",
            (group_id, a, b),
        )
        flash("Исключение добавлено.", "success")
    except psycopg.errors.UniqueViolation:
        flash("Такое исключение уже есть.", "info")
    return redirect(url_for("group_detail", group_id=group_id))


@app.route("/groups/<int:group_id>/exclusions/<int:exclusion_id>/delete", methods=["POST"])
@login_required
def delete_exclusion(group_id, exclusion_id):
    group = load_group_for_member(group_id)
    if require_owner_open(group):
        get_db().execute(
            "DELETE FROM exclusions WHERE id = %s AND group_id = %s", (exclusion_id, group_id)
        )
        flash("Исключение удалено.", "success")
    return redirect(url_for("group_detail", group_id=group_id))


@app.route("/groups/<int:group_id>/draw", methods=["POST"])
@login_required
def draw(group_id):
    group = load_group_for_member(group_id)
    if group["owner_id"] != g.user["id"]:
        abort(403)

    db = get_db()
    result = None
    with db.transaction():
        # Блокируем строку группы до завершения транзакции,
        # чтобы никто не вступил и жеребьёвка не прошла дважды.
        status = db.execute('SELECT status FROM "groups" WHERE id = %s FOR UPDATE', (group_id,)).fetchone()
        if status["status"] != "open":
            result = "already"
        else:
            member_ids = [r["user_id"] for r in db.execute(
                "SELECT user_id FROM memberships WHERE group_id = %s", (group_id,))]
            if len(member_ids) < MIN_MEMBERS:
                result = "few"
            else:
                excluded = {frozenset((r["user_a_id"], r["user_b_id"])) for r in db.execute(
                    "SELECT user_a_id, user_b_id FROM exclusions WHERE group_id = %s", (group_id,))}
                pairs = build_cycle(member_ids, excluded)
                if pairs is None:
                    result = "impossible"
                else:
                    db.cursor().executemany(
                        "INSERT INTO assignments (group_id, santa_id, recipient_id) VALUES (%s, %s, %s)",
                        [(group_id, s, r) for s, r in pairs],
                    )
                    db.execute(
                        """UPDATE "groups" SET status = 'drawn' WHERE id = %s AND status = 'open'""",
                        (group_id,),
                    )
                    if app.config["TELEGRAM_ENABLED"]:
                        db.execute(
                            """INSERT INTO telegram_notifications (user_id, group_id, destination)
                               SELECT id, %s, 'group_detail' FROM users
                                WHERE id = ANY(%s) AND telegram_chat_id IS NOT NULL AND telegram_draw
                               ON CONFLICT DO NOTHING""",
                            (group_id, member_ids),
                        )
                    result = "ok"

    messages = {
        "ok": ("Жеребьёвка проведена! Участники могут открыть свои конверты.", "success"),
        "already": ("Жеребьёвка уже была проведена.", "warning"),
        "few": (f"Нужно минимум {MIN_MEMBERS} участника.", "warning"),
        "impossible": ("Невозможно с такими исключениями.", "error"),
    }
    flash(*messages[result])
    return redirect(url_for("group_detail", group_id=group_id))


# --------------------------------------------------------------------------- #
# Чаты. Собеседник определяется по (group_id, текущий пользователь, роль) —
# никаких id собеседника в URL, формах или HTML.
# --------------------------------------------------------------------------- #

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000


def _clean_image(upload, *, avatar=False):
    raw = upload.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Можно отправить изображение размером до 8 МБ.")
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG")) as img:
            if img.width * img.height > MAX_IMAGE_PIXELS:
                raise ValueError("Выберите изображение до 16 мегапикселей.")
            if getattr(img, "is_animated", False):
                raise ValueError("Выберите статичное изображение.")
            fmt = img.format
            upright = ImageOps.exif_transpose(img)
            mode = "RGBA" if fmt == "PNG" and upright.has_transparency_data else "RGB"
            clean = upright.convert("RGB" if avatar else mode)
            if avatar:
                clean = ImageOps.fit(clean, (384, 384), method=Image.Resampling.LANCZOS)
                fmt = "JPEG"
            clean.info.clear()
            output = BytesIO()
            clean.save(output, format=fmt, **({"quality": 95} if fmt == "JPEG" else {}))
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Не удалось прочитать изображение. Выберите PNG или JPEG.") from exc
    if output.tell() > MAX_IMAGE_BYTES:
        raise ValueError("Изображение после обработки превышает 8 МБ. Уменьшите его размер.")
    return output.getvalue()


def _send_message(group_id, santa_id, recipient_id, from_santa):
    text = request.form.get("text", "").strip()
    upload = request.files.get("image")
    if len(text) > MAX_MESSAGE:
        flash(f"Сообщение не длиннее {MAX_MESSAGE} символов.", "error")
        return
    if not text and not upload:
        flash("Введите сообщение или прикрепите изображение.", "error")
        return
    try:
        image = _clean_image(upload) if upload else None
    except ValueError as exc:
        flash(str(exc), "error")
        return
    db = get_db()
    with db.transaction():
        db.execute(
            """INSERT INTO messages (group_id, santa_id, recipient_id, from_santa, text, image)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (group_id, santa_id, recipient_id, from_santa, text, image),
        )
        if app.config["TELEGRAM_ENABLED"]:
            target, chat = (recipient_id, "chat_santa") if from_santa else (santa_id, "chat_recipient")
            db.execute(
                """INSERT INTO telegram_notifications (user_id, group_id, destination)
                   SELECT id, %s, %s FROM users WHERE id = %s AND telegram_chat_id IS NOT NULL AND telegram_messages
                   ON CONFLICT (user_id, group_id, destination) DO UPDATE
                   SET queued_at = now(), available_at = now(), attempts = 0, done = FALSE
                   WHERE telegram_notifications.done AND telegram_notifications.queued_at <= now() - interval '15 minutes'""",
                (group_id, chat, target),
            )


def deliver_notification():
    task = query_one(
        """WITH due AS (
               SELECT user_id, group_id, destination FROM telegram_notifications
                WHERE NOT done AND available_at <= now()
                ORDER BY available_at LIMIT 1 FOR UPDATE SKIP LOCKED
           )
           UPDATE telegram_notifications q
              SET attempts = attempts + 1, available_at = now() + interval '2 minutes'
             FROM due WHERE (q.user_id, q.group_id, q.destination) = (due.user_id, due.group_id, due.destination)
          RETURNING q.user_id, q.group_id, q.destination, q.attempts"""
    )
    if task is None:
        return False
    is_draw = task["destination"] == "group_detail"
    target = query_one(
        """SELECT telegram_chat_id FROM users WHERE id=%s
            AND CASE WHEN %s THEN telegram_draw ELSE telegram_messages END""",
        (task["user_id"], is_draw),
    )
    delivered = True
    retry_delay = 0
    if target and target["telegram_chat_id"] and task["attempts"] <= 5:
        path = app.url_map.bind("localhost").build(task["destination"], {"group_id": task["group_id"]})
        text = "Жеребьёвка прошла! В игре вас ждёт конверт с именем получателя." if is_draw else "У вас новое сообщение в Тайном Санте."
        try:
            bot.send(target["telegram_chat_id"], text, url=f"{bot.origin}{path}" if bot.origin else None,
                     label="Открыть игру" if is_draw else "Открыть чат")
        except TelegramError as error:
            delivered = error.status == 403
            retry_delay = max(error.retry_after, 5 * 2 ** (task["attempts"] - 1))
            app.logger.warning("Уведомление Telegram не доставлено (попытка %s, HTTP %s).",
                               task["attempts"], error.status or "—")

    get_db().execute(
        """UPDATE telegram_notifications SET done=%s, available_at=now() + make_interval(secs => %s)
            WHERE user_id=%s AND group_id=%s AND destination=%s AND attempts=%s""",
        (delivered or task["attempts"] >= 5, retry_delay, task["user_id"], task["group_id"], task["destination"], task["attempts"]),
    )
    return True


def notification_worker():
    while True:
        try:
            with app.app_context():
                if deliver_notification():
                    continue
            sleep(1)
        except psycopg.OperationalError:
            app.logger.warning("Очередь Telegram временно недоступна.")
            sleep(3)


@app.cli.command("telegram-check")
def telegram_check():
    if not bot.enabled:
        raise RuntimeError("Настройте токен или ретранслятор Telegram.")
    username = bot.identity()
    pending_webhook = bool(bot.call("getWebhookInfo", {}).get("url"))
    print(f"Telegram отвечает. Бот @{username}. Прокси: {'включён' if bot.proxy else 'нет'}. Ретранслятор: {'да' if bot.relay else 'нет'}.", flush=True)
    if pending_webhook:
        raise RuntimeError("Для long polling отключите webhook этого бота.")


@app.cli.command("telegram-worker")
def telegram_worker():
    if not bot.enabled:
        raise RuntimeError("Настройте токен или ретранслятор Telegram.")
    while True:
        try:
            username = bot.identity()
            if bot.bot_id is not None:
                with app.app_context():
                    get_db().execute(
                        """INSERT INTO telegram_bot_identity (bot_id, username) VALUES (%s, %s)
                           ON CONFLICT (bot_id) DO UPDATE SET username=EXCLUDED.username""",
                        (bot.bot_id, username),
                    )
            break
        except TelegramError as error:
            if error.status in (401, 404):
                raise RuntimeError("Telegram отклонил токен бота.") from None
            app.logger.warning("Не удалось подключиться к Telegram (HTTP %s).", error.status or "—")
            sleep(max(3, error.retry_after))
        except psycopg.OperationalError:
            app.logger.warning("База Telegram временно недоступна.")
            sleep(3)
    print(f"Telegram подключён. Бот @{username}. Прокси: {'включён' if bot.proxy else 'нет'}. Ретранслятор: {'да' if bot.relay else 'нет'}.", flush=True)
    sender = Thread(target=notification_worker, name="telegram-notifications", daemon=True)
    sender.start()
    offset = 0
    while sender.is_alive():
        try:
            for update in bot.updates(offset):
                with app.app_context():
                    try:
                        start_link(get_db(), app.secret_key, bot, update.get("message", {}))
                    except TelegramError:
                        app.logger.warning("Telegram не принял ответ бота. Пользователь может повторить запрос.")
                offset = update["update_id"] + 1
        except TelegramError as error:
            if error.status == 409:
                app.logger.warning("Конфликт Telegram. Проверьте webhook и запущен ли второй процесс для этого бота.")
            else:
                app.logger.warning("Long polling Telegram временно недоступен (HTTP %s).", error.status or "—")
            sleep(max(3, error.retry_after))
        except psycopg.OperationalError:
            app.logger.warning("База Telegram временно недоступна.")
            sleep(3)
    raise RuntimeError("Обработчик очереди Telegram остановился.")


@app.get("/groups/<int:group_id>/chat/images/<int:message_id>")
@login_required
def chat_image(group_id, message_id):
    group = load_group_for_member(group_id)
    if group["status"] != "drawn":
        abort(404)
    row = query_one(
        """SELECT m.image FROM messages m
             JOIN assignments a USING (group_id, santa_id, recipient_id)
            WHERE m.group_id = %s AND m.id = %s AND m.image IS NOT NULL
              AND %s IN (m.santa_id, m.recipient_id)""",
        (group_id, message_id, g.user["id"]),
    )
    if not row:
        abort(404)
    data = row["image"]
    mime = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
    response = send_file(BytesIO(data), mimetype=mime)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _require_drawn(group):
    if group["status"] != "drawn":
        flash("Чаты откроются после жеребьёвки.", "info")
        return False
    return True


@app.route("/groups/<int:group_id>/chat/recipient", methods=["GET", "POST"])
@login_required
def chat_recipient(group_id):
    """Я — Санта, пишу своему подопечному."""
    group = load_group_for_member(group_id)
    if not _require_drawn(group):
        return redirect(url_for("group_detail", group_id=group_id))
    me = g.user["id"]
    row = query_one(
        """SELECT a.recipient_id, u.display_name
             FROM assignments a JOIN users u ON u.id = a.recipient_id
            WHERE a.group_id = %s AND a.santa_id = %s""",
        (group_id, me),
    )
    if row is None:
        abort(404)

    if request.method == "POST":
        _send_message(group_id, me, row["recipient_id"], 1)
        return redirect(url_for("chat_recipient", group_id=group_id))

    rows = query_all(
        """SELECT id, from_santa, text, created_at, image IS NOT NULL AS has_image FROM messages
            WHERE group_id = %s AND santa_id = %s AND recipient_id = %s
            ORDER BY id""",
        (group_id, me, row["recipient_id"]),
    )
    msgs = [{**r, "mine": bool(r["from_santa"]),
             "author": "Я (Тайный Санта)" if r["from_santa"] else row["display_name"]} for r in rows]
    return render_template(
        "chat.html", group=group, messages=msgs,
        heading=f"Чат с подопечным: {row['display_name']}",
        hint=f"{row['display_name']} видит вас как «Тайный Санта». Не выдайте себя!",
        action=url_for("chat_recipient", group_id=group_id),
    )


@app.route("/groups/<int:group_id>/chat/santa", methods=["GET", "POST"])
@login_required
def chat_santa(group_id):
    """Я — подопечный, пишу своему (анонимному) Санте."""
    group = load_group_for_member(group_id)
    if not _require_drawn(group):
        return redirect(url_for("group_detail", group_id=group_id))
    me = g.user["id"]
    # santa_id остаётся только в этой функции и никогда не уходит в шаблон.
    row = query_one(
        "SELECT santa_id FROM assignments WHERE group_id = %s AND recipient_id = %s",
        (group_id, me),
    )
    if row is None:
        abort(404)
    santa_id = row["santa_id"]

    if request.method == "POST":
        _send_message(group_id, santa_id, me, 0)
        return redirect(url_for("chat_santa", group_id=group_id))

    rows = query_all(
        """SELECT id, from_santa, text, created_at, image IS NOT NULL AS has_image FROM messages
            WHERE group_id = %s AND santa_id = %s AND recipient_id = %s
            ORDER BY id""",
        (group_id, santa_id, me),
    )
    msgs = [{**r, "mine": not r["from_santa"],
             "author": "Тайный Санта 🎅" if r["from_santa"] else "Я"} for r in rows]
    return render_template(
        "chat.html", group=group, messages=msgs,
        heading="Чат с моим Тайным Сантой",
        hint="Имя вашего Санты скрыто. Можно задать вопрос или уточнить пожелания.",
        action=url_for("chat_santa", group_id=group_id),
    )


@app.route("/healthz")
def healthz():
    """Для healthcheck контейнера: приложение живо и база отвечает."""
    get_db().execute("SELECT 1").fetchone()
    return {"status": "ok"}


# --------------------------------------------------------------------------- #
# Ошибки
# --------------------------------------------------------------------------- #

@app.errorhandler(413)
def too_large(_exc):
    return render_template("error.html", code=413, message="Слишком большой запрос. Выберите изображение до 8 МБ."), 413


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, message="Страница не найдена."), 404


@app.errorhandler(403)
def forbidden(_e):
    return render_template("error.html", code=403, message="Недостаточно прав."), 403


@app.errorhandler(400)
def bad_request(_e):
    return render_template("error.html", code=400, message="Некорректный запрос."), 400


@app.errorhandler(CSRFError)
def csrf_error(_e):
    return render_template(
        "error.html", code=400,
        message="Форма устарела (CSRF). Обновите страницу и попробуйте снова.",
    ), 400


# Таблицы создаются при первом запуске (и при импорте из WSGI на PythonAnywhere).
init_db()

if __name__ == "__main__":
    app.run(debug=True)
