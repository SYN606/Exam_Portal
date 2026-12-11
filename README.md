# 📝 Exam Portal

A full-featured web-based online examination and assessment platform built with **Django**, **Django Unfold**, **Tailwind CSS**, and **Alpine.js**. Designed for institutes and educators to conduct timed, proctored exams with automatic answer saving, negative marking, student analytics, and a modern admin dashboard.

---

## ✨ Features

### Exam Engine & Integrity
- **Timed Sessions:** Server-enforced exam duration and optional `start_time` / `end_time` windows.
- **Auto-Save & Resume:** Answers auto-save via AJAX (`/exam/api/save-answer/`) with automatic retries; students can resume active sessions after a page refresh.
- **Server-Side Proctoring:** Tab switching, window focus loss, DevTools shortcuts/resize/debugger traps, and clipboard actions are monitored. Warnings are persisted server-side (`/exam/api/warning/`) and auto-submit the exam on the 3rd warning.
- **Safe Submissions:** Row-level locking (`select_for_update()`) prevents duplicate submissions, and results (`/exam/result/<id>/`) are blocked until the exam is submitted.
- **Flexible Scoring:** Configurable `marks_per_question` and `negative_marks` per exam.

### Student Portal
- **Authentication & Recovery:** Registration with Django password validators, rate-limited login, POST-only logout, and session-bound security-question password reset.
- **Student Dashboard:** KPI summary (exams taken, average score, accuracy rate, answer distribution bar), paginated exam history, and detailed per-question review with explanations.

### Admin & Teacher Portal (Django Unfold)
- **Modern UI & Dark Mode:** Powered by `django-unfold` with a Light / Dark / System theme switcher and Indigo accent theme.
- **Role-Scoped Dashboard:** Live KPIs (active exams, question bank, submissions, average score, registered students), exam overview, and recent submissions—automatically scoped to each teacher's own exams.
- **Bulk CSV Question Import:** Upload UTF-8 CSV files (up to 5 MB) to import questions and options into an exam.
- **Formula-Safe CSV Export:** Export participant results with CSV formula-injection neutralization.

### Production & DevOps
- **Database:** Uses SQLite (`db.sqlite3`) out-of-the-box in both development and production, with optional PostgreSQL support via `POSTGRES_*` environment variables.
- **Dual-Mode Entrypoint:** `entrypoint.sh` automatically runs migrations, `ensure_superuser`, and launches either Django `runserver` (`ENV=development`) or `gunicorn` + `collectstatic` (`ENV=production`).
- **Production Logging:** Rotating file handlers (`examportal.log`, `errors.log`, `security.log`) plus console output.
- **Static Files & Error Pages:** WhiteNoise (`CompressedManifestStaticFilesStorage` in production) and custom `404.html` / standalone `500.html` handlers.

---

## 🛠 Tech Stack

- **Backend:** Python 3.12+, Django 6.1, Gunicorn, WhiteNoise
- **Admin:** Django Unfold
- **Frontend:** Tailwind CSS, Alpine.js, Font Awesome
- **Database:** SQLite (default) / PostgreSQL (optional)
- **Containerization:** Docker & Docker Compose

---

## 📁 Project Structure

```text
Exam_Portal/
├── exam/
│   ├── admin.py                 # Unfold ModelAdmin, CSV import & export
│   ├── dashboard.py             # Role-scoped Unfold dashboard callback
│   ├── models.py                # Exam, Question, Option, Participant, ParticipantAnswer
│   ├── urls.py
│   ├── views/
│   │   ├── api.py               # SaveAnswerView, SubmitExamView, RecordWarningView
│   │   ├── exam_list.py         # HomeView (active exams list)
│   │   ├── result.py            # ResultPageView
│   │   └── session.py           # StartExamView
│   └── templates/
├── home/
│   ├── admin.py                 # Unfold UserAdmin & GroupAdmin
│   ├── forms.py                 # Login, Register, Password Reset forms
│   ├── management/commands/
│   │   └── ensure_superuser.py  # Idempotent superuser creation from env vars
│   ├── models.py                # Custom User (ADMIN, TEACHER, STUDENT)
│   ├── urls.py
│   ├── views/
│   │   ├── auth.py              # Register, Login, Logout, SecurityResetPassword
│   │   ├── base.py              # Static pages & 404/500 handlers
│   │   └── student.py           # StudentDashboardView, StudentExamDetailView
│   └── templates/
├── examportal/
│   ├── settings/
│   │   ├── base.py
│   │   ├── dev.py
│   │   ├── prod.py
│   │   └── unfold.py
│   └── urls.py
├── templates/                   # Base layout, Navbar, Footer, admin/index.html
├── Dockerfile
├── docker-compose.yml
├── entrypoint.sh
├── example.env
├── pyproject.toml
└── requirements.txt
```

---

## 🚀 Getting Started

### 1. Local Development

```bash
# Clone the repository
git clone <your-repo-url>
cd Exam_Portal

# Create and activate a virtual environment (using uv or venv)
uv sync
# OR:
python -m venv .venv
source .venv/bin/activate        # Linux / macOS / WSL
# .venv\Scripts\activate         # Windows

pip install -r requirements.txt

# Configure environment variables
cp example.env .env

# Run migrations and start the development server
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Visit `http://127.0.0.1:8000/` for the portal and `http://127.0.0.1:8000/admin/` for the admin dashboard.

---

### 2. Docker & Docker Compose (Production or Development)

1. Copy `example.env` to `.env` and update your settings:
   ```bash
   cp example.env .env
   ```
   For production, set:
   ```env
   ENV=production
   SECRET_KEY=your-strong-random-secret-key
   ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
   ```
   *(Optional)* Uncomment `DJANGO_SUPERUSER_USERNAME`, `DJANGO_SUPERUSER_EMAIL`, and `DJANGO_SUPERUSER_PASSWORD` to automatically create an initial superuser on first startup. If any superuser already exists in the database, restarts will not overwrite or duplicate it.

2. Start with Docker Compose (persists SQLite data in `/app/data` and logs in `/app/logs`):
   ```bash
   docker compose up --build -d
   ```

---

## 📥 Bulk CSV Question Import Format

In **Admin → Questions → Import CSV**, upload a UTF-8 `.csv` file (max 5 MB). `explanation` and `order` are optional columns (a downloadable sample template is available on the import page):

```csv
question,option_a,option_b,option_c,option_d,correct_option,explanation,order
What is 2+2?,1,2,3,4,D,"Adding 2 and 2 equals 4.",1
Which keyword defines a function in Python?,func,def,function,lambda,B,"Python uses the 'def' keyword to define functions.",2
```

---

## 🧪 Running Tests

```bash
python manage.py test
```

The test suite covers authentication, password-reset security, exam scoring, timer enforcement, server-side proctoring warnings, `ensure_superuser`, custom `404`/`500` handlers, and Unfold admin rendering.
