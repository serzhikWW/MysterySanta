"""Тайный Санта — Flask + PostgreSQL (без ORM)."""

import os
import random
import re
import secrets
from time import time
from http.client import HTTPException
from datetime import date, datetime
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
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE") == "1",
    WTF_CSRF_TIME_LIMIT=None,  # токен живёт столько же, сколько сессия
)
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
            "SELECT id, username, display_name FROM users WHERE id = %s", (uid,)
        )
        if g.user is None:
            session.clear()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.endpoint != "index":
                flash("Сначала войдите.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def login_user(user_id):
    """Ротация сессии при входе, но с сохранением ожидающего инвайта."""
    pending = session.get("pending_invite")
    session.clear()
    session["user_id"] = user_id
    if pending:
        session["pending_invite"] = pending


def redirect_after_auth(invite_token=None):
    session.pop("pending_invite", None)
    if invite_token:
        return redirect(url_for("join", invite_token=invite_token))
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

@app.route("/register", methods=["GET", "POST"])
def register():
    invite_token, invitation = auth_invitation()
    if g.user:
        return redirect_after_auth(invite_token)
    form = {"username": "", "display_name": ""}
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        display_name = request.form.get("display_name", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        form = {"username": username, "display_name": display_name}

        errors = []
        if not USERNAME_RE.match(username):
            errors.append("Логин: 3–30 символов, только латиница, цифры и «_».")
        if not 1 <= len(display_name) <= 50:
            errors.append("Имя: от 1 до 50 символов.")
        if len(password) < MIN_PASSWORD:
            errors.append(f"Пароль должен быть не короче {MIN_PASSWORD} символов.")
        if password != confirm:
            errors.append("Пароли не совпадают.")

        if not errors:
            try:
                cur = get_db().execute(
                    "INSERT INTO users (username, display_name, password_hash) VALUES (%s, %s, %s) RETURNING id",
                    (username, display_name, generate_password_hash(password)),
                )
            except psycopg.errors.UniqueViolation:
                errors.append("Такой логин уже занят.")
            else:
                login_user(cur.fetchone()["id"])
                flash(f"Добро пожаловать, {display_name}!", "celebrate-registration")
                return redirect_after_auth(invite_token)
        for e in errors:
            flash(e, "error")
    return render_template("register.html", form=form, invitation=invitation,
                           invite_token=invite_token)


@app.route("/login", methods=["GET", "POST"])
def login():
    invite_token, invitation = auth_invitation()
    if g.user:
        return redirect_after_auth(invite_token)
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = query_one(
            "SELECT id, password_hash FROM users WHERE lower(username COLLATE \"C\") = lower(%s COLLATE \"C\")", (username,)
        )
        ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
        if user and ok:
            login_user(user["id"])
            flash("", "celebrate-login")
            return redirect_after_auth(invite_token)
        flash("Неверный логин или пароль.", "error")
    return render_template("login.html", username=username, invitation=invitation,
                           invite_token=invite_token)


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


def _chat_image(upload):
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
            clean = upright.convert(mode)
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
        image = _chat_image(upload) if upload else None
    except ValueError as exc:
        flash(str(exc), "error")
        return
    get_db().execute(
        """INSERT INTO messages (group_id, santa_id, recipient_id, from_santa, text, image)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (group_id, santa_id, recipient_id, from_santa, text, image),
    )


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
