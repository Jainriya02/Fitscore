from flask import Flask, render_template, request, jsonify, redirect, url_for
from flask_login import LoginManager, login_user, logout_user, login_required, current_user, UserMixin
from models import db, Company, Job, Candidate, Application
from dotenv import load_dotenv
import chromadb
from openai import OpenAI
from pypdf import PdfReader
import time
import os
import re
import json

load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv("SECRET_KEY", "dev-secret-key")
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///ats_platform.db'
db.init_app(app)

client = OpenAI(api_key=os.getenv("API_KEY"), base_url="https://api.groq.com/openai/v1")
chromadb_client = chromadb.PersistentClient(path="./chromadb")
job_collection = chromadb_client.get_or_create_collection(name="job_description")

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'company_login'


class UserWrapper(UserMixin):
    def __init__(self, user, user_type):
        self.id = f"{user_type}_{user.id}"
        self.user = user
        self.user_type = user_type


@login_manager.user_loader
def load_user(user_id):
    try:
        user_type, real_id = user_id.split("_")
    except Exception:
        return None
    if user_type == "company":
        company = db.session.get(Company, int(real_id))
        return UserWrapper(company, "company") if company else None
    else:
        candidate = db.session.get(Candidate, int(real_id))
        return UserWrapper(candidate, "candidate") if candidate else None


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/company/signup", methods=["GET", "POST"])
def company_signup():
    if request.method == "POST":
        name = request.form.get("name")
        email = request.form.get("email")
        password = request.form.get("password")
        if Company.query.filter_by(email=email).first():
            return jsonify({"error": "Email already registered"}), 400
        company = Company(name=name, email=email)
        company.set_password(password)
        db.session.add(company)
        db.session.commit()
        return redirect(url_for("company_login"))
    return render_template("company_signup.html")


@app.route("/company/login", methods=["GET", "POST"])
def company_login():
    if request.method == "POST":
        email = request.form.get("email")
        password = request.form.get("password")
        company = Company.query.filter_by(email=email).first()
        if company and company.check_password(password):
            login_user(UserWrapper(company, "company"))
            return redirect(url_for("company_dashboard"))
        return jsonify({"error": "Invalid credentials"}), 401
    return render_template("company_login.html")


@app.route("/company/dashboard")
@login_required
def company_dashboard():
    if getattr(current_user, "user_type", None) != "company":
        return redirect(url_for("company_login"))
    company = current_user.user
    jobs = Job.query.filter_by(company_id=company.id).all()
    total_applications = 0
    total_selected = 0
    for job in jobs:
        applicant_count = Application.query.filter_by(job_id=job.id).count()
        selected_count = Application.query.filter_by(job_id=job.id, status="selected").count()
        setattr(job, "applicant_count", applicant_count)
        total_applications += applicant_count
        total_selected += selected_count
    return render_template("company_dashboard.html", company=company, jobs=jobs,
                           total_applications=total_applications, total_selected=total_selected)


@app.route("/company/post_job", methods=["POST"])
@login_required
def post_job():
    if getattr(current_user, "user_type", None) != "company":
        return redirect(url_for("company_login"))
    company = current_user.user
    title = request.form.get("title")
    positions = request.form.get("positions_available", 1)
    description = request.form.get("description", "")
    try:
        positions = int(positions)
    except (TypeError, ValueError):
        positions = 1
    job = Job(company_id=company.id, title=title or "Untitled", description=description, positions_available=positions)
    db.session.add(job)
    db.session.commit()
    job_collection.add(
        documents=[description],
        metadatas=[{"job_id": job.id, "company_name": company.name}],
        ids=[f"job_{job.id}"]
    )
    return redirect(url_for("company_dashboard"))


@app.route("/candidate/signup", methods=["GET", "POST"])
def candidate_signup():
    if request.method == "POST":
        name = request.form.get("name")
        email = request.form.get("email")
        password = request.form.get("password")
        if Candidate.query.filter_by(email=email).first():
            return jsonify({"error": "Email already registered"}), 400
        candidate = Candidate(name=name, email=email)
        candidate.set_password(password)
        db.session.add(candidate)
        db.session.commit()
        return redirect(url_for("candidate_login"))
    return render_template("candidate_signup.html")


@app.route("/candidate/login", methods=["GET", "POST"])
def candidate_login():
    if request.method == "POST":
        email = request.form.get("email")
        password = request.form.get("password")
        candidate = Candidate.query.filter_by(email=email).first()
        if candidate and candidate.check_password(password):
            login_user(UserWrapper(candidate, "candidate"))
            return redirect(url_for("candidate_dashboard"))
        return jsonify({"error": "Invalid credentials"}), 401
    return render_template("candidate_login.html")


@app.route("/candidate/dashboard")
@login_required
def candidate_dashboard():
    if getattr(current_user, "user_type", None) != "candidate":
        return redirect(url_for("candidate_login"))
    candidate = current_user.user
    jobs = Job.query.join(Application, Application.job_id == Job.id).filter(
        Application.candidate_id == candidate.id,
        Application.status.in_(['suggest', 'applied'])
    ).all()
    total_suggest = 0
    total_applied = 0
    for job in jobs:
        applied_count = Application.query.filter_by(job_id=job.id, status="applied").count()
        suggest_count = Application.query.filter_by(job_id=job.id, status="suggest").count()
        setattr(job, "applied_count", applied_count)
        total_applied += applied_count
        total_suggest += suggest_count
    return render_template("candidate_dashboard.html", candidate=candidate, jobs=jobs,
                           total_applied=total_applied, total_suggest=total_suggest)


@app.route("/company/job/<int:job_id>/candidates")
@login_required
def view_job_candidates(job_id):
    if getattr(current_user, "user_type", None) != "company":
        return redirect(url_for("company_login"))
    company = current_user.user
    job = db.session.get(Job, job_id)
    if not job or job.company_id != company.id:
        return redirect(url_for("company_dashboard"))

    applications = Application.query.filter_by(job_id=job.id).order_by(Application.ats_score.desc()).all()
    for app in applications:
        app.candidate = db.session.get(Candidate, app.candidate_id)
        if app.matching_skills is None:
            app.matching_skills = ""
        if app.missing_skills is None:
            app.missing_skills = ""
        if app.ats_score is None:
            app.ats_score = 0

    return render_template("company_candidates.html", company=company, job=job, applications=applications)


@app.route("/candidate/find-matches", methods=["POST"])
@login_required
def find_matches():
    if getattr(current_user, "user_type", None) != "candidate":
        return redirect(url_for("candidate_login"))
    candidate = current_user.user
    resume_file = request.files.get("resume")
    if not resume_file:
        return render_template("candidate_matches.html", candidate=candidate, matches=[], error="No resume uploaded")
    # Save uploaded resume into instance/resumes and ensure it's gitignored
    resume_dir = os.path.join('instance', 'resumes')
    os.makedirs(resume_dir, exist_ok=True)
    resume_filename = f"{candidate.id}_resume_{int(time.time())}.pdf"
    resume_path = os.path.join(resume_dir, resume_filename)
    resume_file.save(resume_path)
    reader = PdfReader(resume_path)
    resume_text = ""
    for page in reader.pages:
        text = page.extract_text()
        if text:
            resume_text += text

    try:
        result = job_collection.query(query_texts=[resume_text], n_results=5)
    except Exception as e:
        print("Chroma query failed:", e)
        return render_template("candidate_matches.html", candidate=candidate, matches=[], error=str(e))

    all_results = []
    docs = result.get('documents', [[]])[0] if isinstance(result, dict) else []
    metas = result.get('metadatas', [[]])[0] if isinstance(result, dict) else []

    for idx, jd_text in enumerate(docs):
        job_meta = metas[idx] if idx < len(metas) else {}
        job_id = job_meta.get('job_id')

        system_prompt = (
            "You are an objective hiring assistant. Score the candidate's resume\n"
            "against the following job description on a scale of 0-100.\n"
            "RETURN ONLY a single JSON object (no extra text) with the following keys:\n"
            "- score: integer (0-100)\n"
            "- matching_skills: array of strings\n"
            "- missing_skills: array of strings\n"
            "Job Description:\n" + jd_text + "\n"
            "Example output:\n"
            '{"score": 82, "matching_skills": ["Python", "ML"], "missing_skills": ["Docker"]}\n'
        )

        response = client.responses.create(
            model="openai/gpt-oss-120b",
            input=[{"role": "system", "content": system_prompt}, {"role": "user", "content": resume_text}],
            temperature=0.0,
            max_output_tokens=1024
        )

        response_text = ""
        try:
            if hasattr(response, 'output_text') and response.output_text:
                response_text = response.output_text
            elif hasattr(response, 'output'):
                out = getattr(response, 'output')
                if isinstance(out, list):
                    for part in out:
                        if hasattr(part, 'content'):
                            content = getattr(part, 'content')
                            if isinstance(content, list):
                                for c in content:
                                    if isinstance(c, dict) and 'text' in c:
                                        response_text += c['text']
                                    elif hasattr(c, 'text'):
                                        response_text += getattr(c, 'text')
                                    elif isinstance(c, str):
                                        response_text += c
                            elif isinstance(content, str):
                                response_text += content
                        elif hasattr(part, 'text'):
                            response_text += getattr(part, 'text')
                        elif isinstance(part, dict):
                            cont = part.get('content')
                            if isinstance(cont, list):
                                for c in cont:
                                    if isinstance(c, dict) and 'text' in c:
                                        response_text += c['text']
                                    elif isinstance(c, str):
                                        response_text += c
                            elif isinstance(cont, str):
                                response_text += cont
                        elif isinstance(part, str):
                            response_text += part
                else:
                    response_text = str(out)
            elif isinstance(response, dict) and 'output' in response:
                out = response['output']
                if isinstance(out, list):
                    for part in out:
                        if isinstance(part, dict) and 'content' in part:
                            content = part.get('content')
                            if isinstance(content, list):
                                for c in content:
                                    if isinstance(c, dict) and 'text' in c:
                                        response_text += c['text']
                                    elif isinstance(c, str):
                                        response_text += c
                            elif isinstance(content, str):
                                response_text += content
                        elif isinstance(part, str):
                            response_text += part
                else:
                    response_text = str(out)
            else:
                response_text = str(response)
        except Exception:
            response_text = str(response)

        try:
            print("--- LLM raw response repr ---")
            print(repr(response))
            print("--- LLM extracted text ---")
            print(response_text)
            print("--- end LLM response ---")
        except Exception:
            pass

        score = 0
        matching_skills = []
        missing_skills = []
        parsed = None
        try:
            parsed = json.loads(response_text.strip())
        except Exception:
            parsed = None

        # If model didn't return structured JSON, try heuristic extraction for common patterns
        heuristic_used = False
        if parsed is None:
            # look for parenthetical matches like "(matches A, B, C)" or "matches A, B"
            paren_matches = re.findall(r"\(matches\s*([^\)]+)\)", response_text, flags=re.IGNORECASE)
            inline_matches = []
            for pm in paren_matches:
                inline_matches += [s.strip() for s in re.split(r',|;/|\\band\\b', pm) if s.strip()]

            # look for lines containing "matches" after a dash or colon
            line_matches = re.findall(r"matches[:\s-]*([^\n\r]+)", response_text, flags=re.IGNORECASE)
            for lm in line_matches:
                inline_matches += [s.strip() for s in re.split(r',|;|\\band\\b', lm) if s.strip()]

            # look for a Missing: line
            missing_line = None
            m = re.search(r"Missing[:\s-]*([^\n\r]+)", response_text, flags=re.IGNORECASE)
            if m:
                missing_line = m.group(1)

            if inline_matches or missing_line:
                heuristic_used = True
                matching_skills = inline_matches if inline_matches else []
                missing_skills = [s.strip() for s in re.split(r',|;|\\band\\b', missing_line)] if missing_line else []

                # simple heuristic score: 20 points per matching skill (capped)
                try:
                    score = min(100, max(0, int(len(matching_skills) * 20)))
                except Exception:
                    score = 0

        if isinstance(parsed, dict):
            try:
                score = int(parsed.get('score', 0) or 0)
            except Exception:
                score = 0
            matching_skills = parsed.get('matching_skills') or []
            missing_skills = parsed.get('missing_skills') or []
        else:
            score_match = re.search(r"SCORE[:\s]*([0-9]{1,3})", response_text)
            score = int(score_match.group(1)) if score_match else 0
            skills_match = re.search(r"MATCHING_SKILLS[:\s]*\[?(.*?)\]?\s*(?:$|\n)", response_text, re.S)
            if skills_match:
                skills_raw = skills_match.group(1)
                matching_skills = [s.strip().strip('\"\'') for s in re.split(r',|\n', skills_raw) if s.strip()]
            else:
                matching_skills = []
            skills_missing = re.search(r"MISSING_SKILLS[:\s]*\[?(.*?)\]?\s*(?:$|\n)", response_text, re.S)
            if skills_missing:
                missing_raw = skills_missing.group(1)
                missing_skills = [s.strip().strip('\"\'') for s in re.split(r',|\n', missing_raw) if s.strip()]
            else:
                missing_skills = []

        if isinstance(matching_skills, str):
            matching_skills = [matching_skills] if matching_skills else []
        if isinstance(missing_skills, str):
            missing_skills = [missing_skills] if missing_skills else []

        new_application = Application(
            candidate_id=candidate.id,
            job_id=job_id,
            resume_text=resume_text,
            ats_score=score,
            matching_skills=", ".join(matching_skills),
            missing_skills=", ".join(missing_skills),
            status="suggested"
        )
        db.session.add(new_application)

        try:
            job_obj = db.session.get(Job, int(job_id)) if job_id is not None else None
            job_title = job_obj.title if job_obj else None
        except Exception:
            job_title = None

        all_results.append({
            "job_id": job_id,
            "job_title": job_title,
            "score": score,
            "matching_skills": matching_skills,
            "missing_skills": missing_skills,
            "raw_response": response_text
        })

    db.session.commit()
    return render_template("candidate_matches.html", candidate=candidate, matches=all_results)


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("home"))


@app.route('/candidate/job/<int:job_id>', methods=['GET'])
@login_required
def candidate_view_job(job_id):
    if getattr(current_user, "user_type", None) != "candidate":
        return redirect(url_for('candidate_login'))
    candidate = current_user.user
    job = db.session.get(Job, job_id)
    if not job:
        return redirect(url_for('candidate_dashboard'))
    # attach company relationship if needed
    return render_template('candidate_job.html', candidate=candidate, job=job)


@app.route('/candidate/apply/<int:job_id>', methods=['POST'])
@login_required
def candidate_apply(job_id):
    if getattr(current_user, "user_type", None) != "candidate":
        return redirect(url_for('candidate_login'))
    candidate = current_user.user
    job = db.session.get(Job, job_id)
    if not job:
        return redirect(url_for('candidate_dashboard'))

    # Check if an application exists; update or create
    application = Application.query.filter_by(candidate_id=candidate.id, job_id=job.id).first()
    if application:
        application.status = 'applied'
    else:
        application = Application(
            candidate_id=candidate.id,
            job_id=job.id,
            resume_text='',
            ats_score=0,
            matching_skills='',
            missing_skills='',
            status='applied'
        )
        db.session.add(application)
    db.session.commit()
    return redirect(url_for('candidate_dashboard'))

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(debug=True)
