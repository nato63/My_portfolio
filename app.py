import hmac
import json
import os
import secrets
import uuid
from datetime import datetime
from functools import wraps
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    abort,
)
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-change-me")
database_url = os.environ.get("DATABASE_URL")
if os.environ.get("VERCEL") and not database_url:
    raise RuntimeError("DATABASE_URL must be configured for Vercel deployments.")
if database_url:
    if database_url.startswith("postgres://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix(
            "postgres://"
        )
    elif database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix(
            "postgresql://"
        )
app.config["SQLALCHEMY_DATABASE_URI"] = database_url or "sqlite:///portfolio.db"
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SUPABASE_URL"] = os.environ.get("SUPABASE_URL", "").rstrip("/")
app.config["SUPABASE_SERVICE_ROLE_KEY"] = os.environ.get(
    "SUPABASE_SERVICE_ROLE_KEY", ""
)
app.config["SUPABASE_STORAGE_BUCKET"] = os.environ.get(
    "SUPABASE_STORAGE_BUCKET", "project-images"
)

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "change-me-locally")

db = SQLAlchemy(app)


# ---------- Models ----------


class Project(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    tech = db.Column(db.String(200), nullable=False)
    github_url = db.Column(db.String(300))
    live_url = db.Column(db.String(300))
    image_filename = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def tech_list(self):
        return [t.strip() for t in self.tech.split(",") if t.strip()]

    def __repr__(self):
        return f"<Project {self.title}>"


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<Message {self.id} from {self.name}>"


# ---------- Admin helpers ----------


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def check_csrf():
    sent = request.form.get("csrf", "")
    if not hmac.compare_digest(sent, session.get("csrf", "")):
        abort(400)


def supabase_storage_enabled():
    return bool(
        app.config["SUPABASE_URL"] and app.config["SUPABASE_SERVICE_ROLE_KEY"]
    )


def project_image_url(image_filename):
    if supabase_storage_enabled():
        bucket = quote(app.config["SUPABASE_STORAGE_BUCKET"], safe="")
        filename = quote(image_filename, safe="/")
        return (
            f"{app.config['SUPABASE_URL']}/storage/v1/object/public/"
            f"{bucket}/{filename}"
        )
    return url_for("static", filename=f"uploads/{image_filename}")


def upload_project_image(image, image_filename, extension):
    if not supabase_storage_enabled():
        if os.environ.get("VERCEL"):
            raise RuntimeError("Supabase image storage is not configured.")
        upload_dir = os.path.join(app.static_folder, "uploads")
        os.makedirs(upload_dir, exist_ok=True)
        image.save(os.path.join(upload_dir, image_filename))
        return

    content_types = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }
    bucket = quote(app.config["SUPABASE_STORAGE_BUCKET"], safe="")
    filename = quote(image_filename, safe="/")
    request_url = (
        f"{app.config['SUPABASE_URL']}/storage/v1/object/{bucket}/{filename}"
    )
    storage_request = Request(
        request_url,
        data=image.stream.read(),
        headers={
            "Authorization": f"Bearer {app.config['SUPABASE_SERVICE_ROLE_KEY']}",
            "apikey": app.config["SUPABASE_SERVICE_ROLE_KEY"],
            "Content-Type": content_types[extension],
        },
        method="POST",
    )
    with urlopen(storage_request, timeout=30):
        pass


def delete_project_image(image_filename):
    if supabase_storage_enabled():
        bucket = quote(app.config["SUPABASE_STORAGE_BUCKET"], safe="")
        request_url = f"{app.config['SUPABASE_URL']}/storage/v1/object/{bucket}"
        storage_request = Request(
            request_url,
            data=json.dumps({"prefixes": [image_filename]}).encode(),
            headers={
                "Authorization": f"Bearer {app.config['SUPABASE_SERVICE_ROLE_KEY']}",
                "apikey": app.config["SUPABASE_SERVICE_ROLE_KEY"],
                "Content-Type": "application/json",
            },
            method="DELETE",
        )
        with urlopen(storage_request, timeout=30):
            pass
        return

    image_path = os.path.join(app.static_folder, "uploads", image_filename)
    if os.path.isfile(image_path):
        os.remove(image_path)


app.jinja_env.globals["csrf_token"] = csrf_token
app.jinja_env.globals["project_image_url"] = project_image_url


# ---------- Public routes ----------


@app.route("/")
def home():
    featured_projects = Project.query.order_by(Project.created_at.desc()).limit(3).all()
    return render_template("index.html", projects=featured_projects)


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/projects")
def projects():
    all_projects = Project.query.order_by(Project.created_at.desc()).all()
    return render_template("projects.html", projects=all_projects)


@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        body = request.form.get("body", "").strip()

        # Spam trap: real users never see or fill this hidden field
        if request.form.get("website"):
            return redirect(url_for("contact"))

        if not name or not email or not body:
            flash("Please fill in all fields.", "error")
            return render_template("contact.html", name=name, email=email, body=body)

        if "@" not in email or len(body) > 2000:
            flash("Please enter a valid email and a shorter message.", "error")
            return render_template("contact.html", name=name, email=email, body=body)

        db.session.add(Message(name=name, email=email, body=body))
        db.session.commit()
        flash("Thanks! Your message has been sent.", "success")
        return redirect(url_for("contact"))

    return render_template("contact.html")


# ---------- Admin routes ----------


@app.route("/admin/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        password = request.form.get("password", "")
        if hmac.compare_digest(password, ADMIN_PASSWORD):
            session.clear()
            session["is_admin"] = True
            return redirect(url_for("admin"))
        flash("Wrong password.", "error")
    return render_template("login.html")


@app.route("/admin/logout", methods=["POST"])
@login_required
def logout():
    check_csrf()
    session.clear()
    flash("Logged out.", "success")
    return redirect(url_for("home"))


@app.route("/admin")
@login_required
def admin():
    all_projects = Project.query.order_by(Project.created_at.desc()).all()
    all_messages = Message.query.order_by(Message.created_at.desc()).all()
    return render_template("admin.html", projects=all_projects, messages=all_messages)


@app.route("/admin/projects/add", methods=["POST"])
@login_required
def add_project():
    check_csrf()
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    tech = request.form.get("tech", "").strip()
    github_url = request.form.get("github_url", "").strip() or None
    live_url = request.form.get("live_url", "").strip() or None
    image = request.files.get("image")

    if not title or not description or not tech:
        flash("Title, description and tech are required.", "error")
        return redirect(url_for("admin"))

    for url in (github_url, live_url):
        if url and not url.startswith(("http://", "https://")):
            flash("Links must start with http:// or https://", "error")
            return redirect(url_for("admin"))

    image_filename = None
    if image and image.filename:
        extension = os.path.splitext(image.filename)[1].lower()
        signatures = {
            ".jpg": lambda header: header.startswith(b"\xff\xd8\xff"),
            ".jpeg": lambda header: header.startswith(b"\xff\xd8\xff"),
            ".png": lambda header: header.startswith(b"\x89PNG\r\n\x1a\n"),
            ".webp": lambda header: header.startswith(b"RIFF") and header[8:12] == b"WEBP",
        }
        is_valid_image = signatures.get(extension)
        if not is_valid_image or not is_valid_image(image.stream.read(12)):
            flash("Upload a valid JPG, PNG or WebP image.", "error")
            return redirect(url_for("admin"))
        image.stream.seek(0)
        image_filename = f"{uuid.uuid4().hex}{extension}"
        try:
            upload_project_image(image, image_filename, extension)
        except (HTTPError, URLError, OSError, RuntimeError):
            app.logger.exception("Could not store project image")
            flash(
                "Could not store the image. Check the image storage configuration.",
                "error",
            )
            return redirect(url_for("admin"))

    db.session.add(
        Project(
            title=title,
            description=description,
            tech=tech,
            github_url=github_url,
            live_url=live_url,
            image_filename=image_filename,
        )
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        if image_filename and supabase_storage_enabled():
            try:
                delete_project_image(image_filename)
            except (HTTPError, URLError):
                app.logger.exception(
                    "Could not remove uploaded image after database failure"
                )
        raise
    flash("Project added.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/projects/<int:project_id>/delete", methods=["POST"])
@login_required
def delete_project(project_id):
    check_csrf()
    project = db.get_or_404(Project, project_id)
    image_filename = project.image_filename
    db.session.delete(project)
    db.session.commit()
    if image_filename and os.path.basename(image_filename) == image_filename:
        try:
            delete_project_image(image_filename)
        except (HTTPError, URLError, OSError):
            app.logger.exception("Could not remove deleted project's image")
            flash(
                "Project deleted, but its image could not be removed from storage.",
                "error",
            )
            return redirect(url_for("admin"))
    flash("Project deleted.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/messages/<int:message_id>/delete", methods=["POST"])
@login_required
def delete_message(message_id):
    check_csrf()
    db.session.delete(db.get_or_404(Message, message_id))
    db.session.commit()
    flash("Message deleted.", "success")
    return redirect(url_for("admin"))


# ---------- CLI ----------


@app.cli.command("seed")
def seed():
    """Add sample projects: flask --app app seed"""
    if Project.query.count() > 0:
        print("Projects already exist, skipping.")
        return
    db.session.add_all(
        [
            Project(
                title="Sample Project One",
                description="Replace this with a short description of what the project does.",
                tech="Python, Flask, SQLite",
                github_url="https://github.com/your-username/project-one",
            ),
        ]
    )
    db.session.commit()
    print("Added sample projects.")


with app.app_context():
    db.create_all()
    if "image_filename" not in {
        column["name"] for column in inspect(db.engine).get_columns("project")
    }:
        with db.engine.begin() as connection:
            connection.execute(text("ALTER TABLE project ADD COLUMN image_filename VARCHAR(100)"))


if __name__ == "__main__":
    app.run(debug=True)
