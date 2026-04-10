from flask import Flask, request, jsonify, render_template, send_from_directory, redirect, url_for, send_file
import json
import os
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from PIL import Image, ImageDraw, ImageFont
import io
from datetime import datetime
import secrets

BASE = os.path.dirname(__file__)
DATA_FILE = os.path.join(BASE, 'data.json')
BACKUP_FOLDER = os.path.join(BASE, 'backup')
DATABASE_FILE = os.path.join(BASE, 'students.db')
UPLOAD_FOLDER = os.path.join(BASE, 'static', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(BACKUP_FOLDER, exist_ok=True)
ALLOWED_EXT = {'png','jpg','jpeg'}

def load_data():
    if not os.path.exists(DATA_FILE):
        return {"users": [], "students": [], "notifications": [], "settings": {}}
    with open(DATA_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)


PROFILES_FILE = os.path.join(BASE, 'profiles.json')
def load_profiles():
    if not os.path.exists(PROFILES_FILE):
        return {}
    try:
        with open(PROFILES_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}

def save_profiles(p):
    try:
        with open(PROFILES_FILE, 'w', encoding='utf-8') as f:
            json.dump(p, f, indent=2)
    except Exception:
        pass


def migrate_users_to_hash(data):
    changed = False
    users = data.get('users', [])
    for u in users:
        # ensure username exists
        if 'username' not in u:
            u['username'] = u.get('role')
        # if plain password exists, convert to hash
        if 'password' in u and u.get('password'):
            u['password_hash'] = generate_password_hash(u['password'])
            del u['password']
            changed = True
    if changed:
        save_data(data)
    return data

def backup_data(data):
    try:
        ts = datetime.utcnow().strftime('%Y%m%d%H%M%S')
        backup_file = os.path.join(BACKUP_FOLDER, f'data_backup_{ts}.json')
        with open(backup_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def save_data(data):
    # create a safe backup before persistence update
    backup_data(data)
    with open(DATA_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def generate_reg_no(course, level, year, seq):
    code_map = {
        'Carpentry': 'CR',
        'Electrical Installation': 'EL',
        'Tailoring & Dressmaking': 'TL',
        'Agriculture': 'AG',
        'Plumbing': 'PL',
        'Masonry': 'MS',
        'Welding': 'WL',
        'Motor Vehicle Mechanics': 'MV',
        'Food Processing': 'FP'
    }
    code = code_map.get(course, ''.join([w[0] for w in (course or '').split()]).upper()[:3])
    lvl = ''.join(filter(str.isdigit, level or '1')) or '1'
    return f"KMVTC/{code}/L{lvl}/{seq:04d}/{year}"


def ensure_reg_no(student, existing_students):
    if student.get('reg_no'):
        return student['reg_no']
    course = student.get('course','')
    level = student.get('level','Level 1')
    entry = student.get('entry_date')
    year = None
    if entry:
        try:
            year = int(entry.split('-')[0])
        except Exception:
            year = None
    if not year:
        year = datetime.utcnow().year

    # determine next seq for same course/level/year
    code_map = {
        'Carpentry': 'CR',
        'Electrical Installation': 'EL',
        'Tailoring & Dressmaking': 'TL',
        'Agriculture': 'AG',
        'Plumbing': 'PL',
        'Masonry': 'MS',
        'Welding': 'WL',
        'Motor Vehicle Mechanics': 'MV',
        'Food Processing': 'FP'
    }
    expected_code = code_map.get(course, ''.join([w[0] for w in course.split()]).upper()[:3])
    expected_lvl = 'L' + ''.join(filter(str.isdigit, level or '1'))

    max_seq = 0
    for s in existing_students:
        r = (s.get('reg_no') or '').split('/')
        if len(r) != 5:
            continue
        _, code, lvl, seq_str, yr = r
        if yr != str(year):
            continue
        if code != expected_code:
            continue
        if lvl != expected_lvl:
            continue
        try:
            seq = int(seq_str)
            max_seq = max(max_seq, seq)
        except Exception:
            pass
    return generate_reg_no(course, level, year, max_seq + 1)

def get_db():
    # Always use JSON-based storage
    return None

from flask import session

app = Flask(__name__, static_folder='static', template_folder='templates')
# secret key for session/CSRF
app.secret_key = os.environ.get('KMVTC_SECRET_KEY') or secrets.token_hex(16)
# Security / session settings
app.config['SESSION_COOKIE_HTTPONLY'] = True
# In production set SESSION_COOKIE_SECURE=True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
from datetime import timedelta
app.permanent_session_lifetime = timedelta(hours=6)


AUDIT_LOG = os.path.join(BASE, 'audit.log')
def audit(action, user=None, details=None):
    try:
        entry = {'ts': datetime.utcnow().isoformat(), 'action': action, 'user': user, 'details': details}
        with open(AUDIT_LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except Exception:
        pass

@app.route('/')

def index():
    return render_template('index.html')

# Management team page route
@app.route('/management')
def management_page():
    return render_template('management.html', active='management')


# Serve logo assets placed in the project `logo/` folder at /logo/<filename>
@app.route('/logo/<path:filename>')
def site_logo(filename):
    logo_dir = os.path.join(BASE, '..', 'logo') if not os.path.exists(os.path.join(BASE, 'logo', filename)) else os.path.join(BASE, 'logo')
    # prefer project-level logo folder; fall back to workspace logo folder
    if not os.path.exists(os.path.join(BASE, 'logo', filename)) and os.path.exists(os.path.join(BASE, '..', 'logo', filename)):
        logo_dir = os.path.join(BASE, '..', 'logo')
    return send_from_directory(logo_dir, filename)


@app.route('/staff_login')
def staff_login():
    # clear any existing staff session and show login form
    session.pop('user', None)
    session.pop('role', None)
    return render_template('dashboard_login.html')


@app.route('/dashboard')
def dashboard():
    # if not logged in, show login form on dashboard page
    if 'user' not in session:
        return render_template('dashboard_login.html')
    user = session.get('user')
    role = session.get('role')
    
    # Redirect accountant role directly to accountant dashboard
    if role == 'accountant':
        return redirect(url_for('accountant_page'))
    
    # Redirect teacher role directly to teacher dashboard
    if role == 'teacher':
        return redirect(url_for('teacher_page'))

    # Redirect training_coordinator role directly to training coordinator dashboard
    if role == 'training_coordinator':
        return redirect(url_for('training_coordinator_page'))
    
    # Redirect registration_officer role directly to registration officer dashboard
    if role == 'registration_officer':
        return redirect(url_for('regofficer_page'))

    # Redirect students to their dashboard
    if role == 'student':
        # Use stored reg_no in session user field
        reg = session.get('user')
        if reg:
            return redirect(url_for('student_dashboard_page', reg=reg))
        return redirect(url_for('student_view_page'))
    
    return render_template('user_dashboard.html', user=user, role=role, active='dashboard')


@app.route('/admin')
def admin_page():
    if session.get('role') != 'admin':
        return redirect(url_for('index'))

    data = load_data()
    users = data.get('users', [])
    students = data.get('students', [])
    notifications = data.get('notifications', [])

    # Simple dashboard metrics
    stats = {
        'total_users': len(users),
        'total_students': len(students),
        'total_announcements': len(notifications),
        'active_staff': len([u for u in users if u.get('role') not in ('student',)])
    }

    # Recent activities (most recent users + students)
    recent_users = list(reversed(users))[:5]
    recent_students = list(reversed(students))[:5]

    return render_template('admin.html', active='admin', stats=stats,
                           recent_users=recent_users, recent_students=recent_students)


@app.route('/students')
def students_page():
    if 'user' not in session:
        return redirect(url_for('dashboard'))
    return render_template('students.html', active='students', user=session.get('user'), role=session.get('role'))


@app.route('/staff')
def staff_page():
    if 'user' not in session:
        return redirect(url_for('dashboard'))
    return render_template('staff.html', active='staff')


@app.route('/api/staff', methods=['GET'])
def api_staff():
    # return staff list for directory view (no admin required)
    db = get_db()
    profiles = load_profiles()
    if db:
        rows = db.query(User).order_by(User.username).all()
        users = []
        for r in rows:
            pr = profiles.get(r.username, {})
            users.append({'username': r.username, 'role': r.role, 'occupation': pr.get('occupation'), 'qualifications': pr.get('qualifications'), 'profession': pr.get('profession'), 'passport': pr.get('passport')})
        return jsonify({'ok': True, 'staff': users})
    data = load_data()
    users = []
    for u in data.get('users', []):
        username = u.get('username')
        pr = profiles.get(username, {})
        users.append({'username': username, 'role': u.get('role'), 'occupation': pr.get('occupation'), 'qualifications': pr.get('qualifications'), 'profession': pr.get('profession'), 'passport': pr.get('passport')})
    return jsonify({'ok': True, 'staff': users})


@app.route('/api/impersonate/<username>', methods=['POST'])
def api_impersonate(username):
    # only admin may impersonate
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    token = request.headers.get('X-CSRF-Token') or (request.json.get('csrf_token') if request.json else None)
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403
    db = get_db()
    if db:
        u = db.query(User).filter(User.username == username).first()
        if not u:
            return jsonify({'ok': False, 'error': 'Not found'}), 404
        session['user'] = u.username
        session['role'] = u.role
        session['csrf_token'] = secrets.token_urlsafe(16)
        audit('impersonate', session.get('user'), {'as': username})
        return jsonify({'ok': True})
    data = load_data()
    u = next((x for x in data.get('users', []) if x.get('username') == username), None)
    if not u:
        return jsonify({'ok': False, 'error': 'Not found'}), 404
    session['user'] = u.get('username')
    session['role'] = u.get('role')
    session['csrf_token'] = secrets.token_urlsafe(16)
    audit('impersonate', session.get('user'), {'as': username})
    return jsonify({'ok': True})


@app.route('/api/reports', methods=['GET'])
def api_reports():
    # lightweight summary metrics
    db = get_db()
    if db:
        user_count = db.query(User).count()
        student_count = db.query(Student).count()
    else:
        data = load_data()
        user_count = len(data.get('users', []))
        student_count = len(data.get('students', []))
    return jsonify({'ok': True, 'metrics': {'users': user_count, 'students': student_count}})


@app.route('/reports')
def reports_page():
    if 'user' not in session:
        return redirect(url_for('dashboard'))
    return render_template('reports.html', active='reports')


@app.route('/messages')
def messages_page():
    if 'user' not in session:
        return redirect(url_for('dashboard'))
    return render_template('messages.html', active='messages')

@app.route('/api/settings', methods=['GET', 'POST'])
def api_settings():
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    data = load_data()
    if request.method == 'GET':
        settings = data.get('settings', {})
        # Default settings if not set
        defaults = {
            'notify_teacher': False,
            'notify_coordinator': False,
            'notify_admin': True,
            'notify_registration_officer': False,
            'notify_accountant': False,
            'notify_principal': True,
            'auto_generate_ids': True,
            'require_photos': False,
            'enable_announcements': True
        }
        for k, v in defaults.items():
            if k not in settings:
                settings[k] = v
        return jsonify(settings)
    elif request.method == 'POST':
        new_settings = request.json or {}
        data['settings'] = new_settings
        save_data(data)
        return jsonify({'ok': True})

@app.route('/api/public_settings', methods=['GET'])
def api_public_settings():
    data = load_data()
    settings = data.get('settings', {})
    # Return only public settings, like notification prefs
    public = {
        'notify_teacher': settings.get('notify_teacher', False),
        'notify_coordinator': settings.get('notify_coordinator', False),
        'notify_admin': settings.get('notify_admin', True),
        'notify_registration_officer': settings.get('notify_registration_officer', False),
        'notify_accountant': settings.get('notify_accountant', False),
        'notify_principal': settings.get('notify_principal', True),
        'enable_announcements': settings.get('enable_announcements', True)
    }
    return jsonify(public)

@app.route('/api/login', methods=['POST'])
def api_login():
    try:
        body = request.json or {}
        username = body.get('username') or body.get('role')
        password = body.get('password')
        
        if not username or not password:
            return jsonify({"ok": False, "error": "Missing username or password"}), 400
        
        # Prefer DB-backed users when available
        db = get_db()
        if db:
            u = db.query(User).filter(User.username == username).first()
            if u and u.password_hash and check_password_hash(u.password_hash, password):
                session.permanent = True
                session['user'] = u.username
                session['role'] = u.role
                session['csrf_token'] = secrets.token_urlsafe(16)
                return jsonify({"ok": True, "user": {"username": u.username, "role": u.role}})
            return jsonify({"ok": False, "error": "Invalid username or password"}), 401

        # fallback to JSON file
        data = load_data()
        data = migrate_users_to_hash(data)
        for u in data.get('users', []):
            if u.get('username') == username:
                ph = u.get('password_hash')
                if ph and check_password_hash(ph, password):
                    session.permanent = True
                    session['user'] = u.get('username')
                    session['role'] = u.get('role')
                    session['csrf_token'] = secrets.token_urlsafe(16)
                    return jsonify({"ok": True, "user": {"username": u.get('username'), "role": u.get('role')}})
                break
        
        # User not found or password incorrect
        return jsonify({"ok": False, "error": "Invalid username or password"}), 401
    except Exception as e:
        return jsonify({"ok": False, "error": "An error occurred during login"}), 500


@app.route('/api/logout', methods=['POST'])
def api_logout():
    session.pop('user', None)
    session.pop('role', None)
    return jsonify({'ok': True})

@app.route('/api/add_member', methods=['POST'])
def api_add_member():
    # only admin in session may add member
    if session.get('role') != 'admin':
        return jsonify({"ok": False, "error": "Admin authentication required"}), 403
    body = request.json or {}
    new_user = body.get('user')
    if not new_user or not new_user.get('username') or not new_user.get('password'):
        return jsonify({"ok": False, "error": "Missing user username or password"}), 400
    # require CSRF for state-changing action
    token = request.headers.get('X-CSRF-Token') or request.json.get('csrf_token') if request.json else None
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403

    # validate input
    username_new = new_user.get('username','').strip()
    if not username_new or len(username_new) < 3:
        return jsonify({'ok': False, 'error': 'Invalid username'}), 400
    role_new = new_user.get('role','teacher')
    allowed_roles = {'admin','teacher','accountant','registration_officer','training_coordinator','principal'}
    if role_new not in allowed_roles:
        return jsonify({'ok': False, 'error': 'Invalid role'}), 400

    # prefer DB when present
    db = get_db()
    # collect optional profile fields
    prof = {
        'occupation': new_user.get('occupation'),
        'qualifications': new_user.get('qualifications'),
        'profession': new_user.get('profession'),
        'passport': new_user.get('passport')
    }
    if db:
        if db.query(User).filter(User.username == username_new).first():
            return jsonify({"ok": False, "error": "Username already exists"}), 400
        u = User(username=username_new, role=role_new, password_hash=generate_password_hash(new_user.get('password')))
        db.add(u)
        db.commit()
        # save profile metadata to profiles.json
        profiles = load_profiles()
        profiles[username_new] = {k:v for k,v in prof.items() if v}
        save_profiles(profiles)
        audit('add_user', session.get('user'), {'username': username_new, 'role': role_new})
        return jsonify({"ok": True, "user": {"username": u.username, "role": u.role}})

    data = load_data()
    data = migrate_users_to_hash(data)
    if any(u for u in data.get('users', []) if u.get('username') == username_new):
        return jsonify({"ok": False, "error": "Username already exists"}), 400
    to_store = {"username": username_new, "role": role_new, "password_hash": generate_password_hash(new_user.get('password'))}
    data.setdefault('users', []).append(to_store)
    save_data(data)
    # save profile metadata
    profiles = load_profiles()
    profiles[username_new] = {k:v for k,v in prof.items() if v}
    save_profiles(profiles)
    return jsonify({"ok": True, "user": {"username": to_store['username'], "role": to_store['role']}})

@app.route('/api/register_student', methods=['POST'])
def api_register_student():
    # allow registration only by registration_officer or admin
    if session.get('role') not in ['registration_officer', 'admin']:
        return jsonify({"ok": False, "error": "Registration officer or admin login required"}), 403
    body = request.json or {}
    student = body.get('student')
    if not student:
        return jsonify({"ok": False, "error": "Missing student"}), 400

    student.setdefault('status', 'pending')
    student.setdefault('permission_note', '')

    # ensure reg_no exists and is unique per course/level/year
    data = load_data()
    existing_students = data.get('students', [])
    student['reg_no'] = ensure_reg_no(student, existing_students)
    
    # Generate a random password for the student
    generated_password = secrets.token_urlsafe(8)  # 8 characters, URL-safe
    student['password'] = generated_password
    
    db = get_db()
    if db:
        try:
            # store core student fields in DB and save full payload to students_meta.json
            s = Student(name=student.get('name',''), course=student.get('course',''), registered_by=session.get('user'), photo=student.get('photo'), payment_status='pending')
            db.add(s)
            db.commit()
            # save meta
            meta_file = os.path.join(BASE, 'students_meta.json')
            meta = {}
            try:
                if os.path.exists(meta_file):
                    meta = json.load(open(meta_file, 'r', encoding='utf-8'))
            except Exception:
                meta = {}
            meta[str(s.id)] = student
            try:
                json.dump(meta, open(meta_file, 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
            except Exception:
                pass
            notif = Notification(type='new_student', payload=json.dumps({'student_id': s.id, 'name': s.name}))
            db.add(notif)
            db.commit()
            # Notify principal of new student registration
            principal_notif = Notification(type='principal_notification', payload=json.dumps({
                'type': 'new_student_registration',
                'student_id': s.id,
                'name': s.name,
                'course': s.course,
                'registered_by': session.get('user')
            }))
            db.add(principal_notif)
            db.commit()
            # return merged student object
            student_out = {**student, 'id': s.id, 'registered_by': s.registered_by}
            return jsonify({"ok": True, "student": student_out, "generated_password": generated_password})
        except Exception:
            # DB failed (schema mismatch or other). Fall back to JSON below.
            pass

    data = load_data()
    student['registered_by'] = session.get('user')
    student['status'] = student.get('status', 'pending')
    student['permission_note'] = student.get('permission_note', '')
    # assign numeric id for student records in JSON fallback
    students = data.setdefault('students', [])
    try:
        max_id = max((s.get('id', 0) for s in students))
    except Exception:
        max_id = 0
    student['id'] = max_id + 1
    students.append(student)
    # create notifications for teachers/coordinators
    notif = {"type": "new_student", "student": student}
    data.setdefault('notifications', []).append(notif)
    # notification for coordinator only may also be a separate type
    data.setdefault('notifications', []).append({"type": "training_coordinator_notification", "payload": {"student_id": student['id'], "name": student.get('name'), "message": 'New student registered'}})
    # Notify principal of new student registration
    principal_notif = {
        "type": "principal_notification",
        "payload": {
            "type": "new_student_registration",
            "student_id": student['id'],
            "name": student.get('name'),
            "course": student.get('course'),
            "registered_by": session.get('user')
        }
    }
    data.setdefault('notifications', []).append(principal_notif)
    save_data(data)
    audit('add_student', session.get('user'), {'name': student.get('name'), 'course': student.get('course')})
    return jsonify({"ok": True, "student": student, "generated_password": generated_password})

@app.route('/api/backups', methods=['GET'])
def api_backups():
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    try:
        files = sorted([f for f in os.listdir(BACKUP_FOLDER) if f.startswith('data_backup_')], reverse=True)
        return jsonify({'ok': True, 'backups': files})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/api/restore_backup', methods=['POST'])
def api_restore_backup():
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403

    payload = request.json or {}
    backup_name = payload.get('backup_name')
    if not backup_name:
        return jsonify({'ok': False, 'error': 'backup_name is required'}), 400

    backup_path = os.path.join(BACKUP_FOLDER, backup_name)
    if not os.path.exists(backup_path):
        return jsonify({'ok': False, 'error': 'Backup file not found'}), 404

    try:
        with open(backup_path, 'r', encoding='utf-8') as f:
            backup_data = json.load(f)
        # make a new emergency backup before overwrite
        current_data = load_data()
        backup_data(current_data)
        with open(DATA_FILE, 'w', encoding='utf-8') as f:
            json.dump(backup_data, f, indent=2, ensure_ascii=False)
        audit('restore_backup', session.get('user'), {'using': backup_name})
        return jsonify({'ok': True, 'restored': backup_name})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/api/students', methods=['GET'])
def api_students():
    db = get_db()
    if db:
        try:
            rows = db.query(Student).order_by(Student.id).all()
            students = []
            # load meta file if present
            meta_file = os.path.join(BASE, 'students_meta.json')
            meta = {}
            try:
                if os.path.exists(meta_file):
                    meta = json.load(open(meta_file, 'r', encoding='utf-8'))
            except Exception:
                meta = {}
            for r in rows:
                s = {'id': r.id, 'name': r.name, 'course': r.course, 'registered_by': r.registered_by, 'photo': r.photo, 'payment_status': getattr(r, 'payment_status', None)}
                try:
                    extra = meta.get(str(r.id)) if isinstance(meta, dict) else None
                    if extra and isinstance(extra, dict):
                        s.update(extra)
                except Exception:
                    pass
                students.append(s)
            return jsonify({"students": students})
        except Exception:
            # DB schema mismatch or other DB error; fall back to JSON file
            pass
    data = load_data()
    return jsonify({"students": data.get('students', [])})


@app.route('/api/upload_receipt', methods=['POST'])
def api_upload_receipt():
    # Only accountants or admin can upload receipts
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403

    # CSRF protection
    token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403

    reg_no = request.form.get('reg_no') or request.form.get('reg')
    amount = request.form.get('amount')
    status = request.form.get('status') or 'pending'
    f = request.files.get('receipt')
    if not reg_no:
        return jsonify({'ok': False, 'error': 'Missing reg_no'}), 400

    filename = None
    if f:
        safe = secure_filename(f.filename)
        if safe:
            # ensure unique filename
            ts = datetime.utcnow().strftime('%Y%m%d%H%M%S')
            filename = f"{ts}_{safe}"
            p = os.path.join(UPLOAD_FOLDER, filename)
            try:
                f.save(p)
            except Exception:
                filename = None

    # Try DB first, but gracefully fall back to JSON files
    db = get_db()
    if db:
        try:
            # find student meta by reg_no in students_meta.json
            meta_file = os.path.join(BASE, 'students_meta.json')
            meta = {}
            try:
                if os.path.exists(meta_file):
                    meta = json.load(open(meta_file, 'r', encoding='utf-8'))
            except Exception:
                meta = {}

            # attach receipt info to the meta entry matching reg_no
            updated = False
            for sid, rec in list(meta.items()):
                if isinstance(rec, dict) and rec.get('reg_no') == reg_no:
                    rec.setdefault('payments', []).append({'amount': amount, 'status': status, 'receipt': filename, 'by': session.get('user'), 'ts': datetime.utcnow().isoformat()})
                    meta[sid] = rec
                    updated = True
            try:
                json.dump(meta, open(meta_file, 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
            except Exception:
                pass

            # attempt to update payment_status in DB if Student has that attribute
            try:
                s = db.query(Student).first()
                # best-effort: find by meta mapping, else skip
            except Exception:
                pass

            # create notification
            notif = Notification(type='payment', payload=json.dumps({'reg_no': reg_no, 'amount': amount, 'status': status, 'receipt': filename}))
            db.add(notif)
            db.commit()
            return jsonify({'ok': True, 'saved': bool(filename)})
        except Exception:
            # DB operation failed; fall back to JSON below
            pass

    # JSON fallback: update data.json students and students_meta.json
    data = load_data()
    students = data.get('students', [])
    matched = None
    for s in students:
        if s.get('reg_no') == reg_no:
            matched = s
            s['payment_status'] = status
            break
    # save students back
    data['students'] = students
    save_data(data)

    # update students_meta.json
    meta_file = os.path.join(BASE, 'students_meta.json')
    meta = {}
    try:
        if os.path.exists(meta_file):
            meta = json.load(open(meta_file, 'r', encoding='utf-8'))
    except Exception:
        meta = {}
    # try to find by reg_no
    found = False
    for sid, rec in list(meta.items()):
        if isinstance(rec, dict) and rec.get('reg_no') == reg_no:
            rec.setdefault('payments', []).append({'amount': amount, 'status': status, 'receipt': filename, 'by': session.get('user'), 'ts': datetime.utcnow().isoformat()})
            meta[sid] = rec
            found = True
    if not found and matched:
        meta[str(matched.get('id'))] = matched
        meta[str(matched.get('id'))].setdefault('payments', []).append({'amount': amount, 'status': status, 'receipt': filename, 'by': session.get('user'), 'ts': datetime.utcnow().isoformat()})
    try:
        json.dump(meta, open(meta_file, 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
    except Exception:
        pass

    # add notification in json
    data.setdefault('notifications', []).append({'type': 'payment', 'payload': {'reg_no': reg_no, 'amount': amount, 'status': status, 'receipt': filename}})
    save_data(data)
    return jsonify({'ok': True, 'saved': bool(filename)})


# Accountant: Add payment for student
@app.route('/api/add_payment', methods=['POST'])
def api_add_payment():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Accountant or admin required'}), 403
    body = request.json or {}
    reg_no = (body.get('reg_no') or '').strip()
    amount = body.get('amount')
    payment_type = body.get('payment_type') or 'fee'
    
    if not reg_no or not amount:
        return jsonify({'ok': False, 'error': 'Missing reg_no or amount'}), 400
    try:
        amount = float(amount)
        if amount <= 0:
            raise ValueError
    except Exception:
        return jsonify({'ok': False, 'error': 'Invalid amount'}), 400
    
    data = load_data()
    students = data.get('students', [])
    student = next((s for s in students if s.get('reg_no') == reg_no), None)
    if not student:
        return jsonify({'ok': False, 'error': 'Student not found'}), 404
    
    # Add payment record with type
    payment = {
        'amount': amount,
        'date': datetime.utcnow().strftime('%Y-%m-%d'),
        'by': session.get('user'),
        'payment_type': payment_type
    }
    student.setdefault('payments', []).append(payment)
    save_data(data)
    return jsonify({'ok': True})


# Accountant: Get recent payments
@app.route('/api/recent_payments', methods=['GET'])
def api_recent_payments():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Accountant or admin required'}), 403
    data = load_data()
    payments = []
    for s in data.get('students', []):
        for p in s.get('payments', []):
            payments.append({
                'reg_no': s.get('reg_no'),
                'student_name': s.get('name'),
                'amount': p.get('amount'),
                'date': p.get('date'),
                'payment_type': p.get('payment_type', 'fee')
            })
    # Sort by date desc, show latest 10
    payments = sorted(payments, key=lambda x: x['date'], reverse=True)[:10]
    return jsonify({'ok': True, 'payments': payments})


@app.route('/api/student/<int:student_id>', methods=['GET','PUT','DELETE'])
def api_student_detail(student_id):
    db = get_db()
    if request.method == 'GET':
        if db:
            s = db.query(Student).filter(Student.id == student_id).first()
            if not s:
                return jsonify({'ok': False, 'error': 'Not found'}), 404
            # merge meta record if exists
            meta_file = os.path.join(BASE, 'students_meta.json')
            meta = {}
            try:
                if os.path.exists(meta_file):
                    meta = json.load(open(meta_file, 'r', encoding='utf-8'))
            except Exception:
                meta = {}
            student = {'id': s.id, 'name': s.name, 'course': s.course, 'registered_by': s.registered_by, 'photo': s.photo, 'payment_status': s.payment_status}
            extra = meta.get(str(s.id)) if isinstance(meta, dict) else None
            if extra and isinstance(extra, dict):
                student.update(extra)
            return jsonify({'ok': True, 'student': student})
        data = load_data()
        students = data.get('students', [])
        # find by numeric id in JSON fallback
        s = next((x for x in students if int(x.get('id', -1)) == int(student_id)), None)
        if not s:
            return jsonify({'ok': False, 'error': 'Not found'}), 404
        return jsonify({'ok': True, 'student': s})

    if request.method == 'PUT':
        body = request.json or {}
        db = get_db()
        if db:
            s = db.query(Student).filter(Student.id == student_id).first()
            if not s:
                return jsonify({'ok': False, 'error': 'Not found'}), 404
            s.name = body.get('name', s.name)
            s.course = body.get('course', s.course)
            s.photo = body.get('photo', s.photo)
            if 'payment_status' in body:
                s.payment_status = body['payment_status']
            db.commit()
            return jsonify({'ok': True, 'student': {'id': s.id, 'name': s.name, 'course': s.course, 'photo': s.photo, 'payment_status': s.payment_status}})
        data = load_data()
        students = data.get('students', [])
        s = next((x for x in students if int(x.get('id', -1)) == int(student_id)), None)
        if not s:
            return jsonify({'ok': False, 'error': 'Not found'}), 404
        s.update(body)
        save_data(data)
        return jsonify({'ok': True, 'student': s})

    # DELETE - only Registration Officer or Admin may delete students
    if session.get('role') not in ['registration_officer', 'admin']:
        return jsonify({'ok': False, 'error': 'Registration officer or admin required'}), 403
    # require CSRF for delete
    token = request.headers.get('X-CSRF-Token') or (request.json.get('csrf_token') if request.json else None)
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403
    db = get_db()
    if db:
        s = db.query(Student).filter(Student.id == student_id).first()
        if not s:
            return jsonify({'ok': False, 'error': 'Not found'}), 404
        # remove photo file if exists
        if s.photo:
            try:
                pth = os.path.join(UPLOAD_FOLDER, s.photo)
                if os.path.exists(pth):
                    os.remove(pth)
            except Exception:
                pass
        db.delete(s)
        db.commit()
        audit('delete_student', session.get('user'), {'student_id': student_id})
        return jsonify({'ok': True})
    data = load_data()
    students = data.get('students', [])
    # find by id and remove
    found = False
    new_students = []
    for st in students:
        try:
            if int(st.get('id', -1)) == int(student_id):
                found = True
                # remove photo file if exists
                if st.get('photo'):
                    try:
                        pth = os.path.join(UPLOAD_FOLDER, st.get('photo'))
                        if os.path.exists(pth):
                            os.remove(pth)
                    except Exception:
                        pass
                continue
        except Exception:
            pass
        new_students.append(st)
    if not found:
        return jsonify({'ok': False, 'error': 'Not found'}), 404
    data['students'] = new_students
    save_data(data)
    audit('delete_student', session.get('user'), {'student_id': student_id})
    return jsonify({'ok': True})


@app.route('/api/uploads', methods=['GET'])
def api_list_uploads():
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    files = []
    for fn in os.listdir(UPLOAD_FOLDER):
        if os.path.isfile(os.path.join(UPLOAD_FOLDER, fn)):
            files.append(fn)
    return jsonify({'ok': True, 'files': files})


@app.route('/api/uploads/<path:filename>', methods=['DELETE'])
def api_delete_upload(filename):
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    safe = secure_filename(filename)
    p = os.path.join(UPLOAD_FOLDER, safe)
    if not os.path.exists(p):
        return jsonify({'ok': False, 'error': 'Not found'}), 404
    # remove references in DB
    db = get_db()
    if db:
        rows = db.query(Student).filter(Student.photo == safe).all()
        for r in rows:
            r.photo = None
        db.commit()
    os.remove(p)
    return jsonify({'ok': True})


@app.route('/api/users', methods=['GET'])
def api_users():
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    # support search and pagination
    q = request.args.get('q','').strip()
    try:
        page = int(request.args.get('page', '1'))
        per_page = int(request.args.get('per_page', '20'))
    except Exception:
        page = 1; per_page = 20
    db = get_db()
    if db:
        qry = db.query(User)
        if q:
            qry = qry.filter(User.username.contains(q))
        total = qry.count()
        rows = qry.order_by(User.id).offset((page-1)*per_page).limit(per_page).all()
        users = [{'username':u.username, 'role':u.role} for u in rows]
        return jsonify({'ok': True, 'users': users, 'total': total, 'page': page, 'per_page': per_page})
    data = load_data()
    all_users = data.get('users', [])
    if q:
        all_users = [u for u in all_users if q.lower() in (u.get('username','').lower())]
    total = len(all_users)
    start = (page-1)*per_page; end = start + per_page
    users = [{'username':u.get('username'), 'role':u.get('role')} for u in all_users[start:end]]
    return jsonify({'ok': True, 'users': users, 'total': total, 'page': page, 'per_page': per_page})


@app.route('/api/users/<username>', methods=['DELETE'])
def api_delete_user(username):
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    # require CSRF
    token = request.headers.get('X-CSRF-Token')
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403

    db = get_db()
    if db:
        u = db.query(User).filter(User.username == username).first()
        if not u:
            return jsonify({'ok': False, 'error': 'Not found'}), 404
        db.delete(u)
        db.commit()
        audit('delete_user', session.get('user'), {'username': username})
        return jsonify({'ok': True})
    data = load_data()
    before = len(data.get('users',[]))
    data['users'] = [u for u in data.get('users',[]) if u.get('username') != username]
    if len(data['users']) == before:
        return jsonify({'ok': False, 'error': 'Not found'}), 404
    save_data(data)
    audit('delete_user', session.get('user'), {'username': username})
    return jsonify({'ok': True})


@app.route('/api/users/<username>', methods=['PUT'])
def api_update_user(username):
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    token = request.headers.get('X-CSRF-Token') or (request.json.get('csrf_token') if request.json else None)
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403
    body = request.json or {}
    db = get_db()
    if db:
        u = db.query(User).filter(User.username == username).first()
        if not u:
            return jsonify({'ok': False, 'error': 'Not found'}), 404
        if 'role' in body:
            if body['role'] not in ('admin','teacher','accountant','registration_officer','training_coordinator'):
                return jsonify({'ok': False, 'error': 'Invalid role'}), 400
            u.role = body['role']
        if 'password' in body and body['password']:
            u.password_hash = generate_password_hash(body['password'])
        db.commit()
        audit('update_user', session.get('user'), {'username': username, 'changes': {k:v for k,v in body.items() if k in ('role','password')}})
        return jsonify({'ok': True, 'user': {'username': u.username, 'role': u.role}})
    data = load_data()
    found = False
    for u in data.get('users', []):
        if u.get('username') == username:
            if 'role' in body:
                u['role'] = body['role']
            if 'password' in body and body['password']:
                u['password_hash'] = generate_password_hash(body['password'])
            found = True
            break
    if not found:
        return jsonify({'ok': False, 'error': 'Not found'}), 404
    save_data(data)
    audit('update_user', session.get('user'), {'username': username, 'changes': body})
    return jsonify({'ok': True, 'user': {'username': username, 'role': u.get('role')}})


def allowed_file(fname):
    return '.' in fname and fname.rsplit('.',1)[1].lower() in ALLOWED_EXT


@app.route('/api/upload_photo', methods=['POST'])
def api_upload_photo():
    # require CSRF for uploads
    token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403

    if 'file' not in request.files:
        return jsonify({'ok': False, 'error': 'No file'}), 400
    f = request.files['file']
    if f.filename == '' or not allowed_file(f.filename):
        return jsonify({'ok': False, 'error': 'Invalid file'}), 400
    fname = secure_filename(f.filename)
    dest = os.path.join(UPLOAD_FOLDER, fname)
    f.save(dest)
    # optionally attach to a student record by id or a user by username
    student_id = request.form.get('student_id')
    username = request.form.get('username')
    db = get_db()
    if student_id and db:
        try:
            sid = int(student_id)
            s = db.query(Student).filter(Student.id == sid).first()
            if s:
                s.photo = fname
                db.commit()
                audit('upload_photo', session.get('user'), {'student_id': sid, 'filename': fname})
        except Exception:
            pass
    if username:
        # attach passport/photo to user profile (profiles.json)
        profiles = load_profiles()
        profiles.setdefault(username, {})['passport'] = fname
        save_profiles(profiles)
        audit('upload_passport', session.get('user'), {'username': username, 'filename': fname})
    audit('upload_photo', session.get('user'), {'filename': fname})
    return jsonify({'ok': True, 'filename': fname})


@app.route('/api/student_id/<int:index>', methods=['GET'])
def api_student_id(index):
    # If DB present, treat index as student id; else use JSON list index
    db = get_db()
    if db:
        s = db.query(Student).filter(Student.id == index).first()
        if not s:
            return 'Not found', 404
        name = s.name
        course = s.course or ''
        photo = s.photo
    else:
        data = load_data()
        students = data.get('students', [])
        if index < 0 or index >= len(students):
            return 'Not found', 404
        s = students[index]
        name = s.get('name','')
        course = s.get('course','')
        photo = s.get('photo')

    # generate simple PDF image using Pillow
    w,h = 600,360
    img = Image.new('RGB',(w,h),(255,255,255))
    draw = ImageDraw.Draw(img)
    # left panel
    draw.rectangle([0,0,180,h], fill=(15,58,93))
    # initials
    initials = ''.join([p[0].upper() for p in name.split()[:2]]) or 'KM'
    try:
        font_large = ImageFont.truetype('arial.ttf', 48)
        font_medium = ImageFont.truetype('arial.ttf', 18)
    except Exception:
        font_large = ImageFont.load_default()
        font_medium = ImageFont.load_default()
    draw.text((90,140), initials, font=font_large, fill=(255,255,255), anchor='mm')
    # right side
    draw.text((220,60), 'KYELA MORAVIAN VOCATIONAL TRAINING CENTRE', font=font_medium, fill=(10,34,50))
    draw.text((220,120), f"Name: {name}", font=font_medium, fill=(0,0,0))
    draw.text((220,160), f"Course: {course}", font=font_medium, fill=(0,0,0))

    # if photo exists, try to paste it
    if photo:
        photo_path = os.path.join(UPLOAD_FOLDER, photo)
        try:
            p = Image.open(photo_path).convert('RGB')
            p.thumbnail((120,140))
            img.paste(p, (30,110))
        except Exception:
            pass

    bio = io.BytesIO()
    img.convert('RGB').save(bio, 'PDF', resolution=150)
    bio.seek(0)
    return send_file(bio, mimetype='application/pdf', download_name=f"student-id-{index}.pdf")


@app.route('/api/search', methods=['GET'])
def api_search():
    if 'user' not in session:
        return jsonify({"ok": False, "error": "Login required"}), 403
    
    query = request.args.get('q', '').strip().lower()
    if not query:
        return jsonify({"ok": True, "results": {"students": [], "staff": [], "messages": []}})
    
    db = get_db()
    results = {"students": [], "staff": [], "messages": []}
    
    if db:
        try:
            # Search students
            students = db.query(Student).filter(Student.name.contains(query)).all()
            results["students"] = [{"id": s.id, "name": s.name, "course": s.course, "payment_status": getattr(s, 'payment_status', 'pending')} for s in students]

            # Search staff
            staff = db.query(User).filter(User.username.contains(query)).all()
            profiles = load_profiles()
            results["staff"] = []
            for u in staff:
                pr = profiles.get(u.username, {})
                results["staff"].append({
                    "username": u.username,
                    "role": u.role,
                    "occupation": pr.get('occupation'),
                    "qualifications": pr.get('qualifications')
                })

            # Search notifications/messages
            notifs = db.query(Notification).filter(Notification.payload.contains(query)).all()
            results["messages"] = [{"id": n.id, "type": n.type, "payload": (json.loads(n.payload) if n.payload else None), "created_at": n.created_at.isoformat()} for n in notifs]
        except Exception:
            # DB query failed (possible schema mismatch) — fall back to JSON
            db = None
    else:
        # JSON fallback
        data = load_data()
        
        # Search students
        students = [s for s in data.get('students', []) if query in s.get('name', '').lower()]
        results["students"] = [{"id": s.get('id'), "name": s.get('name'), "course": s.get('course'), "payment_status": s.get('payment_status', 'pending')} for s in students]
        
        # Search staff
        profiles = load_profiles()
        staff = []
        for u in data.get('users', []):
            username = u.get('username', '')
            if query in username.lower():
                pr = profiles.get(username, {})
                staff.append({
                    "username": username,
                    "role": u.get('role'),
                    "occupation": pr.get('occupation'),
                    "qualifications": pr.get('qualifications')
                })
        results["staff"] = staff
        
        # Search notifications
        notifs = [n for n in data.get('notifications', []) if query in json.dumps(n).lower()]
        results["messages"] = notifs
    
    return jsonify({"ok": True, "results": results})


@app.route('/api/update_payment_status', methods=['POST'])
def api_update_payment_status():
    if session.get('role') not in ['accountant', 'admin', 'principal']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    body = request.json or {}
    student_id = body.get('student_id')
    payment_status = body.get('payment_status')
    
    if not student_id or payment_status not in ['pending', 'partial', 'paid']:
        return jsonify({'ok': False, 'error': 'Invalid data'}), 400
    
    db = get_db()
    if db:
        s = db.query(Student).filter(Student.id == student_id).first()
        if not s:
            return jsonify({'ok': False, 'error': 'Student not found'}), 404
        s.payment_status = payment_status
        db.commit()
        
        # Notify principal of payment status change
        principal_notif = Notification(type='principal_notification', payload=json.dumps({
            'type': 'payment_status_update',
            'student_id': s.id,
            'name': s.name,
            'payment_status': payment_status,
            'updated_by': session.get('user')
        }))
        db.add(principal_notif)
        db.commit()
        
        return jsonify({'ok': True})
    
    # JSON fallback
    data = load_data()
    students = data.get('students', [])
    for s in students:
        if s.get('id') == int(student_id):
            s['payment_status'] = payment_status
            
            # Notify principal
            principal_notif = {
                "type": "principal_notification",
                "payload": {
                    "type": "payment_status_update",
                    "student_id": s['id'],
                    "name": s.get('name'),
                    "payment_status": payment_status,
                    "updated_by": session.get('user')
                }
            }
            data.setdefault('notifications', []).append(principal_notif)
            save_data(data)
            return jsonify({'ok': True})
    
    return jsonify({'ok': False, 'error': 'Student not found'}), 404


@app.route('/api/contact', methods=['POST'])
def api_contact():
    body = request.json or {}
    token = body.get('csrf_token')
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403
    name = body.get('name')
    email = body.get('email')
    message = body.get('message')
    if not name or not message:
        return jsonify({'ok': False, 'error': 'Missing fields'}), 400
    db = get_db()
    if db:
        c = Contact(name=name, email=email, message=message)
        db.add(c)
        db.commit()
        return jsonify({'ok': True})
    data = load_data()
    data.setdefault('contacts', []).append({'name': name, 'email': email, 'message': message})
    save_data(data)
    return jsonify({'ok': True})

@app.route('/api/notifications', methods=['GET'])
def api_notifications():
    # require session login
    if 'user' not in session:
        return jsonify({"ok": False, "error": "Login required"}), 403
    role = session.get('role')
    db = get_db()
    if db:
        rows = db.query(Notification).order_by(Notification.created_at.desc()).all()
        notifs = []
        for r in rows:
            try:
                payload = json.loads(r.payload)
            except Exception:
                payload = r.payload
            notifs.append({'id': r.id, 'type': r.type, 'payload': payload, 'created_at': r.created_at.isoformat()})
        if role == 'teacher':
            filtered = [n for n in notifs if n.get('type') == 'new_student']
        elif role == 'principal':
            filtered = notifs  # Principal sees all notifications
        else:
            filtered = notifs
        return jsonify({"notifications": filtered})
    data = load_data()
    role = session.get('role')
    notifs = data.get('notifications', [])
    if role == 'teacher':
        filtered = [n for n in notifs if n.get('type') == 'new_student']
    elif role == 'principal':
        filtered = notifs  # Principal sees all notifications
    else:
        filtered = notifs
    return jsonify({"notifications": filtered})


@app.route('/api/announcements', methods=['GET','POST'])
def api_announcements():
    db = get_db()
    # POST: create announcement (training_coordinator only)
    if request.method == 'POST':
        if session.get('role') != 'training_coordinator':
            return jsonify({'ok': False, 'error': 'Coordinator role required'}), 403
        body = request.json or {}
        title = body.get('title','').strip()
        body_text = body.get('body','').strip()
        if not title or not body_text:
            return jsonify({'ok': False, 'error': 'Missing fields'}), 400
        ann = {'id': None, 'title': title, 'body': body_text, 'author': session.get('user'), 'date': datetime.utcnow().isoformat()}
        data = load_data()
        anns = data.setdefault('announcements', [])
        ann['id'] = (max([a.get('id',0) for a in anns]) + 1) if anns else 1
        anns.append(ann)
        save_data(data)
        return jsonify({'ok': True, 'announcement': ann})

    # GET: list announcements (public)
    data = load_data()
    anns = data.get('announcements', [])
    # return most recent first
    anns_sorted = sorted(anns, key=lambda a: a.get('date',''), reverse=True)
    return jsonify({'ok': True, 'announcements': anns_sorted})


@app.route('/api/send_message', methods=['POST'])
def api_send_message():
    if 'user' not in session:
        return jsonify({'ok': False, 'error': 'Login required'}), 403
    body = request.json or {}
    subject = body.get('subject','').strip()
    message = body.get('message','').strip()
    recipient_role = body.get('recipient_role','admin')
    if not subject or not message:
        return jsonify({'ok': False, 'error': 'Missing fields'}), 400
    db = get_db()
    if db:
        # store as Contact for now
        try:
            c = Contact(name=session.get('user'), email=None, message=f"To:{recipient_role}\nSubject:{subject}\n{message}")
            db.add(c)
            db.commit()
            return jsonify({'ok': True})
        except Exception:
            pass
    data = load_data()
    msg = {'id': len(data.get('messages',[]))+1, 'sender': session.get('user'), 'subject': subject, 'message': message, 'recipient_role': recipient_role, 'date': datetime.utcnow().isoformat()}
    data.setdefault('messages', []).append(msg)
    save_data(data)
    return jsonify({'ok': True})


@app.route('/api/teacher/sign', methods=['POST'])
def api_teacher_sign():
    if 'user' not in session:
        return jsonify({'ok': False, 'error': 'Login required'}), 403
    teacher_name = session.get('user')
    # use server local time for sign window checks
    now = datetime.now()
    # Close signing window at 04:00 (saa 4 asubuhi) — after that, signing is disallowed
    if now.hour >= 4:
        return jsonify({'ok': False, 'error': 'Signing window closed (after 04:00)'}), 403
    date_str = now.strftime('%Y-%m-%d')
    time_in = now.strftime('%H:%M:%S')
    db = get_db()
    if db:
        # if DB had a teacher_attendance table this would save there; fallback to Contact table to record
        try:
            c = Contact(name=teacher_name, email=None, message=f"sign:{date_str} {time_in}")
            db.add(c)
            db.commit()
        except Exception:
            pass
    data = load_data()
    entry = {'id': len(data.get('teacher_attendance', []))+1, 'teacher_name': teacher_name, 'date': date_str, 'time_in': time_in}
    data.setdefault('teacher_attendance', []).append(entry)
    save_data(data)
    return jsonify({'ok': True, 'entry': entry})


@app.route('/api/teacher/attendance', methods=['GET'])
def api_teacher_attendance():
    if session.get('role') not in ['teacher', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    data = load_data()
    attendance_records = data.get('teacher_attendance', [])
    teacher_name = session.get('user')
    
    # Filter records for this teacher
    teacher_records = [r for r in attendance_records if r.get('teacher_name') == teacher_name]
    
    # Sort by date descending
    teacher_records.sort(key=lambda x: x.get('date', ''), reverse=True)
    
    # Calculate today's attendance (simplified)
    today = datetime.now().strftime('%Y-%m-%d')
    today_present = len([r for r in teacher_records if r.get('date') == today])
    
    # Get total students (simplified)
    total_students = len(data.get('students', []))
    
    return jsonify({
        'records': teacher_records[:20],  # Last 20 records
        'today_present': today_present,
        'total_students': total_students
    })


@app.route('/api/audit', methods=['GET'])
def api_audit():
    # admin-only quick viewer of recent audit log entries
    if session.get('role') != 'admin':
        return jsonify({'ok': False, 'error': 'Admin required'}), 403
    if not os.path.exists(AUDIT_LOG):
        return jsonify({'ok': True, 'entries': []})
    try:
        with open(AUDIT_LOG, 'r', encoding='utf-8') as f:
            lines = [l.strip() for l in f.read().splitlines() if l.strip()]
        lines = lines[-500:]
        entries = []
        for l in lines:
            try:
                entries.append(json.loads(l))
            except Exception:
                entries.append({'raw': l})
        return jsonify({'ok': True, 'entries': entries})
    except Exception:
        return jsonify({'ok': False, 'error': 'Unable to read audit log'}), 500


@app.route('/audit')
def audit_page():
    if session.get('role') != 'admin':
        return redirect(url_for('index'))
    return render_template('audit.html')

@app.route('/static/<path:path>')
def static_files(path):
    return send_from_directory(os.path.join(BASE, 'static'), path)


# Serve public web/ folder as /site
WEB_DIR = os.path.join(os.path.dirname(BASE), 'web')
@app.route('/site/<path:path>')
def site_static(path):
    return send_from_directory(WEB_DIR, path)

@app.route('/site')
def site_index():
    return send_from_directory(WEB_DIR, 'index.html')


@app.route('/student_view')
def student_view_page():
    # Public read-only student lookup page where a student can enter reg number
    return render_template('student_view.html')


@app.route('/student_dashboard')
def student_dashboard_page():
    reg = request.args.get('reg') or request.args.get('reg_no')
    if not reg:
        return redirect(url_for('student_view_page'))

    data = load_data()
    students = data.get('students', [])
    student = next((x for x in students if (x.get('reg_no') or '').upper() == reg.upper() or (x.get('exam_no') or '').upper() == reg.upper()), None)
    if not student:
        return redirect(url_for('student_view_page'))

    # Fetch results from results array or use sample data
    results_data = data.get('results', [])
    student_id = student.get('id')
    exam_no = student.get('exam_no')
    
    # Filter results for this student
    results = [r for r in results_data if r.get('student_id') == student_id or r.get('exam_no') == exam_no]
    
    # If no results found, use sample data
    if not results:
        results = [
            {'subject': 'Practical Skills', 'score': 82, 'grade': 'A-'},
            {'subject': 'Theory', 'score': 76, 'grade': 'B+'},
            {'subject': 'Workplace Safety', 'score': 79, 'grade': 'B+'},
            {'subject': 'Entrepreneurship', 'score': 84, 'grade': 'A-'}
        ]

    level_text = str(student.get('level', 'Level 1'))
    try:
        level_num = int(''.join(filter(str.isdigit, level_text)))
    except Exception:
        level_num = 1

    year_entered = student.get('entry_date')
    current_year = datetime.utcnow().year
    planned_year = student.get('expected_grad_year') or (current_year + 1)
    progress_pct = min(max(int(((current_year - (int(year_entered.split('-')[0]) if year_entered else current_year)) / max((planned_year - (int(year_entered.split('-')[0]) if year_entered else current_year)), 1)) * 100), 10), 100) if year_entered else (20 * level_num)

    payment_status = str(student.get('payment_status', 'pending')).lower()
    if payment_status == 'paid':
        due_amount = 0
        payment_note = 'Fully paid'
    elif payment_status == 'partial':
        due_amount = 150000
        payment_note = 'Partially paid, remaining balance required'
    else:
        due_amount = 300000
        payment_note = 'Payment pending. Please settle as soon as possible.'

    progress = {
        'percent': min(max(progress_pct, 5), 100),
        'status': 'On track' if progress_pct >= 50 else 'Keep engaged and complete assessments',
        'attendance': 86,
        'completed_modules': level_num * 5,
        'total_modules': level_num * 8
    }

    payment = {
        'status': payment_status,
        'due_amount': due_amount,
        'note': payment_note
    }

    # Ensure payments list exists for template
    if 'payments' not in student:
        student['payments'] = []
    return render_template('student_dashboard.html', student=student, results=results, progress=progress, payment=payment)


@app.route('/_routes')
def _routes():
    return jsonify({'routes': [str(r) for r in app.url_map.iter_rules()]})


@app.route('/api/student_by_reg', methods=['GET'])
def api_student_by_reg():
    reg = request.args.get('reg') or request.args.get('reg_no') or request.args.get('regno')
    if not reg:
        return jsonify({'ok': False, 'error': 'Missing registration number'}), 400

    db = get_db()
    meta_file = os.path.join(BASE, 'students_meta.json')
    meta = {}
    try:
        if os.path.exists(meta_file):
            meta = json.load(open(meta_file, 'r', encoding='utf-8'))
    except Exception:
        meta = {}

    if db:
        try:
            rows = db.query(Student).all()
        except Exception:
            rows = []
        for r in rows:
            try:
                extra = meta.get(str(r.id)) if isinstance(meta, dict) else None
                # check reg_no or exam_no stored in meta
                if extra and (extra.get('reg_no') == reg or extra.get('exam_no') == reg):
                    student = {'id': r.id, 'name': r.name, 'course': r.course, 'registered_by': r.registered_by, 'photo': r.photo, 'payment_status': r.payment_status}
                    student.update(extra)
                    return jsonify({'ok': True, 'student': student})
            except Exception:
                continue
        # if DB query failed or no matching DB record, continue to JSON fallback

    data = load_data()
    students = data.get('students', [])
    s = next((x for x in students if (x.get('reg_no') or '').upper() == reg.upper() or (x.get('exam_no') or '').upper() == reg.upper()), None)
    if not s:
        return jsonify({'ok': False, 'error': 'Not found'}), 404
    return jsonify({'ok': True, 'student': s})


@app.route('/api/student_login', methods=['POST'])
def api_student_login():
    body = request.json or {}
    reg = (body.get('reg_no') or '').strip()
    password = (body.get('password') or '').strip()
    if not reg or not password:
        return jsonify({'ok': False, 'error': 'Registration number and password are required'}), 400

    data = load_data()
    students = data.get('students', [])
    student = next((x for x in students if (x.get('reg_no') or '').upper() == reg.upper() or (x.get('exam_no') or '').upper() == reg.upper()), None)
    if not student:
        return jsonify({'ok': False, 'error': 'Student not found'}), 404

    expected_password = student.get('password')
    if not expected_password:
        # generate fallback password from registration number (remove slashes and prefix)
        expected_password = student.get('reg_no', '').replace('KMVTC/', '').replace('/', '').lower()

    if password != expected_password:
        return jsonify({'ok': False, 'error': 'Invalid registration number or password'}), 401

    # Create an ephemeral session for student
    session['user'] = student.get('reg_no')
    session['role'] = 'student'
    session['csrf_token'] = secrets.token_urlsafe(16)

    return jsonify({'ok': True, 'student': {'name': student.get('name'), 'reg_no': student.get('reg_no')}})


# ===== ACCOUNTANT DASHBOARD ROUTES AND APIS =====

@app.route('/accountant')
def accountant_page():
    if session.get('role') not in ['accountant', 'admin']:
        return redirect(url_for('index'))
    return render_template('accountant.html', active='accountant', user=session.get('user'), role=session.get('role'))


@app.route('/api/accountant/stats', methods=['GET'])
def api_accountant_stats():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    data = load_data()
    payments_file = os.path.join(BASE, 'payments.json')
    payments = []
    try:
        if os.path.exists(payments_file):
            payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        payments = []
    
    # Calculate statistics
    total_revenue = sum(float(p.get('amount', 0)) for p in payments)
    paid_students = len(set(p.get('student') for p in payments if p.get('student')))
    
    students = data.get('students', [])
    pending_count = len([s for s in students if s.get('payment_status') == 'pending'])
    
    return jsonify({
        'total_revenue': total_revenue,
        'paid_students': paid_students,
        'pending_payments': pending_count,
        'total_transactions': len(payments)
    })


@app.route('/api/accountant/recent_payments', methods=['GET'])
def api_accountant_recent_payments():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    limit = request.args.get('limit', 5, type=int)
    payments_file = os.path.join(BASE, 'payments.json')
    payments = []
    try:
        if os.path.exists(payments_file):
            payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        payments = []
    
    recent = sorted(payments, key=lambda p: p.get('date', ''), reverse=True)[:limit]
    return jsonify({'payments': recent})


@app.route('/api/accountant/payments', methods=['GET'])
def api_accountant_payments():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    payments_file = os.path.join(BASE, 'payments.json')
    payments = []
    try:
        if os.path.exists(payments_file):
            payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        payments = []
    
    return jsonify({'payments': payments})


@app.route('/api/accountant/record_payment', methods=['POST'])
def api_accountant_record_payment():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    body = request.json or {}
    required_fields = ['student', 'amount', 'method', 'date']
    if not all(body.get(f) for f in required_fields):
        return jsonify({'ok': False, 'error': 'Missing required fields'}), 400
    
    payments_file = os.path.join(BASE, 'payments.json')
    payments = []
    try:
        if os.path.exists(payments_file):
            payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        payments = []
    
    # Create payment record
    payment = {
        'id': len(payments) + 1,
        'student': body.get('student'),
        'amount': float(body.get('amount', 0)),
        'method': body.get('method'),
        'reference': body.get('reference', ''),
        'date': body.get('date'),
        'note': body.get('note', ''),
        'recorded_by': session.get('user'),
        'recorded_at': datetime.utcnow().isoformat()
    }
    
    payments.append(payment)
    try:
        json.dump(payments, open(payments_file, 'w', encoding='utf-8'), indent=2)
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500
    
    audit('record_payment', session.get('user'), {'student': body.get('student'), 'amount': body.get('amount')})
    return jsonify({'ok': True, 'payment': payment})


@app.route('/api/accountant/delete_payment', methods=['DELETE'])
def api_accountant_delete_payment():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    payments_file = os.path.join(BASE, 'payments.json')
    try:
        payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        return jsonify({'ok': False, 'error': 'Failed to load payments'}), 500
    
    # Find and remove payment
    original_len = len(payments)
    payments = [p for p in payments if p.get('id') != payment_id]
    
    if len(payments) == original_len:
        return jsonify({'ok': False, 'error': 'Payment not found'}), 404
    
    try:
        json.dump(payments, open(payments_file, 'w', encoding='utf-8'), indent=2)
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500
    
    audit('delete_payment', session.get('user'), {'payment_id': payment_id})
    return jsonify({'ok': True})


@app.route('/api/accountant/receipts', methods=['GET'])
def api_accountant_receipts():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    receipts_file = os.path.join(BASE, 'receipts.json')
    receipts = []
    try:
        if os.path.exists(receipts_file):
            receipts = json.load(open(receipts_file, 'r', encoding='utf-8'))
    except Exception:
        receipts = []
    
    return jsonify({'receipts': receipts})


@app.route('/api/accountant/upload_receipt', methods=['POST'])
def api_accountant_upload_receipt():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    token = request.form.get('csrf_token')
    if not token or session.get('csrf_token') != token:
        return jsonify({'ok': False, 'error': 'Invalid CSRF token'}), 403
    
    if 'file' not in request.files:
        return jsonify({'ok': False, 'error': 'No file provided'}), 400
    
    f = request.files['file']
    if f.filename == '':
        return jsonify({'ok': False, 'error': 'No file selected'}), 400
    
    filename = None
    if f:
        safe = secure_filename(f.filename)
        if safe:
            ts = datetime.utcnow().strftime('%Y%m%d%H%M%S')
            filename = f"{ts}_{safe}"
            p = os.path.join(UPLOAD_FOLDER, filename)
            try:
                f.save(p)
            except Exception:
                return jsonify({'ok': False, 'error': 'File upload failed'}), 500
    
    # Store receipt record
    receipts_file = os.path.join(BASE, 'receipts.json')
    receipts = []
    try:
        if os.path.exists(receipts_file):
            receipts = json.load(open(receipts_file, 'r', encoding='utf-8'))
    except Exception:
        receipts = []
    
    receipt = {
        'id': len(receipts) + 1,
        'payment_id': request.form.get('payment_id', ''),
        'filename': filename,
        'description': request.form.get('description', ''),
        'uploaded_by': session.get('user'),
        'uploaded_at': datetime.utcnow().isoformat()
    }
    
    receipts.append(receipt)
    try:
        json.dump(receipts, open(receipts_file, 'w', encoding='utf-8'), indent=2)
    except Exception:
        pass
    
    audit('upload_receipt', session.get('user'), {'payment_id': request.form.get('payment_id'), 'filename': filename})
    return jsonify({'ok': True, 'receipt': receipt})


@app.route('/api/accountant/receipt/<int:receipt_id>', methods=['GET'])
def api_accountant_get_receipt(receipt_id):
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    receipts_file = os.path.join(BASE, 'receipts.json')
    try:
        receipts = json.load(open(receipts_file, 'r', encoding='utf-8'))
    except Exception:
        return jsonify({'ok': False, 'error': 'Receipts file not found'}), 404
    
    receipt = next((r for r in receipts if r.get('id') == receipt_id), None)
    if not receipt:
        return jsonify({'ok': False, 'error': 'Receipt not found'}), 404
    
    filename = receipt.get('filename')
    if filename:
        filepath = os.path.join(UPLOAD_FOLDER, filename)
        if os.path.exists(filepath):
            return send_from_directory(UPLOAD_FOLDER, filename)
    
    return jsonify({'ok': False, 'error': 'File not found'}), 404


@app.route('/api/accountant/reports', methods=['GET'])
def api_accountant_reports():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    payments_file = os.path.join(BASE, 'payments.json')
    try:
        payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        payments = []
    
    data = load_data()
    students = data.get('students', [])
    
    total_income = sum(float(p.get('amount', 0)) for p in payments)
    
    # Current month income
    from datetime import datetime as dt
    current_month = dt.now().month
    current_year = dt.now().year
    monthly_income = sum(float(p.get('amount', 0)) for p in payments 
                        if p.get('date') and int(p.get('date', '').split('-')[1]) == current_month 
                        and int(p.get('date', '').split('-')[0]) == current_year)
    
    # Completion rate
    paid_count = len([s for s in students if s.get('payment_status') == 'paid'])
    completion_rate = paid_count / len(students) if students else 0
    
    # Average transaction
    avg_transaction = total_income / len(payments) if payments else 0
    
    # Payment methods breakdown
    methods = {'cash': 0, 'bank_transfer': 0, 'mobile_money': 0, 'check': 0}
    for p in payments:
        method = p.get('method', 'cash')
        if method in methods:
            methods[method] += float(p.get('amount', 0))
    
    return jsonify({
        'total_income': total_income,
        'monthly_income': monthly_income,
        'completion_rate': completion_rate,
        'avg_transaction': avg_transaction,
        'payment_methods': methods
    })


@app.route('/api/accountant/export_pdf', methods=['GET'])
def api_accountant_export_pdf():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    # Simple text-based PDF export (placeholder)
    from io import BytesIO
    bio = BytesIO()
    bio.write(b"KMVTC Financial Report\n")
    bio.write(b"======================\n\n")
    
    payments_file = os.path.join(BASE, 'payments.json')
    try:
        payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        payments = []
    
    bio.write(f"Total Payments: {len(payments)}\n".encode())
    bio.write(f"Total Revenue: TZS {sum(float(p.get('amount', 0)) for p in payments):,.2f}\n".encode())
    bio.seek(0)
    
    return send_file(bio, mimetype='application/pdf', download_name='financial-report.pdf')


@app.route('/api/accountant/export_csv', methods=['GET'])
def api_accountant_export_csv():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    import csv
    from io import StringIO
    
    payments_file = os.path.join(BASE, 'payments.json')
    try:
        payments = json.load(open(payments_file, 'r', encoding='utf-8'))
    except Exception:
        payments = []
    
    # Create CSV
    sio = StringIO()
    writer = csv.DictWriter(sio, fieldnames=['id', 'student', 'amount', 'method', 'reference', 'date', 'recorded_by'])
    writer.writeheader()
    for p in payments:
        writer.writerow(p)
    
    sio.seek(0)
    return send_file(
        sio,
        mimetype='text/csv',
        download_name='payments-export.csv', as_attachment=True
    )


@app.route('/api/accountant/settings', methods=['GET', 'POST'])
def api_accountant_settings():
    if session.get('role') not in ['accountant', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    settings_file = os.path.join(BASE, 'accountant_settings.json')
    
    if request.method == 'GET':
        settings = {}
        try:
            if os.path.exists(settings_file):
                settings = json.load(open(settings_file, 'r', encoding='utf-8'))
        except Exception:
            settings = {}
        
        defaults = {
            'auto_receipt_gen': False,
            'notify_on_payment': True,
            'require_review': False,
            'enable_bulk_actions': True
        }
        for k, v in defaults.items():
            if k not in settings:
                settings[k] = v
        return jsonify(settings)
    
    elif request.method == 'POST':
        body = request.json or {}
        try:
            json.dump(body, open(settings_file, 'w', encoding='utf-8'), indent=2)
        except Exception as e:
            return jsonify({'ok': False, 'error': str(e)}), 500
        
        audit('update_accountant_settings', session.get('user'), body)
        return jsonify({'ok': True})


# ===== TEACHER DASHBOARD ROUTES AND APIS =====

@app.route('/teacher')
def teacher_page():
    if session.get('role') not in ['teacher', 'admin']:
        return redirect(url_for('index'))
    return render_template('teacher.html', active='teacher', user=session.get('user'), role=session.get('role'))


@app.route('/api/teacher/stats', methods=['GET'])
def api_teacher_stats():
    if session.get('role') not in ['teacher', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    data = load_data()
    students = data.get('students', [])
    teacher_name = session.get('user')
    
    # Calculate teacher-specific stats
    total_students = len([s for s in students if s.get('status') == 'active'])
    today = datetime.now().strftime('%Y-%m-%d')
    
    # Get today's attendance (simplified - in real app would have attendance records)
    today_attendance = 0
    
    # Get unread messages (simplified)
    unread_messages = 0
    
    # Teaching days this month
    current_month = datetime.now().month
    teaching_days = 0  # Would need attendance records to calculate
    
    return jsonify({
        'total_students': total_students,
        'today_attendance': today_attendance,
        'unread_messages': unread_messages,
        'teaching_days': teaching_days
    })


@app.route('/api/teacher/students', methods=['GET'])
def api_teacher_students():
    if session.get('role') not in ['teacher', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    data = load_data()
    students = data.get('students', [])
    
    # Return active students (simplified - in real app would filter by assigned teacher)
    active_students = [s for s in students if s.get('status') == 'active']
    
    return jsonify({'students': active_students})


@app.route('/api/teacher/message', methods=['POST'])
def api_teacher_message():
    if session.get('role') not in ['teacher', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    body = request.json or {}
    teacher_name = session.get('user')
    
    # Create message record
    message = {
        'id': len(data.get('messages', [])) + 1,
        'from': teacher_name,
        'to': body.get('recipient'),
        'subject': body.get('subject'),
        'body': body.get('body'),
        'date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'read': False
    }
    
    data = load_data()
    if 'messages' not in data:
        data['messages'] = []
    data['messages'].append(message)
    save_data(data)
    
    audit('teacher_message_sent', teacher_name, message)
    return jsonify({'ok': True})


@app.route('/api/teacher/messages', methods=['GET'])
def api_teacher_messages():
    if session.get('role') not in ['teacher', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    data = load_data()
    messages = data.get('messages', [])
    teacher_name = session.get('user')
    
    # Get messages sent by this teacher
    teacher_messages = [m for m in messages if m.get('from') == teacher_name]
    
    return jsonify({'messages': teacher_messages})


@app.route('/api/teacher/profile', methods=['GET'])
def api_teacher_profile():
    if session.get('role') not in ['teacher', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    teacher_name = session.get('user')
    data = load_data()
    
    # Get teacher attendance records
    attendance_records = data.get('teacher_attendance', [])
    teacher_records = [r for r in attendance_records if r.get('teacher_name') == teacher_name]
    
    # Calculate stats
    total_days = len(teacher_records)
    students_taught = len(data.get('students', []))  # Simplified
    attendance_rate = 95  # Simplified - would calculate from actual records
    
    return jsonify({
        'name': teacher_name,
        'join_date': '2024-01-01',  # Would come from user records
        'students_taught': students_taught,
        'attendance_rate': attendance_rate,
        'total_days': total_days
    })


# ===== REGISTRATION OFFICER DASHBOARD ROUTES AND APIS =====

@app.route('/regofficer')
def regofficer_page():
    if session.get('role') not in ['registration_officer', 'admin']:
        return redirect(url_for('index'))
    return render_template('regofficer.html', active='regofficer', user=session.get('user'), role=session.get('role'))


@app.route('/api/regofficer/stats', methods=['GET'])
def api_regofficer_stats():
    if session.get('role') not in ['registration_officer', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    data = load_data()
    students = data.get('students', [])
    current_year = datetime.utcnow().year
    new_registrations = len([s for s in students if s.get('entry_date', '').startswith(str(current_year))])
    pending_approvals = len([s for s in students if s.get('status') == 'pending'])
    completed_forms = len([s for s in students if s.get('status') in ['approved', 'active']])
    return jsonify({'ok': True, 'total_students': len(students), 'new_registrations': new_registrations, 'pending_approvals': pending_approvals, 'completed_forms': completed_forms})


@app.route('/api/regofficer/recent_registrations', methods=['GET'])
def api_regofficer_recent_registrations():
    if session.get('role') not in ['registration_officer', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    data = load_data()
    students = data.get('students', [])
    recent = sorted(students, key=lambda x: x.get('entry_date', ''), reverse=True)[:10]
    registrations = [{'id': s.get('id'), 'name': s.get('name'), 'course': s.get('course'), 'level': s.get('level'), 'date': s.get('entry_date'), 'status': s.get('status')} for s in recent]
    return jsonify({'ok': True, 'registrations': registrations})


@app.route('/api/regofficer/reports_data', methods=['GET'])
def api_regofficer_reports_data():
    if session.get('role') not in ['registration_officer', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    data = load_data()
    students = data.get('students', [])
    course_counts = {}
    for s in students:
        course = s.get('course', 'Unknown')
        course_counts[course] = course_counts.get(course, 0) + 1
    total = len(students)
    active = len([s for s in students if s.get('status') == 'approved'])
    completion_rate = f"{int((active / total) * 100) if total > 0 else 0}%"
    return jsonify({'ok': True, 'course_distribution': course_counts, 'total_registered': total, 'monthly_registered': new_registrations if (new_registrations := len([s for s in students if s.get('entry_date', '').startswith(str(datetime.utcnow().year))])) else 0, 'active_students': active, 'completion_rate': completion_rate})


@app.route('/api/regofficer/profile', methods=['GET'])
def api_regofficer_profile():
    if session.get('role') not in ['registration_officer', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    return jsonify({'ok': True, 'name': session.get('user'), 'join_date': '2024-01-01'})


# ===== TRAINING COORDINATOR DASHBOARD ROUTES AND APIS =====

@app.route('/training_coordinator')
def training_coordinator_page():
    if session.get('role') not in ['training_coordinator', 'admin']:
        return redirect(url_for('index'))

    data = load_data()
    students = data.get('students', [])
    results = data.get('results', [])
    notifications = data.get('notifications', [])
    attendance = data.get('training_attendance', [])

    stats = {
        'total_students': len(students),
        'total_results': len(results),
        'attendance_count': len([a for a in attendance if a.get('user') == session.get('user')]),
        'notifications_count': len([n for n in notifications if n.get('type') in ('new_student', 'training_coordinator_notification')])
    }

    # Define basic subjects for dropdowns (or derive from existing results)
    subjects = sorted(list({r.get('subject') for r in results if r.get('subject')}))
    if not subjects:
        subjects = [
            'ELECTRICAL INSTALLATION', 'COMPUTER APPLICATION', 'MATHEMATICS FOR ENGINEERING',
            'COMPUTER MATHEMATICS', 'TECHNICAL DRAWING', 'LIFE SKILLS',
            'ENTREPRENEURSHIP SKILLS', 'MOTOR VEHICLES MECHANICS',
            'DESIGNING SEWING AND CLOTHING TECHNOLOGY', 'INFORMATION AND COMMUNICATION TECHNOLOGY',
            'CARPENTRY AND JOINERY', 'ENGLISH AND COMMUNICATION'
        ]

    return render_template('training_coordinator.html', active='training_coordinator', user=session.get('user'), role=session.get('role'), stats=stats, subjects=subjects)


@app.route('/api/search_student', methods=['POST'])
def api_search_student():
    if session.get('role') not in ['training_coordinator', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    body = request.json or {}
    exam_no = body.get('exam_no', '').strip()
    reg_no = body.get('reg_no', '').strip()
    
    data = load_data()
    students = data.get('students', [])
    
    # Search by exam_no or reg_no
    student = None
    if exam_no:
        student = next((s for s in students if s.get('exam_no', '').lower() == exam_no.lower()), None)
    elif reg_no:
        student = next((s for s in students if s.get('reg_no', '').lower() == reg_no.lower()), None)
    
    if not student:
        return jsonify({'ok': False, 'error': 'Student not found'}), 404
    
    return jsonify({'ok': True, 'student': student})


@app.route('/api/save_results', methods=['POST'])
def api_save_results():
    if session.get('role') not in ['training_coordinator', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    body = request.json or {}
    
    # Validate required fields
    required_fields = ['student_id', 'exam_no', 'result_type', 'month', 'intake', 'exam', 'year', 'subject']
    for field in required_fields:
        if not body.get(field):
            return jsonify({'ok': False, 'error': f'Missing required field: {field}'}), 400
    
    data = load_data()
    results = data.get('results', [])
    
    # Generate unique result ID
    result_id = max([r.get('id', 0) for r in results], default=0) + 1
    
    # Create result entry
    result_entry = {
        'id': result_id,
        'student_id': body.get('student_id'),
        'exam_no': body.get('exam_no'),
        'result_type': body.get('result_type'),
        'month': body.get('month'),
        'intake': body.get('intake'),
        'exam': body.get('exam'),
        'year': body.get('year'),
        'score': body.get('score', 0),
        'grade': body.get('grade', ''),
        'subject': body.get('subject', ''),
        'remarks': body.get('remarks', ''),
        'entered_by': session.get('user', ''),
        'entered_date': body.get('entered_date', datetime.utcnow().strftime('%Y-%m-%d'))
    }
    
    results.append(result_entry)
    data['results'] = results
    save_data(data)
    
    return jsonify({'ok': True, 'message': 'Results saved successfully', 'result_id': result_id})


@app.route('/api/training_coordinator/notifications', methods=['GET'])
def api_training_coordinator_notifications():
    if session.get('role') not in ['training_coordinator', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    data = load_data()
    notifications = data.get('notifications', [])
    filtered = [n for n in notifications if n.get('type') in ('new_student', 'training_coordinator_notification', 'general')]
    sorted_notes = sorted(filtered, key=lambda x: x.get('timestamp', ''), reverse=True)
    return jsonify({'ok': True, 'notifications': sorted_notes})


@app.route('/api/training_coordinator/message', methods=['POST'])
def api_training_coordinator_message():
    if session.get('role') not in ['training_coordinator', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    body = request.json or {}
    recipient = body.get('recipient', '').strip()
    message = body.get('message', '').strip()
    if not recipient or not message:
        return jsonify({'ok': False, 'error': 'Recipient and message are required'}), 400

    data = load_data()
    notes = data.setdefault('notifications', [])
    note_entry = {
        'id': max([n.get('id', 0) for n in notes], default=0) + 1,
        'type': 'training_coordinator_notification',
        'from': session.get('user'),
        'to': recipient,
        'message': message,
        'timestamp': datetime.utcnow().isoformat()
    }
    notes.append(note_entry)
    data['notifications'] = notes
    save_data(data)
    return jsonify({'ok': True, 'success': True, 'message': 'Message sent successfully'})


@app.route('/api/training_coordinator/attendance', methods=['GET'])
def api_training_coordinator_attendance():
    if session.get('role') not in ['training_coordinator', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    data = load_data()
    attendance = data.get('training_attendance', [])
    attendance_sorted = sorted(attendance, key=lambda x: (x.get('date',''), x.get('time','')), reverse=True)
    return jsonify({'ok': True, 'attendance': attendance_sorted})


@app.route('/api/training_coordinator/sign_attendance', methods=['POST'])
def api_training_coordinator_sign_attendance():
    if session.get('role') not in ['training_coordinator', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    body = request.json or {}
    note = body.get('note', '')
    user = session.get('user')
    today = datetime.utcnow().strftime('%Y-%m-%d')
    now_time = datetime.utcnow().strftime('%H:%M:%S')
    data = load_data()
    attendance = data.setdefault('training_attendance', [])
    existing = next((a for a in attendance if a.get('user') == user and a.get('date') == today), None)
    if existing:
        return jsonify({'ok': False, 'error': 'Already signed in today', 'entry': existing}), 403
    entry = {'user': user, 'date': today, 'time': now_time, 'note': note}
    attendance.append(entry)
    data['training_attendance'] = attendance
    save_data(data)
    return jsonify({'ok': True, 'message': 'Attendance signed successfully', 'entry': entry})


@app.route('/api/student_results/<int:student_id>', methods=['GET'])
def api_student_results(student_id):
    data = load_data()
    results = data.get('results', [])
    
    # Get results for this student
    student_results = [r for r in results if r.get('student_id') == student_id]
    
    # Sort by entered_date (newest first), then year and month for fallback
    month_order = ['January', 'February', 'March', 'April', 'May', 'June', 
                   'July', 'August', 'September', 'October', 'November', 'December']

    def result_sort_key(x):
        entered = x.get('entered_date')
        if entered:
            return (0, entered)
        return (1, str(x.get('year', '0')).zfill(4) + '-' + str(month_order.index(x.get('month', 'January'))).zfill(2))

    student_results.sort(key=result_sort_key, reverse=True)

    return jsonify({'ok': True, 'results': student_results})


@app.route('/api/delete_result/<int:result_id>', methods=['DELETE'])
def api_delete_result(result_id):
    if session.get('role') not in ['training_coordinator', 'admin']:
        return jsonify({'ok': False, 'error': 'Access denied'}), 403
    
    data = load_data()
    results = data.get('results', [])
    
    # Remove the result
    original_count = len(results)
    results = [r for r in results if r.get('id') != result_id]
    
    if len(results) == original_count:
        return jsonify({'ok': False, 'error': 'Result not found'}), 404
    
    data['results'] = results
    save_data(data)
    
    return jsonify({'ok': True, 'message': 'Result deleted successfully'})



# Registration form route (open to all, no login required)
@app.route('/register', methods=['GET', 'POST'])
def register_applicant():
    error = None
    if request.method == 'POST':
        # Collect form data
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        course = request.form.get('course', '').strip()
        age = request.form.get('age', '').strip()
        education = request.form.get('education', '').strip()
        level = request.form.get('level', '').strip()
        entry_date = datetime.utcnow().strftime('%Y-%m-%d')
        # Load existing applicants
        data = load_data()
        students = data.get('students', [])
        # Enforce one application per email per level
        duplicate = next((s for s in students if s.get('email', '').lower() == email and s.get('level', '') == level), None)
        if duplicate:
            error = 'You have already applied for this study level with this email.'
        elif not (name and email and course and age and education and level):
            error = 'All fields are required.'
        else:
            # Save new applicant
            new_app = {
                'name': name,
                'email': email,
                'course': course,
                'age': age,
                'education': education,
                'level': level,
                'entry_date': entry_date,
                'status': 'pending',
            }
            students.append(new_app)
            data['students'] = students
            save_data(data)
            return render_template('register_submitted.html', name=name)
    return render_template('register.html', error=error)


# Fix /apply to redirect to /register
@app.route('/apply')
def apply_now_page():
    return redirect(url_for('register_applicant'))


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=True)
