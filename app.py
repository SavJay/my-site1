import os
import csv
import io
import uuid
from datetime import datetime
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, flash, send_file, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from sqlalchemy import or_

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-before-deploying")
db_url = os.environ.get("DATABASE_URL", "sqlite:///collector.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
elif db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = os.environ.get("UPLOAD_FOLDER", os.path.join(app.root_path, "uploads"))
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Сначала войдите в аккаунт."
csrf = CSRFProtect(app)

ROLE_DESCRIPTIONS = {
    "owner": "Добавляет предметы, редактирует карточки, управляет категориями и экспортирует каталог.",
    "guest": "Просматривает каталог и карточки, ищет и фильтрует предметы.",
    "admin": "Управляет категориями и пользователями, назначает роли и удаляет предметы.",
    "archivist": "Редактирует описания и атрибуты предметов, загружает фотографии и меняет статус."
}
ROLE_NAMES = {
    "owner": "Владелец коллекции",
    "guest": "Гость",
    "admin": "Администратор",
    "archivist": "Архивариус"
}

class Role(db.Model):
    __tablename__ = "Roles"
    role_id = db.Column(db.Integer, primary_key=True)
    role_name = db.Column(db.String(32), unique=True, nullable=False)
    description = db.Column(db.String(300), nullable=False)

class User(UserMixin, db.Model):
    __tablename__ = "Users"
    user_id = db.Column(db.Integer, primary_key=True)
    login = db.Column(db.String(64), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    role_links = db.relationship("UserRole", backref="user", cascade="all, delete-orphan")
    @property
    def id(self):
        return str(self.user_id)
    @property
    def role(self):
        return self.role_links[0].role.role_name if self.role_links else "guest"
    @property
    def role_label(self):
        return ROLE_NAMES.get(self.role, "Гость")
    def has_role(self, *roles):
        return self.role in roles

class UserRole(db.Model):
    __tablename__ = "User_Roles"
    user_role_id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("Users.user_id", ondelete="CASCADE"), nullable=False)
    role_id = db.Column(db.Integer, db.ForeignKey("Roles.role_id", ondelete="RESTRICT"), nullable=False)
    role = db.relationship("Role")
    __table_args__ = (db.UniqueConstraint("user_id", "role_id"),)

class Category(db.Model):
    __tablename__ = "Categories"
    category_id = db.Column(db.Integer, primary_key=True)
    category_name = db.Column(db.String(100), nullable=False, unique=True)
    description = db.Column(db.Text)

class Item(db.Model):
    __tablename__ = "Items"
    item_id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey("Categories.category_id", ondelete="RESTRICT"), nullable=False)
    title = db.Column(db.String(180), nullable=False)
    year = db.Column(db.Integer)
    description = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="В коллекции")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    category = db.relationship("Category")
    photos = db.relationship("Photo", backref="item", cascade="all, delete-orphan")

class Photo(db.Model):
    __tablename__ = "Photos"
    photo_id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("Items.item_id", ondelete="CASCADE"), nullable=False)
    file_path = db.Column(db.String(500), nullable=False)
    file_name = db.Column(db.String(255), nullable=False)

class ChangeHistory(db.Model):
    __tablename__ = "Change_History"
    change_id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("Items.item_id", ondelete="SET NULL"))
    user_id = db.Column(db.Integer, db.ForeignKey("Users.user_id", ondelete="SET NULL"))
    change_description = db.Column(db.String(300), nullable=False)
    field_name = db.Column(db.String(80))
    old_value = db.Column(db.Text)
    new_value = db.Column(db.Text)
    changed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    user = db.relationship("User")

@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None

def roles_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            if not current_user.has_role(*roles):
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator

def log_change(description, item=None, field=None, old=None, new=None):
    db.session.add(ChangeHistory(
        item_id=item.item_id if item else None,
        user_id=current_user.user_id if current_user.is_authenticated else None,
        change_description=description,
        field_name=field,
        old_value=str(old) if old is not None else None,
        new_value=str(new) if new is not None else None
    ))

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

@app.context_processor
def inject_globals():
    return {"ROLE_NAMES": ROLE_NAMES}

@app.route("/")
def index():
    query = request.args.get("q", "").strip()
    category_id = request.args.get("category", type=int)
    year = request.args.get("year", type=int)
    status = request.args.get("status", "").strip()
    items_query = Item.query.join(Category)
    if query:
        items_query = items_query.filter(or_(Item.title.ilike(f"%{query}%"), Item.description.ilike(f"%{query}%")))
    if category_id:
        items_query = items_query.filter(Item.category_id == category_id)
    if year:
        items_query = items_query.filter(Item.year == year)
    if status in {"В коллекции", "Продан", "Обменян"}:
        items_query = items_query.filter(Item.status == status)
    items = items_query.order_by(Item.created_at.desc()).all()
    categories = Category.query.order_by(Category.category_name).all()
    years = [r[0] for r in db.session.query(Item.year).filter(Item.year.isnot(None)).distinct().order_by(Item.year.desc()).all()]
    return render_template("index.html", items=items, categories=categories, years=years,
                           q=query, selected_category=category_id, selected_year=year, selected_status=status)

@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    if request.method == "POST":
        login = request.form.get("login", "").strip()
        password = request.form.get("password", "")
        if len(login) < 3 or len(login) > 64:
            flash("Логин должен содержать от 3 до 64 символов.", "error")
        elif len(password) < 8:
            flash("Пароль должен содержать не менее 8 символов.", "error")
        elif User.query.filter_by(login=login).first():
            flash("Такой логин уже занят.", "error")
        else:
            user = User(login=login, password_hash=generate_password_hash(password))
            db.session.add(user)
            db.session.flush()
            guest_role = Role.query.filter_by(role_name="guest").first()
            if guest_role is None:
                db.session.rollback()
                flash("Система ещё не инициализирована. Повторите позже.", "error")
                return redirect(url_for("register"))
            db.session.add(UserRole(user_id=user.user_id, role_id=guest_role.role_id))
            log_change(f"Зарегистрирован пользователь {login}")
            db.session.commit()
            flash("Аккаунт создан. По умолчанию назначена роль «Гость».", "success")
            return redirect(url_for("login"))
    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    if request.method == "POST":
        user = User.query.filter_by(login=request.form.get("login", "").strip()).first()
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            login_user(user)
            flash(f"Вы вошли как {user.login}.", "success")
            return redirect(url_for("index"))
        flash("Неверный логин или пароль.", "error")
    return render_template("auth.html", mode="login")

@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("Вы вышли из аккаунта.", "success")
    return redirect(url_for("index"))

@app.route("/item/new", methods=["GET", "POST"])
@login_required
@roles_required("owner")
def item_new():
    categories = Category.query.order_by(Category.category_name).all()
    if not categories:
        flash("Сначала администратор или владелец должен создать категорию.", "error")
        return redirect(url_for("index"))
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        category = db.session.get(Category, request.form.get("category_id", type=int))
        year = request.form.get("year", type=int)
        if not title or not category:
            flash("Укажите название и категорию.", "error")
        elif year is not None and not 0 <= year <= 2100:
            flash("Проверьте год.", "error")
        else:
            item = Item(title=title, category=category, year=year,
                        description=request.form.get("description", "").strip(),
                        status="В коллекции")
            db.session.add(item)
            db.session.flush()
            log_change("Создана карточка предмета", item, "Карточка", None, title)
            photo = request.files.get("photo")
            if photo and photo.filename:
                if not allowed_file(photo.filename):
                    db.session.rollback()
                    flash("Разрешены изображения JPG, PNG и WEBP.", "error")
                    return redirect(url_for("item_new"))
                os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
                safe_name = secure_filename(photo.filename)
                stored = f"{uuid.uuid4().hex}_{safe_name}"
                photo.save(os.path.join(app.config["UPLOAD_FOLDER"], stored))
                db.session.add(Photo(item_id=item.item_id, file_path=stored, file_name=safe_name))
                log_change("Добавлена фотография", item, "Фотография", None, safe_name)
            db.session.commit()
            flash("Предмет добавлен в каталог.", "success")
            return redirect(url_for("item_detail", item_id=item.item_id))
    return render_template("item_form.html", item=None, categories=categories)

@app.route("/item/<int:item_id>")
def item_detail(item_id):
    item = db.get_or_404(Item, item_id)
    history = []
    if current_user.is_authenticated and current_user.has_role("owner", "archivist", "admin"):
        history = ChangeHistory.query.filter_by(item_id=item_id).order_by(ChangeHistory.changed_at.desc()).all()
    return render_template("detail.html", item=item, history=history)

@app.route("/item/<int:item_id>/edit", methods=["GET", "POST"])
@login_required
@roles_required("owner", "archivist")
def item_edit(item_id):
    item = db.get_or_404(Item, item_id)
    categories = Category.query.order_by(Category.category_name).all()
    if request.method == "POST":
        changes = [
            ("title", "Название", item.title, request.form.get("title", "").strip()),
            ("category_id", "Категория", item.category.category_name,
             (db.session.get(Category, request.form.get("category_id", type=int)).category_name
              if db.session.get(Category, request.form.get("category_id", type=int)) else item.category.category_name)),
            ("year", "Год", item.year, request.form.get("year", type=int)),
            ("description", "Описание", item.description, request.form.get("description", "").strip()),
            ("status", "Статус", item.status, request.form.get("status", "В коллекции"))
        ]
        for key, label, old, new in changes:
            if old != new:
                log_change(f"Изменено поле «{label}»", item, label, old, new)
        selected_category = db.session.get(Category, request.form.get("category_id", type=int))
        if not selected_category:
            db.session.rollback()
            flash("Выберите существующую категорию.", "error")
            return redirect(url_for("item_edit", item_id=item_id))
        item.title = request.form.get("title", "").strip()
        item.category_id = selected_category.category_id
        item.year = request.form.get("year", type=int)
        item.description = request.form.get("description", "").strip()
        item.status = request.form.get("status", "В коллекции")
        if not item.title or item.status not in {"В коллекции", "Продан", "Обменян"}:
            db.session.rollback()
            flash("Проверьте название и статус предмета.", "error")
            return redirect(url_for("item_edit", item_id=item_id))
        photo = request.files.get("photo")
        if photo and photo.filename:
            if not allowed_file(photo.filename):
                db.session.rollback()
                flash("Разрешены изображения JPG, PNG и WEBP.", "error")
                return redirect(url_for("item_edit", item_id=item_id))
            os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
            safe_name = secure_filename(photo.filename)
            stored = f"{uuid.uuid4().hex}_{safe_name}"
            photo.save(os.path.join(app.config["UPLOAD_FOLDER"], stored))
            db.session.add(Photo(item_id=item.item_id, file_path=stored, file_name=safe_name))
            log_change("Добавлена фотография", item, "Фотография", None, safe_name)
        db.session.commit()
        flash("Карточка обновлена.", "success")
        return redirect(url_for("item_detail", item_id=item.item_id))
    return render_template("item_form.html", item=item, categories=categories)

@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    from flask import send_from_directory
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

@app.route("/item/<int:item_id>/delete", methods=["POST"])
@login_required
@roles_required("admin")
def item_delete(item_id):
    item = db.get_or_404(Item, item_id)
    title = item.title
    log_change(f"Удалена карточка «{title}»", item)
    db.session.delete(item)
    db.session.commit()
    flash("Предмет удалён.", "success")
    return redirect(url_for("index"))

@app.route("/categories", methods=["GET", "POST"])
@login_required
@roles_required("owner", "admin")
def categories():
    if request.method == "POST":
        name = request.form.get("category_name", "").strip()
        if name and not Category.query.filter_by(category_name=name).first():
            db.session.add(Category(category_name=name, description=request.form.get("description", "").strip()))
            log_change(f"Создана категория «{name}»")
            db.session.commit()
            flash("Категория добавлена.", "success")
        else:
            flash("Введите уникальное название категории.", "error")
        return redirect(url_for("categories"))
    return render_template("categories.html", categories=Category.query.order_by(Category.category_name).all())

@app.route("/categories/<int:category_id>/rename", methods=["POST"])
@login_required
@roles_required("owner", "admin")
def category_rename(category_id):
    category = db.get_or_404(Category, category_id)
    new_name = request.form.get("category_name", "").strip()
    if not new_name or Category.query.filter(Category.category_name == new_name, Category.category_id != category_id).first():
        flash("Название пустое или уже используется.", "error")
    else:
        old = category.category_name
        category.category_name = new_name
        log_change(f"Переименована категория", field="Категория", old=old, new=new_name)
        db.session.commit()
        flash("Категория переименована.", "success")
    return redirect(url_for("categories"))

@app.route("/categories/<int:category_id>/delete", methods=["POST"])
@login_required
@roles_required("admin", "owner")
def category_delete(category_id):
    category = db.get_or_404(Category, category_id)
    if Item.query.filter_by(category_id=category_id).first():
        flash("Нельзя удалить категорию, пока в ней есть предметы.", "error")
    else:
        name = category.category_name
        db.session.delete(category)
        log_change(f"Удалена категория «{name}»")
        db.session.commit()
        flash("Категория удалена.", "success")
    return redirect(url_for("categories"))

@app.route("/users")
@login_required
@roles_required("admin")
def users():
    return render_template("users.html", users=User.query.order_by(User.login).all())

@app.route("/users/<int:user_id>/role", methods=["POST"])
@login_required
@roles_required("admin")
def user_role(user_id):
    user = db.get_or_404(User, user_id)
    role_name = request.form.get("role")
    role = Role.query.filter_by(role_name=role_name).first()
    if not role:
        flash("Неизвестная роль.", "error")
    elif user.user_id == current_user.user_id and role_name != "admin":
        flash("Нельзя снять роль администратора с самого себя.", "error")
    else:
        old = user.role
        UserRole.query.filter_by(user_id=user.user_id).delete()
        db.session.add(UserRole(user_id=user.user_id, role_id=role.role_id))
        log_change(f"Изменена роль пользователя {user.login}", field="Роль", old=old, new=role_name)
        db.session.commit()
        flash("Роль обновлена.", "success")
    return redirect(url_for("users"))

@app.route("/history")
@login_required
@roles_required("owner", "archivist", "admin")
def history():
    rows = ChangeHistory.query.order_by(ChangeHistory.changed_at.desc()).limit(250).all()
    return render_template("history.html", rows=rows)

@app.route("/export.csv")
@login_required
@roles_required("owner")
def export_csv():
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["Название", "Категория", "Год выпуска/издания", "Описание", "Статус", "Дата создания", "Дата изменения"])
    for item in Item.query.join(Category).order_by(Item.title).all():
        writer.writerow([item.title, item.category.category_name, item.year or "", item.description or "",
                         item.status, item.created_at.strftime("%d.%m.%Y %H:%M"), item.updated_at.strftime("%d.%m.%Y %H:%M")])
    mem = io.BytesIO(output.getvalue().encode("utf-8-sig"))
    return send_file(mem, mimetype="text/csv; charset=utf-8", as_attachment=True, download_name="collector_catalog.csv")

@app.errorhandler(403)
def forbidden(_):
    return render_template("error.html", code=403, message="У вашей роли нет доступа к этому действию."), 403

@app.errorhandler(404)
def not_found(_):
    return render_template("error.html", code=404, message="Страница или предмет не найдены."), 404

@app.cli.command("init-db")
def init_db():
    """Создать таблицы и начальные роли/категории."""
    db.create_all()
    for role_name, description in ROLE_DESCRIPTIONS.items():
        if not Role.query.filter_by(role_name=role_name).first():
            db.session.add(Role(role_name=role_name, description=description))
    db.session.commit()
    if Category.query.count() == 0:
        for name in ["Книги", "Монеты", "Виниловые диски"]:
            db.session.add(Category(category_name=name))
        db.session.commit()
    print("База данных COLLECTOR инициализирована.")

@app.cli.command("create-admin")
def create_admin():
    """Создать администратора через переменные ADMIN_LOGIN и ADMIN_PASSWORD."""
    login = os.environ.get("ADMIN_LOGIN")
    password = os.environ.get("ADMIN_PASSWORD")
    if not login or not password or len(password) < 8:
        raise SystemExit("Задайте ADMIN_LOGIN и ADMIN_PASSWORD (не менее 8 символов).")
    if User.query.filter_by(login=login).first():
        raise SystemExit("Пользователь с таким логином уже существует.")
    role = Role.query.filter_by(role_name="admin").first()
    if not role:
        raise SystemExit("Сначала выполните flask init-db.")
    user = User(login=login, password_hash=generate_password_hash(password))
    db.session.add(user)
    db.session.flush()
    db.session.add(UserRole(user_id=user.user_id, role_id=role.role_id))
    db.session.commit()
    print(f"Администратор {login} создан.")

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        for role_name, description in ROLE_DESCRIPTIONS.items():
            if not Role.query.filter_by(role_name=role_name).first():
                db.session.add(Role(role_name=role_name, description=description))
        db.session.commit()
    app.run(debug=True)
