import io
import os
import base64
import sqlite3
from datetime import datetime
from functools import wraps

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dac-caoh2-secret-key-2026")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "dac_sim.db")

# الكتل المولية (g/mol)
MOLAR_MASS_CAOH2 = 74.093
MOLAR_MASS_CO2 = 44.009
MOLAR_MASS_CACO3 = 100.086


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS simulations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                caoh2_mass_g REAL NOT NULL,
                air_flow_m3_hr REAL NOT NULL,
                co2_ppm REAL NOT NULL,
                efficiency_pct REAL NOT NULL,
                hours REAL NOT NULL,
                co2_captured_g REAL NOT NULL,
                caco3_formed_g REAL NOT NULL,
                caoh2_used_g REAL NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        """)
        conn.commit()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("يرجى تسجيل الدخول أولاً للوصول إلى المحاكي.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def run_dac_simulation(caoh2_mass_g, air_flow_m3_hr, co2_ppm, efficiency_pct, hours):
    # كثافة الهواء التقريبية عند الظروف القياسية (kg/m3)
    air_density_kg_m3 = 1.225
    # الكتلة المولية المتوسطة للهواء (g/mol)
    air_molar_mass_g_mol = 28.97

    # حساب تدفق CO2 المتاح في الهواء خلال الزمن (hours)
    total_air_m3 = air_flow_m3_hr * hours
    total_air_g = total_air_m3 * air_density_kg_m3 * 1000.0
    moles_air = total_air_g / air_molar_mass_g_mol

    # الكسر المولي لـ CO2 من ppm
    co2_mole_fraction = co2_ppm * 1e-6
    moles_co2_available = moles_air * co2_mole_fraction
    moles_co2_target = moles_co2_available * (efficiency_pct / 100.0)

    # مولات Ca(OH)2 المتاحة (نسبة التفاعل 1:1 مع CO2)
    moles_caoh2_available = caoh2_mass_g / MOLAR_MASS_CAOH2

    # العامل المحدد للتفاعل
    moles_reacted = min(moles_caoh2_available, moles_co2_target)
    limiting_factor = "Ca(OH)2 (السوربنت)" if moles_caoh2_available < moles_co2_target else "CO2 المتاح في تدفق الهواء"

    caoh2_used_g = moles_reacted * MOLAR_MASS_CAOH2
    co2_captured_g = moles_reacted * MOLAR_MASS_CO2
    caco3_formed_g = moles_reacted * MOLAR_MASS_CACO3
    conversion_pct = (moles_reacted / moles_caoh2_available * 100.0) if moles_caoh2_available > 0 else 0.0

    # منحنى زمني باستخدام NumPy وMatplotlib
    t_grid = np.linspace(0, hours, 100)
    air_grid_m3 = air_flow_m3_hr * t_grid
    moles_air_grid = (air_grid_m3 * air_density_kg_m3 * 1000.0) / air_molar_mass_g_mol
    moles_co2_grid = moles_air_grid * co2_mole_fraction * (efficiency_pct / 100.0)
    moles_reacted_grid = np.minimum(moles_caoh2_available, moles_co2_grid)

    co2_curve_g = moles_reacted_grid * MOLAR_MASS_CO2
    caco3_curve_g = moles_reacted_grid * MOLAR_MASS_CACO3

    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=120)
    ax.plot(t_grid, co2_curve_g, label="CO2 Captured (g)", linewidth=2.2)
    ax.plot(t_grid, caco3_curve_g, label="CaCO3 Formed (g)", linewidth=2.2, linestyle="--")
    ax.set_title("DAC Kinetics: CO2 Capture & CaCO3 Formation")
    ax.set_xlabel("Time (hours)")
    ax.set_ylabel("Mass (grams)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)
    plot_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    return {
        "co2_captured_g": round(float(co2_captured_g), 3),
        "caco3_formed_g": round(float(caco3_formed_g), 3),
        "caoh2_used_g": round(float(caoh2_used_g), 3),
        "conversion_pct": round(float(conversion_pct), 2),
        "limiting_factor": limiting_factor,
        "plot_base64": plot_base64,
    }


@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if len(username) < 3 or len(password) < 4:
            flash("اسم المستخدم يجب أن يكون 3 أحرف على الأقل وكلمة المرور 4 أحرف على الأقل.", "danger")
            return render_template("register.html")

        try:
            with get_db() as conn:
                conn.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (username, generate_password_hash(password), datetime.utcnow().isoformat()),
                )
                conn.commit()
            flash("تم إنشاء الحساب بنجاح! يمكنك تسجيل الدخول الآن.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("اسم المستخدم مستخدم بالفعل، اختاري اسماً آخر.", "danger")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        with get_db() as conn:
            user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            flash(f"أهلاً بكِ يا {user['username']}!", "success")
            return redirect(url_for("dashboard"))

        flash("بيانات الدخول غير صحيحة.", "danger")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("تم تسجيل الخروج.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard", methods=["GET", "POST"])
@login_required
def dashboard():
    # قيم افتراضية منطقية للمحاكاة
    caoh2_mass_g = 100.0
    air_flow_m3_hr = 50.0
    co2_ppm = 420.0
    efficiency_pct = 75.0
    hours = 24.0

    # الاحتفاظ بالقيم المكتوبة في النموذج حتى لو كان الإدخال غير صالح
    form_caoh2_mass = caoh2_mass_g
    form_air_flow = air_flow_m3_hr
    form_co2_ppm = co2_ppm
    form_efficiency = efficiency_pct
    form_hours = hours

    valid_submission = False

    if request.method == "POST":
        raw_mass = request.form.get("caoh2_mass_g", "").strip()
        raw_flow = request.form.get("air_flow_m3_hr", "").strip()
        raw_ppm = request.form.get("co2_ppm", "").strip()
        raw_eff = request.form.get("efficiency_pct", "").strip()
        raw_hours = request.form.get("hours", "").strip()

        # حفظ القيم كما أدخلها المستخدم لعرضها مرة أخرى في الحقول
        form_caoh2_mass = raw_mass if raw_mass != "" else caoh2_mass_g
        form_air_flow = raw_flow if raw_flow != "" else air_flow_m3_hr
        form_co2_ppm = raw_ppm if raw_ppm != "" else co2_ppm
        form_efficiency = raw_eff if raw_eff != "" else efficiency_pct
        form_hours = raw_hours if raw_hours != "" else hours

        try:
            parsed_mass = float(raw_mass)
            parsed_flow = float(raw_flow)
            parsed_ppm = float(raw_ppm)
            parsed_eff = float(raw_eff)
            parsed_hours = float(raw_hours)

            if (
                min(parsed_mass, parsed_flow, parsed_ppm, parsed_hours) <= 0
                or not (0 < parsed_eff <= 100)
            ):
                raise ValueError("Out of range")

            caoh2_mass_g = parsed_mass
            air_flow_m3_hr = parsed_flow
            co2_ppm = parsed_ppm
            efficiency_pct = parsed_eff
            hours = parsed_hours
            valid_submission = True

        except ValueError:
            flash("يرجى إدخال قيم موجبة صحيحة (والكفاءة بين 0 و 100%).", "danger")

    results = run_dac_simulation(caoh2_mass_g, air_flow_m3_hr, co2_ppm, efficiency_pct, hours)

    if valid_submission:
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO simulations (
                    user_id, caoh2_mass_g, air_flow_m3_hr, co2_ppm, efficiency_pct, hours,
                    co2_captured_g, caco3_formed_g, caoh2_used_g, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session["user_id"],
                    caoh2_mass_g,
                    air_flow_m3_hr,
                    co2_ppm,
                    efficiency_pct,
                    hours,
                    results["co2_captured_g"],
                    results["caco3_formed_g"],
                    results["caoh2_used_g"],
                    datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
                ),
            )
            conn.commit()
        flash("تم تنفيذ المحاكاة وحفظ النتيجة في السجل.", "success")

    with get_db() as conn:
        history = conn.execute(
            "SELECT * FROM simulations WHERE user_id = ? ORDER BY id DESC LIMIT 10",
            (session["user_id"],),
        ).fetchall()

    inputs = {
        "caoh2_mass_g": form_caoh2_mass,
        "air_flow_m3_hr": form_air_flow,
        "co2_ppm": form_co2_ppm,
        "efficiency_pct": form_efficiency,
        "hours": form_hours,
    }

    return render_template(
        "dashboard.html",
        username=session.get("username"),
        inputs=inputs,
        results=results,
        history=history,
    )
    app.run(debug=True)
