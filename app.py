from flask import Flask, render_template, request, redirect, url_for, jsonify
from datetime import datetime, date, timedelta

from models import db, Prospect, Interaction

# list of funnel stages; you may extend or modify these as needed
STAGES = [
    'Initial Contact',
    'Follow Up',
    'Proposal',
    'Deal Agreed',
]

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///crm.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# initialize the ORM

with app.app_context():
    db.init_app(app)
    
    import os
    import sqlalchemy
    
    # Nuclear option: if prospect table exists but lacks required columns,
    # drop everything, dispose the engine, delete the file, and recreate.
    uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    db_path = None
    if uri.startswith('sqlite:///'):
        db_path = uri.replace('sqlite:///', '')
    
    schema_ok = False
    if db_path and os.path.exists(db_path):
        try:
            with db.engine.connect() as conn:
                result = conn.execute(sqlalchemy.text("PRAGMA table_info(prospect)"))
                rows = result.fetchall()
                cols = [row[1] for row in rows]
                schema_ok = bool(cols and 'first_name' in cols and 'surname' in cols and 'company' in cols and 'email' in cols and 'phone' in cols)
        except Exception:
            schema_ok = False
    
    if not schema_ok and db_path and os.path.exists(db_path):
        # Drop all tables using raw SQL to avoid connection caching
        try:
            with db.engine.connect() as conn:
                conn.execute(sqlalchemy.text("DROP TABLE IF EXISTS interaction"))
                conn.execute(sqlalchemy.text("DROP TABLE IF EXISTS prospect"))
                conn.commit()
        except Exception as e:
            print(f"Warning dropping tables: {e}")
        
        # Dispose engine completely
        db.engine.dispose()
        
        # Delete the file
        try:
            os.remove(db_path)
            print(f"Deleted old DB: {db_path}")
        except Exception as e:
            print(f"Warning deleting DB file: {e}")
    
    # Recreate all tables from models
    db.create_all()

    # Additive migration: add next_call_date column if it doesn't exist yet
    try:
        with db.engine.connect() as conn:
            result = conn.execute(sqlalchemy.text("PRAGMA table_info(prospect)"))
            existing_cols = [row[1] for row in result.fetchall()]
            if 'next_call_date' not in existing_cols:
                conn.execute(sqlalchemy.text("ALTER TABLE prospect ADD COLUMN next_call_date DATE"))
                conn.commit()
    except Exception as e:
        print(f"Migration warning (next_call_date): {e}")


def _week_start(d):
    """Return the Monday of the week containing date d."""
    return d - timedelta(days=d.weekday())


@app.route('/')
def overview():
    counts = {stage: Prospect.query.filter_by(stage=stage).count() for stage in STAGES}
    prospects = Prospect.query.order_by(Prospect.first_name, Prospect.surname).all()

    # Pending call actions, grouped by calendar week
    pending = (
        Prospect.query
        .filter(Prospect.next_call_date.isnot(None))
        .order_by(Prospect.next_call_date)
        .all()
    )
    today = date.today()
    pending_by_week = {}
    for p in pending:
        ws = _week_start(p.next_call_date)
        pending_by_week.setdefault(ws, []).append(p)

    pending_weeks = []
    for ws, week_prospects in sorted(pending_by_week.items()):
        pending_weeks.append({
            'week_start': ws,
            'week_end': ws + timedelta(days=4),          # Mon–Fri label
            'is_this_week': ws <= today <= ws + timedelta(days=6),
            'is_overdue': ws + timedelta(days=6) < today,
            'prospects': week_prospects,
        })

    return render_template(
        'overview.html',
        counts=counts,
        prospects=prospects,
        pending_weeks=pending_weeks,
        today=today,
    )


@app.route('/prospect/new', methods=['GET', 'POST'])
def new_prospect():
    if request.method == 'POST':
        first_name = request.form.get('first_name', '').strip()
        surname = request.form.get('surname', '').strip() or None
        company = request.form.get('company', '').strip() or None
        email = request.form.get('email', '').strip() or None
        phone = request.form.get('phone', '').strip() or None
        stage = request.form.get('stage', STAGES[0])
        if first_name:
            prospect = Prospect(first_name=first_name, surname=surname, company=company, email=email, phone=phone, stage=stage)
            db.session.add(prospect)
            db.session.commit()
            return redirect(url_for('overview'))
    return render_template('new_prospect.html', stages=STAGES)


@app.route('/prospect/<int:prospect_id>', methods=['GET', 'POST'])
def prospect_detail(prospect_id):
    prospect = Prospect.query.get_or_404(prospect_id)
    if request.method == 'POST':
        if request.form.get('move_stage') is not None:
            new_stage = request.form.get('new_stage', prospect.stage)
            if new_stage in STAGES:
                prospect.stage = new_stage
                db.session.commit()
        elif request.form.get('update_contact') is not None:
            first_name = request.form.get('first_name', '').strip()
            surname = request.form.get('surname', '').strip() or None
            company = request.form.get('company', '').strip() or None
            email = request.form.get('email', '').strip() or None
            phone = request.form.get('phone', '').strip() or None
            next_call_str = request.form.get('next_call_date', '').strip()
            if first_name:
                prospect.first_name = first_name
                prospect.surname = surname
                prospect.company = company
                prospect.email = email
                prospect.phone = phone
                prospect.next_call_date = date.fromisoformat(next_call_str) if next_call_str else None
                db.session.commit()
        elif request.form.get('add_note') is not None:
            text = request.form.get('note_text', '').strip()
            if text:
                interaction = Interaction(
                    prospect_id=prospect.id,
                    text=text,
                    timestamp=datetime.utcnow(),
                )
                db.session.add(interaction)
                db.session.commit()
        return redirect(url_for('prospect_detail', prospect_id=prospect.id))

    interactions = (
        Interaction.query
        .filter_by(prospect_id=prospect.id)
        .order_by(Interaction.timestamp.desc())
        .all()
    )
    return render_template(
        'prospect.html',
        prospect=prospect,
        interactions=interactions,
        stages=STAGES,
    )


@app.route('/prospect/<int:prospect_id>/detail')
def prospect_detail_view(prospect_id):
    prospect = Prospect.query.get_or_404(prospect_id)
    interactions = (
        Interaction.query
        .filter_by(prospect_id=prospect.id)
        .order_by(Interaction.timestamp.desc())
        .all()
    )
    return render_template('prospect_detail.html', prospect=prospect, interactions=interactions)


@app.route('/interaction/<int:interaction_id>/delete', methods=['POST'])
def delete_interaction(interaction_id):
    interaction = Interaction.query.get_or_404(interaction_id)
    prospect_id = interaction.prospect_id
    db.session.delete(interaction)
    db.session.commit()
    return redirect(request.referrer or url_for('prospect_detail', prospect_id=prospect_id))


@app.route('/email', methods=['POST'])
def email_webhook():
    """Simple endpoint that accepts JSON payloads for email logging.
    Expected fields:
      - prospect_id: integer ID of the prospect to associate the message with
      - body: text of the email or note

    This can be called by an external forwarding service, a Gmail script, or
    any other mechanism that converts incoming messages into HTTP POSTs.
    """
    data = request.get_json(force=True, silent=True)
    if not data:
        return 'Bad Request', 400

    prospect_id = data.get('prospect_id')
    body = data.get('body')
    if prospect_id is None or body is None:
        return 'Missing fields', 400

    try:
        prospect_id = int(prospect_id)
    except ValueError:
        return 'Invalid prospect_id', 400

    interaction = Interaction(
        prospect_id=prospect_id,
        text=body,
        timestamp=datetime.utcnow(),
    )
    db.session.add(interaction)
    db.session.commit()
    return 'Logged', 200


if __name__ == '__main__':
    app.run(debug=True)
