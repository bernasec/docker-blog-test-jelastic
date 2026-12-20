"""Blog simples: usuários se registram e publicam posts (Markdown). Sem comentários/votos."""
import os, re, secrets, sqlite3, unicodedata
from datetime import datetime, timezone
from functools import wraps

import markdown, nh3
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from markupsafe import Markup
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

# ---------- Config ----------
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "blog.db")
BLOG_NAME = os.environ.get("BLOG_NAME", "Meu Blog")
ALLOW_REGISTRATION = os.environ.get("ALLOW_REGISTRATION", "1") == "1"
PER_PAGE = 10


def load_secret():
    """SECRET_KEY via env; senão gera e persiste em /data (roda 1x por causa do gunicorn --preload)."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(DATA_DIR, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
        os.chmod(path, 0o600)
    with open(path) as f:
        return f.read().strip()


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # atrás do load balancer (SSL)
app.config.update(
    SECRET_KEY=load_secret(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    MAX_CONTENT_LENGTH=512 * 1024,
)

# ---------- Banco (SQLite; troque por Postgres quando precisar escalar) ----------
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created_at DESC);
"""
_c = sqlite3.connect(DB_PATH)
_c.execute("PRAGMA journal_mode=WAL")
_c.executescript(SCHEMA)
_c.close()


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn:
        conn.close()


# ---------- Helpers ----------
def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "post"


def unique_slug(title):
    base = slug = slugify(title)
    n = 2
    while db().execute("SELECT 1 FROM posts WHERE slug=?", (slug,)).fetchone():
        slug, n = f"{base}-{n}", n + 1
    return slug


def render_md(text):
    return nh3.clean(markdown.markdown(text, extensions=["fenced_code", "tables", "sane_lists"]))


@app.template_filter("md")
def md_filter(text):
    return Markup(render_md(text))


@app.template_filter("excerpt")
def excerpt_filter(text, n=280):
    plain = " ".join(nh3.clean(render_md(text), tags=set()).split())
    return plain if len(plain) <= n else plain[:n].rsplit(" ", 1)[0] + "…"


@app.template_filter("datefmt")
def datefmt(iso):
    return datetime.fromisoformat(iso).strftime("%d/%m/%Y")


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


@app.before_request
def protect_and_load_user():
    if request.method == "POST":
        sent, real = request.form.get("_csrf", ""), session.get("_csrf", "")
        if not real or not secrets.compare_digest(sent.encode(), real.encode()):
            abort(400)
    uid = session.get("uid")
    g.user = db().execute("SELECT id, username FROM users WHERE id=?", (uid,)).fetchone() if uid else None


@app.context_processor
def inject():
    return dict(user=g.get("user"), csrf_token=csrf_token, blog_name=BLOG_NAME, allow_reg=ALLOW_REGISTRATION)


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not g.user:
            flash("Entre para continuar.")
            return redirect(url_for("login"))
        return fn(*a, **kw)
    return wrapper


def get_own_post(slug):
    p = db().execute("SELECT * FROM posts WHERE slug=?", (slug,)).fetchone()
    if not p:
        abort(404)
    if p["user_id"] != g.user["id"]:
        abort(403)
    return p


def list_posts(page, where="", args=()):
    d = db()
    join = "FROM posts p JOIN users u ON u.id = p.user_id " + where
    total = d.execute("SELECT COUNT(*) " + join, args).fetchone()[0]
    rows = d.execute(
        "SELECT p.*, u.username " + join + " ORDER BY p.created_at DESC, p.id DESC LIMIT ? OFFSET ?",
        (*args, PER_PAGE, (page - 1) * PER_PAGE),
    ).fetchall()
    return rows, max(1, -(-total // PER_PAGE))


# ---------- Leitura (pública) ----------
@app.get("/")
def index():
    page = max(1, request.args.get("page", 1, type=int))
    posts, pages = list_posts(page)
    return render_template("index.html", posts=posts, page=page, pages=pages)


@app.get("/p/<slug>")
def post(slug):
    p = db().execute(
        "SELECT p.*, u.username FROM posts p JOIN users u ON u.id = p.user_id WHERE p.slug=?", (slug,)
    ).fetchone()
    if not p:
        abort(404)
    return render_template("post.html", p=p)


@app.get("/u/<username>")
def author(username):
    u = db().execute("SELECT id, username FROM users WHERE username=?", (username,)).fetchone()
    if not u:
        abort(404)
    page = max(1, request.args.get("page", 1, type=int))
    posts, pages = list_posts(page, "WHERE p.user_id = ?", (u["id"],))
    return render_template("index.html", posts=posts, page=page, pages=pages, heading=f"Posts de @{u['username']}")


@app.get("/healthz")
def healthz():
    db().execute("SELECT 1")
    return "ok"


# ---------- Auth ----------
@app.route("/register", methods=["GET", "POST"])
def register():
    if not ALLOW_REGISTRATION:
        abort(404)
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,30}", username):
            flash("Usuário: 3 a 30 caracteres (letras, números e _).")
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
            flash("E-mail inválido.")
        elif len(password) < 8 or len(password) > 200:
            flash("A senha precisa ter pelo menos 8 caracteres.")
        else:
            try:
                cur = db().execute(
                    "INSERT INTO users(username,email,password_hash,created_at) VALUES(?,?,?,?)",
                    (username, email, generate_password_hash(password), now()),
                )
                db().commit()
            except sqlite3.IntegrityError:
                flash("Usuário ou e-mail já cadastrado.")
            else:
                session.clear()
                session["uid"] = cur.lastrowid
                return redirect(url_for("new_post"))
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ident = request.form.get("username", "").strip()
        u = db().execute("SELECT * FROM users WHERE username=? OR email=?", (ident, ident)).fetchone()
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            session.clear()
            session["uid"] = u["id"]
            return redirect(url_for("index"))
        flash("Usuário ou senha incorretos.")
    return render_template("auth.html", mode="login")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# ---------- Escrita (só o autor) ----------
def read_post_form():
    title, body = request.form.get("title", "").strip(), request.form.get("body", "").strip()
    if not 3 <= len(title) <= 150:
        flash("O título precisa ter entre 3 e 150 caracteres.")
    elif not body or len(body) > 100_000:
        flash("O texto não pode ficar vazio (máx. 100 mil caracteres).")
    else:
        return title, body
    return None


@app.route("/new", methods=["GET", "POST"])
@login_required
def new_post():
    if request.method == "POST" and (data := read_post_form()):
        title, body = data
        slug, ts = unique_slug(title), now()
        db().execute(
            "INSERT INTO posts(user_id,title,slug,body,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (g.user["id"], title, slug, body, ts, ts),
        )
        db().commit()
        return redirect(url_for("post", slug=slug))
    return render_template("edit.html", p=request.form if request.method == "POST" else None)


@app.route("/p/<slug>/edit", methods=["GET", "POST"])
@login_required
def edit_post(slug):
    p = get_own_post(slug)
    if request.method == "POST" and (data := read_post_form()):
        db().execute("UPDATE posts SET title=?, body=?, updated_at=? WHERE id=?", (*data, now(), p["id"]))
        db().commit()
        return redirect(url_for("post", slug=slug))  # slug fica estável (permalink)
    return render_template("edit.html", p=request.form if request.method == "POST" else p)


@app.post("/p/<slug>/delete")
@login_required
def delete_post(slug):
    p = get_own_post(slug)
    db().execute("DELETE FROM posts WHERE id=?", (p["id"],))
    db().commit()
    return redirect(url_for("index"))


@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(400)
def error(e):
    return render_template("error.html", e=e), e.code


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 8080)))
