from flask_sqlalchemy import SQLAlchemy

# shared database object

db = SQLAlchemy()


class Prospect(db.Model):
    __tablename__ = 'prospect'

    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(128), nullable=False)
    surname = db.Column(db.String(128), nullable=True)
    company = db.Column(db.String(256), nullable=True)
    email = db.Column(db.String(256), nullable=True)
    phone = db.Column(db.String(64), nullable=True)
    stage = db.Column(db.String(64), nullable=False)
    next_call_date = db.Column(db.Date, nullable=True)

    @property
    def full_name(self):
        """Return full name: 'First Last' or just 'First' if no surname."""
        if self.surname:
            return f"{self.first_name} {self.surname}"
        return self.first_name

    def __repr__(self):
        return f"<Prospect {self.id} {self.full_name} ({self.stage})>"


class Interaction(db.Model):
    __tablename__ = 'interaction'

    id = db.Column(db.Integer, primary_key=True)
    prospect_id = db.Column(db.Integer, db.ForeignKey('prospect.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, nullable=False)

    prospect = db.relationship('Prospect', backref=db.backref('interactions', lazy=True))

    def __repr__(self):
        return f"<Interaction {self.id} prospect={self.prospect_id} at {self.timestamp}>"