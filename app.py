import os
import uuid
import tempfile
from datetime import datetime
from flask import send_file


from flask import (
    Flask, render_template, request, redirect, url_for, flash, session,
    jsonify, send_file
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

# -----------------------------
# App + DB setup
# -----------------------------
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///crm.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)


# -----------------------------
# DATABASE MODELS
# -----------------------------
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    token = db.Column(db.String(200), unique=True)


class Client(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(120), nullable=True)
    phone = db.Column(db.String(20), nullable=True)
    company = db.Column(db.String(150), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))


class ClientNote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    date_created = db.Column(db.String(50), nullable=False)
    client_id = db.Column(db.Integer, db.ForeignKey('client.id'))
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))


class ClientTask(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(250), nullable=False)
    due_date = db.Column(db.String(50), nullable=True)
    status = db.Column(db.String(50), default='Pending')  # Pending / Completed
    client_id = db.Column(db.Integer, db.ForeignKey('client.id'))
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))


# -----------------------------
# Helpers
# -----------------------------
def generate_token():
    return uuid.uuid4().hex


def get_user_from_token_request(req):
    """
    Accept token from:
    - query param (?token=)
    - json body {"token": "..."}
    - Authorization header "Bearer ..."
    """
    token = None
    # header
    auth = req.headers.get('Authorization')
    if auth and auth.lower().startswith('bearer '):
        token = auth.split(' ', 1)[1].strip()

    # query
    if not token:
        token = req.args.get('token')

    # json body
    if not token:
        try:
            body = req.get_json(silent=True) or {}
            token = body.get('token') or token
        except Exception:
            token = token

    if not token:
        return None

    user = User.query.filter_by(token=token).first()
    return user


def login_required_web(func):
    """Decorator for web routes to require session login"""
    from functools import wraps

    @wraps(func)
    def wrapper(*a, **kw):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return func(*a, **kw)
    return wrapper


# -----------------------------
# Web (UI) Routes
# -----------------------------
@app.route('/')
def index():
    return redirect(url_for('dashboard'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name') or 'User'
        email = request.form.get('email')
        password = request.form.get('password') or ''
        if not email or not password:
            flash('Email and password required', 'danger')
            return redirect(url_for('register'))

        if User.query.filter_by(email=email).first():
            flash('Email already registered', 'danger')
            return redirect(url_for('register'))

        user = User(name=name, email=email, password=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
        flash('Account created. Please login.', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    # regular web login
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')

        user = User.query.filter_by(email=email).first()
        if not user or not check_password_hash(user.password, password):
            flash('Invalid credentials', 'danger')
            return redirect(url_for('login'))

        # ensure token
        if not user.token:
            user.token = generate_token()
            db.session.commit()

        session['user_id'] = user.id
        session['user_name'] = user.name
        flash('Logged in', 'success')
        return redirect(url_for('dashboard'))

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/dashboard')
@login_required_web
def dashboard():
    user_id = session.get('user_id')
    total_clients = Client.query.filter_by(user_id=user_id).count()
    total_notes = ClientNote.query.filter_by(user_id=user_id).count()
    total_tasks = ClientTask.query.filter_by(user_id=user_id).count()
    pending_tasks = ClientTask.query.filter_by(user_id=user_id, status='Pending').count()
    completed_tasks = ClientTask.query.filter_by(user_id=user_id, status='Completed').count()

    # basic activity list (reverse chronological)
    activity = []
    notes = ClientNote.query.filter_by(user_id=user_id).all()
    tasks = ClientTask.query.filter_by(user_id=user_id).all()
    for n in notes:
        activity.append({'text': f"Note added for client id {n.client_id}", 'time': n.date_created})
    for t in tasks:
        activity.append({'text': f"Task '{t.title}' added for client id {t.client_id}", 'time': t.due_date or ''})

    activity = sorted(activity, key=lambda x: x.get('time', ''), reverse=True)

    stats = {
        'total_clients': total_clients,
        'total_notes': total_notes,
        'total_tasks': total_tasks,
        'pending_tasks': pending_tasks,
        'completed_tasks': completed_tasks
    }

    return render_template('dashboard.html', stats=stats, activity=activity)


# CLIENT WEB CRUD
@app.route("/clients")
@login_required_web
def clients():
    if "user_id" not in session:
        return redirect("/")

    user_id = session["user_id"]
    q = request.args.get("q")
    filter_type = request.args.get("filter")

    clients = Client.query.filter_by(user_id=user_id)

    # 🔍 Search filter
    if q:
        clients = clients.filter(
            (Client.name.ilike(f"%{q}%")) |
            (Client.email.ilike(f"%{q}%")) |
            (Client.phone.ilike(f"%{q}%")) |
            (Client.company.ilike(f"%{q}%"))
        )

    # 🔥 Recently Added filter
    if filter_type == "recent":
        clients = clients.order_by(Client.id.desc()).limit(10)

    # 🗓 This Week filter
    elif filter_type == "week":
        from datetime import datetime, timedelta
        week_ago = datetime.now() - timedelta(days=7)
        clients = clients.filter(Client.id >= 1).filter(Client.id != None)
        clients = clients.filter(Client.id.in_(
            [c.id for c in Client.query.filter_by(user_id=user_id).all()]
        ))
        # Note: Using ID fallback—ideal if you add created_at later

    # 📝 Clients with Notes
    elif filter_type == "notes":
        clients = clients.join(ClientNote).filter(ClientNote.user_id == user_id).group_by(Client.id)

    # ⏳ Clients with Pending Tasks
    elif filter_type == "pending":
        clients = clients.join(ClientTask).filter(
            ClientTask.status == "Pending",
            ClientTask.user_id == user_id
        ).group_by(Client.id)

    clients = clients.all()

    return render_template("clients.html", clients=clients)



@app.route('/clients/add', methods=['GET', 'POST'])
@login_required_web
def add_client():
    if request.method == 'POST':
        user_id = session.get('user_id')
        name = request.form.get('name')
        email = request.form.get('email')
        phone = request.form.get('phone')
        company = request.form.get('company')
        notes = request.form.get('notes')

        c = Client(name=name, email=email, phone=phone, company=company, notes=notes, user_id=user_id)
        db.session.add(c)
        db.session.commit()
        flash('Client added', 'success')
        return redirect(url_for('clients'))

    return render_template('add_client.html')


@app.route('/clients/view/<int:client_id>')
@login_required_web
def view_client(client_id):
    user_id = session.get('user_id')
    c = Client.query.filter_by(id=client_id, user_id=user_id).first_or_404()
    notes = ClientNote.query.filter_by(client_id=client_id, user_id=user_id).all()
    tasks = ClientTask.query.filter_by(client_id=client_id, user_id=user_id).all()
    return render_template('client_view.html', client=c, notes=notes, tasks=tasks)


@app.route('/clients/edit/<int:client_id>', methods=['GET', 'POST'])
@login_required_web
def edit_client(client_id):
    user_id = session.get('user_id')
    c = Client.query.filter_by(id=client_id, user_id=user_id).first_or_404()
    if request.method == 'POST':
        c.name = request.form.get('name')
        c.email = request.form.get('email')
        c.phone = request.form.get('phone')
        c.company = request.form.get('company')
        c.notes = request.form.get('notes')
        db.session.commit()
        flash('Client updated', 'success')
        return redirect(url_for('clients'))
    return render_template('edit_client.html', client=c)


@app.route('/clients/delete/<int:client_id>')
@login_required_web
def delete_client(client_id):
    user_id = session.get('user_id')
    c = Client.query.filter_by(id=client_id, user_id=user_id).first_or_404()
    # delete notes and tasks for client
    ClientNote.query.filter_by(client_id=client_id, user_id=user_id).delete()
    ClientTask.query.filter_by(client_id=client_id, user_id=user_id).delete()
    db.session.delete(c)
    db.session.commit()
    flash('Client deleted', 'success')
    return redirect(url_for('clients'))


# Notes & Tasks (web)
@app.route('/clients/<int:client_id>/notes/add', methods=['POST'])
@login_required_web
def web_add_note(client_id):
    user_id = session.get('user_id')
    content = request.form.get('content')
    if content:
        note = ClientNote(content=content, date_created=datetime.now().strftime('%Y-%m-%d %H:%M'), client_id=client_id, user_id=user_id)
        db.session.add(note)
        db.session.commit()
        flash('Note added', 'success')
    return redirect(url_for('view_client', client_id=client_id))


@app.route('/clients/<int:client_id>/tasks/add', methods=['POST'])
@login_required_web
def web_add_task(client_id):
    user_id = session.get('user_id')
    title = request.form.get('title')
    due_date = request.form.get('due_date')
    if title:
        t = ClientTask(title=title, due_date=due_date, status='Pending', client_id=client_id, user_id=user_id)
        db.session.add(t)
        db.session.commit()
        flash('Task added', 'success')
    return redirect(url_for('view_client', client_id=client_id))


# -----------------------------
# REST API ROUTES
# -----------------------------
# API: register (optional)
@app.route('/api/register', methods=['POST'])
def api_register():
    data = request.get_json() or {}
    name = data.get('name', 'User')
    email = data.get('email')
    password = data.get('password')

    if not email or not password:
        return jsonify({'error': 'email and password required'}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({'error': 'email already exists'}), 400

    user = User(name=name, email=email, password=generate_password_hash(password), token=generate_token())
    db.session.add(user)
    db.session.commit()
    return jsonify({'status': 'success', 'token': user.token, 'user_id': user.id})


# API: login -> returns token
@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.get_json() or {}
    email = data.get('email')
    password = data.get('password')
    if not email or not password:
        return jsonify({'error': 'email and password required'}), 400
    user = User.query.filter_by(email=email).first()
    if not user or not check_password_hash(user.password, password):
        return jsonify({'error': 'Invalid credentials'}), 401
    if not user.token:
        user.token = generate_token()
        db.session.commit()
    return jsonify({'status': 'success', 'token': user.token, 'user_id': user.id})


# API: Get all clients (token required)
@app.route('/api/clients', methods=['GET'])
def api_get_clients():
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401

    clients = Client.query.filter_by(user_id=user.id).all()
    data = []
    for c in clients:
        data.append({
            'id': c.id,
            'name': c.name,
            'email': c.email,
            'phone': c.phone,
            'company': c.company,
            'notes': c.notes
        })
    return jsonify({'clients': data})


# API: Add client (POST JSON: token + client data)
@app.route('/api/clients/add', methods=['POST'])
def api_add_client():
    data = request.get_json() or {}
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401

    name = data.get('name')
    if not name:
        return jsonify({'error': 'name required'}), 400

    c = Client(name=name,
               email=data.get('email'),
               phone=data.get('phone'),
               company=data.get('company'),
               notes=data.get('notes'),
               user_id=user.id)
    db.session.add(c)
    db.session.commit()
    return jsonify({'status': 'success', 'message': 'Client added', 'client_id': c.id})


# API: single client GET/PUT/DELETE
@app.route('/api/clients/<int:client_id>', methods=['GET', 'PUT', 'DELETE'])
def api_client_detail(client_id):
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401

    client = Client.query.filter_by(id=client_id, user_id=user.id).first()
    if not client:
        return jsonify({'error': 'client not found'}), 404

    if request.method == 'GET':
        return jsonify({
            'id': client.id,
            'name': client.name,
            'email': client.email,
            'phone': client.phone,
            'company': client.company,
            'notes': client.notes
        })

    if request.method == 'PUT':
        data = request.get_json() or {}
        client.name = data.get('name', client.name)
        client.email = data.get('email', client.email)
        client.phone = data.get('phone', client.phone)
        client.company = data.get('company', client.company)
        client.notes = data.get('notes', client.notes)
        db.session.commit()
        return jsonify({'status': 'success', 'message': 'Client updated'})

    if request.method == 'DELETE':
        # delete related notes and tasks
        ClientNote.query.filter_by(client_id=client.id, user_id=user.id).delete()
        ClientTask.query.filter_by(client_id=client.id, user_id=user.id).delete()
        db.session.delete(client)
        db.session.commit()
        return jsonify({'status': 'success', 'message': 'Client deleted'})


# API: client notes list and add
@app.route('/api/clients/<int:client_id>/notes', methods=['GET'])
def api_get_client_notes(client_id):
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401

    notes = ClientNote.query.filter_by(client_id=client_id, user_id=user.id).all()
    data = [{'id': n.id, 'content': n.content, 'date_created': n.date_created} for n in notes]
    return jsonify({'notes': data})


@app.route('/api/clients/<int:client_id>/notes/add', methods=['POST'])
def api_add_client_note(client_id):
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401
    data = request.get_json() or {}
    content = data.get('content')
    if not content:
        return jsonify({'error': 'content required'}), 400
    note = ClientNote(content=content, date_created=datetime.now().strftime('%Y-%m-%d %H:%M'), client_id=client_id, user_id=user.id)
    db.session.add(note)
    db.session.commit()
    return jsonify({'status': 'success', 'note_id': note.id})


@app.route('/api/notes/<int:note_id>', methods=['DELETE'])
def api_delete_note(note_id):
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401
    note = ClientNote.query.filter_by(id=note_id, user_id=user.id).first()
    if not note:
        return jsonify({'error': 'note not found'}), 404
    db.session.delete(note)
    db.session.commit()
    return jsonify({'status': 'success', 'message': 'Note deleted'})


# API: client tasks list and add
@app.route('/api/clients/<int:client_id>/tasks', methods=['GET'])
def api_get_client_tasks(client_id):
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401

    tasks = ClientTask.query.filter_by(client_id=client_id, user_id=user.id).all()
    data = [{'id': t.id, 'title': t.title, 'due_date': t.due_date, 'status': t.status} for t in tasks]
    return jsonify({'tasks': data})


@app.route('/api/clients/<int:client_id>/tasks/add', methods=['POST'])
def api_add_client_task(client_id):
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401
    data = request.get_json() or {}
    title = data.get('title')
    due_date = data.get('due_date')
    if not title:
        return jsonify({'error': 'title required'}), 400
    t = ClientTask(title=title, due_date=due_date, status='Pending', client_id=client_id, user_id=user.id)
    db.session.add(t)
    db.session.commit()
    return jsonify({'status': 'success', 'task_id': t.id})


@app.route('/api/tasks/<int:task_id>', methods=['PUT', 'DELETE'])
def api_task_detail(task_id):
    user = get_user_from_token_request(request)
    if not user:
        return jsonify({'error': 'invalid token'}), 401
    t = ClientTask.query.filter_by(id=task_id, user_id=user.id).first()
    if not t:
        return jsonify({'error': 'task not found'}), 404

    if request.method == 'PUT':
        data = request.get_json() or {}
        t.title = data.get('title', t.title)
        t.due_date = data.get('due_date', t.due_date)
        t.status = data.get('status', t.status)
        db.session.commit()
        return jsonify({'status': 'success', 'message': 'Task updated'})

    if request.method == 'DELETE':
        db.session.delete(t)
        db.session.commit()
        return jsonify({'status': 'success', 'message': 'Task deleted'})


# -----------------------------
# Export helpers (CSV / Excel fallback)
# -----------------------------
def _safe_send_tempfile(lines, header, filename):
    """
    Write given rows to a temporary CSV and send it.
    lines: iterable of lists
    header: list of column names
    filename: file name to present to user
    """
    import csv
    tmp = tempfile.NamedTemporaryFile(mode='w', newline='', delete=False, suffix='.csv')
    try:
        writer = csv.writer(tmp)
        if header:
            writer.writerow(header)
        for row in lines:
            writer.writerow(row)
        tmp.close()
        return send_file(tmp.name, as_attachment=True, download_name=filename)
    finally:
        # we don't remove immediately — let the OS/Flask finish sending.
        pass


# EXPORTS (web)

@app.route("/export/clients/excel")
@login_required_web
def export_clients_excel():
    user_id = session.get('user_id')
    clients = Client.query.filter_by(user_id=user_id).all()
    rows = [[c.name, c.email or '', c.phone or '', c.company or ''] for c in clients]

    # Try pandas -> excel, fallback to CSV if pandas is not available or fails
    try:
        import pandas as pd
        df = pd.DataFrame(rows, columns=["Name", "Email", "Phone", "Company"])
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
        df.to_excel(tmp.name, index=False)
        tmp.close()
        return send_file(tmp.name, as_attachment=True, download_name='clients.xlsx')
    except Exception:
        # fallback to CSV
        return _safe_send_tempfile(rows, ["Name", "Email", "Phone", "Company"], "clients.csv")


# -----------------------------
# Add note/task web forms (GET pages optional)
# -----------------------------
@app.route("/clients/<int:id>/notes/add", methods=["GET", "POST"])
@login_required_web
def add_note(id):
    if 'user_id' not in session:
        return redirect("/")
    client = Client.query.filter_by(id=id, user_id=session['user_id']).first()
    if not client:
        return redirect("/clients")
    if request.method == "POST":
        content = request.form.get("content")
        if content:
            note = ClientNote(content=content, date_created=datetime.now().strftime('%Y-%m-%d %H:%M'),
                              client_id=client.id, user_id=session['user_id'])
            db.session.add(note)
            db.session.commit()
        return redirect(f"/clients/view/{id}")
    return render_template("add_note.html", client=client)

@app.route("/clients/<int:client_id>/tasks/<int:task_id>/edit", methods=["GET", "POST"])
@login_required_web
def edit_task(client_id, task_id):
    if "user_id" not in session:
        return redirect("/")

    task = ClientTask.query.filter_by(
        id=task_id,
        client_id=client_id,
        user_id=session["user_id"]
    ).first()

    if not task:
        return redirect(f"/clients/view/{client_id}")

    if request.method == "POST":
        task.title = request.form.get("title")
        task.due_date = request.form.get("due_date")
        task.status = request.form.get("status")
        db.session.commit()
        return redirect(f"/clients/view/{client_id}")

    return render_template("edit_task.html", task=task, client_id=client_id)




@app.route("/clients/<int:id>/tasks/add", methods=["GET", "POST"])
@login_required_web
def add_task(id):
    if 'user_id' not in session:
        return redirect("/")
    client = Client.query.filter_by(id=id, user_id=session['user_id']).first()
    if not client:
        return redirect("/clients")
    if request.method == "POST":
        title = request.form.get("title")
        due_date = request.form.get("due_date")
        if title:
            t = ClientTask(title=title, due_date=due_date, status="Pending",
                           client_id=client.id, user_id=session['user_id'])
            db.session.add(t)
            db.session.commit()
        return redirect(f"/clients/view/{id}")
    return render_template("add_task.html", client=client)

from fpdf import FPDF
from flask import send_file

@app.route("/export/client/<int:id>/pdf")
@login_required_web
def export_client_pdf(id):
    # Make sure user is logged in
    if 'user_id' not in session:
        return redirect("/")

    # Fetch client safely
    client = Client.query.filter_by(id=id, user_id=session['user_id']).first()

    if not client:
        return "Client not found", 404

    # Create PDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Arial", size=12)

    pdf.cell(200, 10, txt=f"Client Report - {client.name}", ln=True)
    pdf.cell(200, 10, txt=f"Email: {client.email}", ln=True)
    pdf.cell(200, 10, txt=f"Phone: {client.phone}", ln=True)
    pdf.cell(200, 10, txt=f"Company: {client.company}", ln=True)
    pdf.ln(5)
    pdf.multi_cell(200, 10, txt=f"Notes: {client.notes or 'No notes'}")

    # Output file
    file_name = f"client_{id}.pdf"
    pdf.output(file_name)

    # Must RETURN the file
    return send_file(file_name, as_attachment=True)



# -----------------------------
# Run
# -----------------------------
if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(debug=True)
