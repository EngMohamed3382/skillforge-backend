import os
import jwt
from flask import Flask, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_bcrypt import Bcrypt
from datetime import datetime, timedelta
from functools import wraps
from flask_cors import CORS

# --- الإعدادات الأساسية ---
# --- الإعدادات الأساسية (محدثة للنشر) ---
basedir = os.path.abspath(os.path.dirname(__file__))
app = Flask(__name__)
CORS(app)

# Render سيوفر رابط قاعدة البيانات في متغير اسمه DATABASE_URL
# إذا وجد هذا المتغير، استخدمه. وإلا، استخدم قاعدة بيانات sqlite المحلية.
database_url = os.environ.get('DATABASE_URL')
if database_url:
    app.config['SQLALCHEMY_DATABASE_URI'] = database_url.replace("://", "ql://", 1)
else:
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(basedir, 'database.db')

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'a-default-fallback-secret-key')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)

# --- تعريف الجداول (Models) ---
class User(db.Model):
    user_id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(120), nullable=False)
    xp_points = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    badges = db.relationship('UserBadge', backref='user', lazy=True)
    progress = db.relationship('UserProgress', backref='user', lazy=True)

class Badge(db.Model):
    badge_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    description = db.Column(db.String(200), nullable=False)
    xp_required = db.Column(db.Integer, nullable=False)

class UserBadge(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id'), nullable=False)
    badge_id = db.Column(db.Integer, db.ForeignKey('badge.badge_id'), nullable=False)
    earned_at = db.Column(db.DateTime, default=datetime.utcnow)
    badge_details = db.relationship('Badge')

class UserProgress(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id'), nullable=False)
    lesson_id = db.Column(db.Integer, nullable=False)
    completed_at = db.Column(db.DateTime, default=datetime.utcnow)

# --- الديكوريتور الخاص بالتحقق من التوكن ---
def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None
        if 'Authorization' in request.headers:
            auth_header = request.headers['Authorization']
            if auth_header.startswith('Bearer '):
                token = auth_header.split(' ')[1]
        if not token: return jsonify({'message': 'Token is missing!'}), 401
        try:
            data = jwt.decode(token, app.config['SECRET_KEY'], algorithms=["HS256"])
            current_user = User.query.get(data['user_id'])
        except: return jsonify({'message': 'Token is invalid!'}), 401
        if not current_user: return jsonify({'message': 'User not found!'}), 401
        return f(current_user, *args, **kwargs)
    return decorated

# --- دالة مساعدة لمنح الشارات ---
def check_and_award_badges(user):
    user_badge_ids = [ub.badge_id for ub in user.badges]
    available_badges = Badge.query.filter(Badge.xp_required <= user.xp_points).all()
    awarded_badge = None
    for badge in available_badges:
        if badge.badge_id not in user_badge_ids:
            new_user_badge = UserBadge(user_id=user.user_id, badge_id=badge.badge_id)
            db.session.add(new_user_badge)
            awarded_badge = badge
    db.session.commit()
    return awarded_badge

# --- واجهات الـ API ---
@app.route('/register', methods=['POST'])
def register_user():
    data = request.get_json()
    hashed_password = bcrypt.generate_password_hash(data['password']).decode('utf-8')
    new_user = User(username=data['username'], email=data['email'], password_hash=hashed_password)
    db.session.add(new_user)
    db.session.commit()
    return jsonify({'message': 'New user created successfully!'}), 201

@app.route('/login', methods=['POST'])
def login_user():
    data = request.get_json()
    user = User.query.filter_by(email=data['email']).first()
    if user and bcrypt.check_password_hash(user.password_hash, data['password']):
        token = jwt.encode({'user_id': user.user_id, 'exp': datetime.utcnow() + timedelta(hours=24)}, app.config['SECRET_KEY'], algorithm="HS256")
        return jsonify({'token': token})
    return jsonify({'message': 'Invalid credentials!'}), 401

@app.route('/profile', methods=['GET'])
@token_required
def get_profile(current_user):
    return jsonify({
        'username': current_user.username,
        'email': current_user.email,
        'xp_points': current_user.xp_points,
        'member_since': current_user.created_at.isoformat()
    })

@app.route('/complete-lesson', methods=['POST'])
@token_required
def complete_lesson(current_user):
    data = request.get_json()
    if not data or 'lesson_id' not in data:
        return jsonify({'message': 'Lesson ID is missing!'}), 400
    lesson_id = data['lesson_id']
    existing_progress = UserProgress.query.filter_by(user_id=current_user.user_id, lesson_id=lesson_id).first()
    if existing_progress:
        return jsonify({'message': 'Lesson already completed!'}), 409
    new_progress = UserProgress(user_id=current_user.user_id, lesson_id=lesson_id)
    db.session.add(new_progress)
    POINTS_PER_LESSON = 10
    current_user.xp_points += POINTS_PER_LESSON
    db.session.commit()
    newly_awarded_badge = check_and_award_badges(current_user)
    response_message = f'Lesson {lesson_id} completed! You earned {POINTS_PER_LESSON} XP.'
    if newly_awarded_badge:
        response_message += f' Congratulations! You just earned the "{newly_awarded_badge.name}" badge!'
    return jsonify({'message': response_message, 'new_xp_total': current_user.xp_points}), 200

@app.route('/get-progress', methods=['GET'])
@token_required
def get_progress(current_user):
    completed_lessons = [p.lesson_id for p in current_user.progress]
    return jsonify({'completed_lessons': completed_lessons})

@app.route('/my-badges', methods=['GET'])
@token_required
def my_badges(current_user):
    user_badges = []
    for ub in current_user.badges:
        user_badges.append({
            'name': ub.badge_details.name,
            'description': ub.badge_details.description,
            'earned_at': ub.earned_at.isoformat()
        })
    return jsonify(user_badges)

# --- دالة لإنشاء الشارات الأولية ---
def create_initial_badges():
    if Badge.query.count() == 0:
        badges = [
            Badge(name="مستجد", description="أكملت أول درس لك!", xp_required=10),
            Badge(name="مبتدئ", description="وصلت إلى 50 نقطة خبرة.", xp_required=50),
            Badge(name="خبير", description="وصلت إلى 100 نقطة خبرة.", xp_required=100)
        ]
        db.session.bulk_save_objects(badges)
        db.session.commit()
        print("Initial badges created.")

# --- الواجهة الرئيسية للخادم ---
@app.route('/')
def index():
    return "Hello, SkillForge Backend is running!"

# --- التشغيل المباشر ---
if __name__ == '__main__':
    app.run(debug=True)