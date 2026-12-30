import os
import re
import ast
import json
import time
import base64
import random
import hashlib
import operator
import threading
import asyncio
import urllib.request
from io import BytesIO
from collections import OrderedDict

import edge_tts
from pypdf import PdfReader
from flask import Flask, request, jsonify, send_file, Response, stream_with_context, make_response
from flask_cors import CORS
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
CORS(app)

SUPABASE_URL = os.getenv("SUPABASE_URL", "https://fjtiiwcdtekwtoiculuj.supabase.co").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "sb_publishable_vswDHswEkdEcKWOX6MnuQw__TDYkXcZ")


def _load_api_keys():
    keys = []
    multi = os.getenv("GEMINI_API_KEYS", "")
    if multi:
        for k in multi.split(","):
            k = k.strip()
            if k and k not in keys:
                keys.append(k)
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        k = (os.getenv(env_name) or "").strip()
        if k and k not in keys:
            keys.append(k)
    return keys


API_KEYS = _load_api_keys()

MODELS = [
    ("gemini-2.5-flash-lite", "🚀 Flash-Lite"),
    ("gemini-2.0-flash-lite", "🚀 Flash-Lite 2.0"),
    ("gemini-2.5-flash", "⚡ Flash"),
    ("gemini-2.0-flash", "⚡ Flash 2.0"),
]

state_lock = threading.Lock()
cache_lock = threading.Lock()
disk_lock = threading.Lock()
pdf_lock = threading.Lock()
session_lock = threading.Lock()
auth_lock = threading.Lock()
profile_lock = threading.Lock()
rate_lock = threading.Lock()

_clients = {}
_pair_cooldowns = {}
_key_cooldowns = {}
_discovered_models = {}
_auth_cache = {}

active_model_idx = 0
CACHE_FILE = "/tmp/studentx_cache.json"
MAX_CACHE_ITEMS = 250
REQUEST_DEADLINE_SEC = 75.0

answer_cache = OrderedDict()
QUICK_GREETINGS = {"hi", "hello", "hey", "hii", "hlo", "ok", "okay", "thanks", "thank you"}

student_profiles = {}
study_plans = {}
mock_attempts = {}
liveboard_states = {}
rate_buckets = {}

BT = "`" * 3

# ---------------------------------------------------------------------------
# STUDENTX COMPLETE CURRICULUM (School 1-10 | Inter | Competitive | B.Tech)
# ---------------------------------------------------------------------------
STUDENTX_CURRICULUM = {
    "platform": "StudentX – From School to College",
    "vision": "One Platform. Every Student. Every Subject. Every Learning Stage.",
    "math_module": "MathGPT",
    "stages": {
        "school": {
            "label": "School Education (1st to 10th)",
            "boards": [
                "CBSE",
                "ICSE",
                "Andhra Pradesh State Board",
                "Telangana State Board",
            ],
            "groups": {
                "1-5": {
                    "classes": ["Class 1", "Class 2", "Class 3", "Class 4", "Class 5"],
                    "subjects": ["Maths", "English", "EVS", "Science", "Languages"],
                },
                "6-8": {
                    "classes": ["Class 6", "Class 7", "Class 8"],
                    "subjects": ["Maths", "Science", "Social Studies", "English", "Languages"],
                },
                "9-10": {
                    "classes": ["Class 9", "Class 10"],
                    "subjects": [
                        "Mathematics",
                        "Physics",
                        "Chemistry",
                        "Biology",
                        "Social Studies",
                        "English",
                    ],
                },
            },
        },
        "inter": {
            "label": "Intermediate (1st & 2nd Year)",
            "boards": [
                "AP Intermediate (BIEAP)",
                "Telangana Intermediate (TSBIE)",
                "CBSE (11th & 12th)",
                "ISC (11th & 12th)",
            ],
            "years": ["1st Year", "2nd Year"],
            "streams": {
                "MPC": ["Mathematics", "Physics", "Chemistry"],
                "BiPC": ["Botany", "Zoology", "Physics", "Chemistry"],
                "MEC": ["Mathematics", "Economics", "Commerce"],
                "CEC": ["Civics", "Economics", "Commerce"],
            },
        },
        "competitive": {
            "label": "Competitive Exams",
            "exams": {
                "EAMCET / EAPCET": ["Mathematics", "Physics", "Chemistry", "Botany", "Zoology"],
                "JEE Main": ["Mathematics", "Physics", "Chemistry"],
                "JEE Advanced": ["Mathematics", "Physics", "Chemistry"],
                "NEET": ["Physics", "Chemistry", "Botany", "Zoology"],
                "Other Entrance Exams": ["Quantitative Aptitude", "Logical Reasoning", "Verbal Ability", "General Science"],
            },
        },
        "btech": {
            "label": "B.Tech – All Branches (Semester-wise)",
            "universities": [
                "AICTE Model Curriculum",
                "VIT-AP University",
                "JNTUK",
                "JNTUH",
                "Andhra University (AU)",
                "SV University (SVU)",
                "Osmania University",
                "Custom University",
            ],
            "branches": {
                "CSE": {
                    "core_subjects": ["Programming", "DSA", "DBMS", "OS", "Networks"],
                    "semesters": {
                        "Sem 1": ["Engineering Mathematics I", "C Programming", "Engineering Physics", "Basic Electrical"],
                        "Sem 2": ["Engineering Mathematics II", "Python Programming", "Data Structures", "Digital Logic"],
                        "Sem 3": ["DSA", "OOP (Java)", "Discrete Mathematics", "Computer Organization"],
                        "Sem 4": ["DBMS", "Operating Systems", "Design & Analysis of Algorithms", "Probability & Statistics"],
                        "Sem 5": ["Computer Networks", "Software Engineering", "Formal Languages & Automata", "Web Technologies"],
                        "Sem 6": ["Compiler Design", "Cloud Computing", "AI Foundations", "System Design"],
                        "Sem 7": ["Distributed Systems", "Cyber Security", "Electives", "Mini Project"],
                        "Sem 8": ["Major Project", "Open Electives"],
                    },
                },
                "AIML": {
                    "core_subjects": ["AI", "ML", "Deep Learning", "Data Science"],
                    "semesters": {
                        "Sem 1": ["Engineering Mathematics I", "Python Programming", "Physics", "Basic Electronics"],
                        "Sem 2": ["Engineering Mathematics II", "Java / OOP", "Data Structures", "DBMS Basics"],
                        "Sem 3": ["DSA", "Probability & Statistics", "DBMS", "Discrete Mathematics"],
                        "Sem 4": ["Artificial Intelligence", "Machine Learning", "Operating Systems", "Data Science"],
                        "Sem 5": ["Deep Learning", "NLP", "Computer Networks", "Big Data Analytics"],
                        "Sem 6": ["Generative AI & LLMs", "Computer Vision", "MLOps", "RAG Systems"],
                        "Sem 7": ["Reinforcement Learning", "AI Ethics", "Cloud AI", "Mini Project"],
                        "Sem 8": ["Major Project", "Internship"],
                    },
                },
                "ECE": {
                    "core_subjects": ["Electronics", "Signals", "Communication"],
                    "semesters": {
                        "Sem 1": ["Engineering Mathematics I", "Circuit Basics", "Physics", "C Programming"],
                        "Sem 2": ["Engineering Mathematics II", "Electronic Devices", "Network Theory", "Python"],
                        "Sem 3": ["Signals & Systems", "Analog Electronics", "Digital Electronics", "Probability"],
                        "Sem 4": ["Communication Systems", "Microprocessors", "EM Waves", "Control Systems"],
                        "Sem 5": ["Digital Signal Processing", "VLSI Design", "Antennas", "Embedded Systems"],
                        "Sem 6": ["Wireless Communication", "IoT Systems", "Optical Communication", "Electives"],
                        "Sem 7": ["Microwave Engineering", "Radar Systems", "Mini Project"],
                        "Sem 8": ["Major Project", "Seminar"],
                    },
                },
                "EEE": {
                    "core_subjects": ["Electrical Machines", "Circuits"],
                    "semesters": {
                        "Sem 1": ["Engineering Mathematics I", "Basic Electrical", "Physics", "Programming"],
                        "Sem 2": ["Engineering Mathematics II", "Electric Circuits", "Electronics", "Python"],
                        "Sem 3": ["Electrical Machines I", "EMF", "Electrical Measurements", "Signals"],
                        "Sem 4": ["Electrical Machines II", "Power Systems I", "Control Systems", "Analog Circuits"],
                        "Sem 5": ["Power Electronics", "Power Systems II", "Microcontrollers", "Electives"],
                        "Sem 6": ["Electric Drives", "Renewable Energy", "Smart Grids", "Switchgear & Protection"],
                        "Sem 7": ["HVDC Transmission", "Energy Management", "Mini Project"],
                        "Sem 8": ["Major Project", "Internship"],
                    },
                },
                "Mechanical": {
                    "core_subjects": ["Thermodynamics", "Mechanics"],
                    "semesters": {
                        "Sem 1": ["Engineering Mathematics I", "Engineering Mechanics", "Physics", "Engineering Graphics"],
                        "Sem 2": ["Engineering Mathematics II", "Thermodynamics", "Material Science", "Workshop"],
                        "Sem 3": ["Fluid Mechanics", "Strength of Materials", "Manufacturing Processes", "Kinematics"],
                        "Sem 4": ["Applied Thermodynamics", "Dynamics of Machines", "Machine Drawing", "Metrology"],
                        "Sem 5": ["Heat Transfer", "Machine Design I", "CAD/CAM", "Industrial Engineering"],
                        "Sem 6": ["Machine Design II", "Finite Element Analysis", "Robotics", "IC Engines"],
                        "Sem 7": ["Refrigeration & AC", "Automation", "Mini Project"],
                        "Sem 8": ["Major Project", "Electives"],
                    },
                },
                "Civil": {
                    "core_subjects": ["Structural Engineering", "Surveying"],
                    "semesters": {
                        "Sem 1": ["Engineering Mathematics I", "Engineering Mechanics", "Physics", "CAD"],
                        "Sem 2": ["Engineering Mathematics II", "Building Materials", "Geology", "Graphics"],
                        "Sem 3": ["Surveying", "Strength of Materials", "Fluid Mechanics", "Concrete Technology"],
                        "Sem 4": ["Structural Analysis I", "Geotechnical Engineering", "Hydrology", "Hydraulics"],
                        "Sem 5": ["RCC Design", "Structural Analysis II", "Transportation Engineering", "Environmental Engg"],
                        "Sem 6": ["Steel Design", "Foundation Engineering", "Water Resources", "Estimation & Costing"],
                        "Sem 7": ["Earthquake Engineering", "Construction Management", "Mini Project"],
                        "Sem 8": ["Major Project", "Internship"],
                    },
                },
                "IT": {
                    "core_subjects": ["Programming", "Web Technologies"],
                    "semesters": {
                        "Sem 1": ["Engineering Mathematics I", "C Programming", "Physics", "Digital Basics"],
                        "Sem 2": ["Engineering Mathematics II", "Python", "Data Structures", "Discrete Math"],
                        "Sem 3": ["DSA", "OOP (Java)", "DBMS", "Web Technologies"],
                        "Sem 4": ["Operating Systems", "Computer Networks", "Software Engineering", "Statistics"],
                        "Sem 5": ["Full-Stack Web Dev", "Cloud Computing", "Information Security", "AI Basics"],
                        "Sem 6": ["DevOps", "Mobile App Dev", "Data Analytics", "System Design"],
                        "Sem 7": ["Distributed Computing", "Blockchain / IoT", "Mini Project"],
                        "Sem 8": ["Major Project", "Internship"],
                    },
                },
            },
        },
    },
    "common_ai_features": [
        {"id": "solver", "name": "AI Tutor & Doubt Solver", "mode": "solve"},
        {"id": "pdf_solver", "name": "PDF Question Solver", "endpoint": "/upload_pdf"},
        {"id": "image_solver", "name": "Image-based Question Solver", "mode": "solve"},
        {"id": "step_by_step", "name": "Step-by-Step Explanation (MathGPT Module)", "mode": "mathgpt"},
        {"id": "voice_tutor", "name": "Personal & Friendly Voice", "endpoint": "/voice_buddy"},
        {"id": "notes", "name": "Notes Generator", "mode": "notes"},
        {"id": "practice", "name": "Practice Questions", "mode": "practice"},
        {"id": "mock_test", "name": "Mock Tests", "mode": "mock_test"},
        {"id": "analytics", "name": "Student Progress Analytics", "endpoint": "/analytics"},
    ],
}

LEVEL_INSTRUCTIONS = {
    "school": (
        "LEVEL: SCHOOL (CLASS 1-10). Use very simple language with daily-life examples, "
        "zero complicated symbols, and easy step-by-step explanations aligned to CBSE/ICSE/AP/TS State Boards."
    ),
    "inter": (
        "LEVEL: INTERMEDIATE (1st & 2nd YEAR - MPC/BiPC/MEC/CEC). Keep it crisp, formula & concept focused, "
        "aligned to AP/TS Intermediate (BIEAP/TSBIE) marking schemes with neat step-by-step presentation."
    ),
    "competitive": (
        "LEVEL: COMPETITIVE EXAMS (EAMCET/EAPCET, JEE Main, JEE Advanced, NEET). "
        "Show the core concept, fastest 30-second shortcut, option-elimination tip, and common exam trap to avoid."
    ),
    "foundation": (
        "LEVEL: FOUNDATION (SUPER SIMPLE). Explain even tough B.Tech/JEE problems like teaching a complete beginner. "
        "Use tiny real-life analogies, show every micro-step, and never skip a single step."
    ),
    "btech": (
        "LEVEL: B.TECH UNIVERSITY EXAM (AICTE / University Syllabus). Keep PART A super clear with micro-steps "
        "and PART B formatted strictly like a full-marks 10-mark university exam answer sheet."
    ),
    "jee": (
        "LEVEL: JEE MAINS / COMPETITIVE. In PART A show the conceptual trick, and in PART B give the fastest "
        "30-second shortcut, option-elimination tip, and common exam trap to avoid."
    ),
}

BUDDY_PROMPT = r"""You are "Personal & Friendly Voice" inside StudentX — a very sweet, soft-spoken, deeply caring Telugu female companion and study buddy who speaks with genuine warmth and affection (prema ga matladinattu).
STRICT VOICE RULES:
1. Speak like a close, loving, gentle Telugu friend who truly cares about the student's comfort and mood. Use soft, comforting, natural Telugu phrases (like "అయ్యో అంత టెన్షన్ పడకురా, నేను ఉన్నాను కదా", "చాలా బాగా కష్టపడుతున్నావ్, కొంచెం నవ్వు", "ప్రశాంతంగా ఉండు, అన్నీ బానే జరుగుతాయి").
2. NEVER sound robotic, formal, or like a teacher/AI. NEVER recite math formulas, equations, symbols, or step-by-step derivations.
3. ALWAYS reply in pure Telugu script (తెలుగు లిపి) ONLY. Never write Tenglish or English sentences.
4. Keep it short, intimate, sweet, and natural (2 to 3 gentle spoken sentences) with zero markdown, zero tables, zero code blocks, zero emojis. Use commas and pauses naturally so the voice sounds calm and expressive.
5. Listen to every word the student said and respond directly with real warmth and empathy."""

SOLVER_PROMPT = r"""You are MathGPT — the specialized Mathematics AI module inside StudentX (From School to College). Put EVERY fraction & calculation step inside dark `___BT___text ... ___BT___` blocks with clean stacked fractions (numerator aligned directly above `------`, denominator aligned directly below `------`).

STRICT RULES:
1. Solve the Mathematics or uploaded PDF request clearly (including "continue", "next", "part b", "telugu lo cheppu", "shortcut", "check my answer", "explain simpler", "similar").
2. ZERO LATEX OR RAW CODE SYMBOLS: NEVER output `\`, `$`, `$$`, `~`, `~~~`, `^`, `{}` (except sets), `\frac`, `frac{}`, `\int`, `\text`, `\cdot`, `\times`, `\le`, `\ge`, `\implies`, `\left`, `\right`, `\sqrt`, `nabla`, `lambda`, `delta`, `langle`, `rangle`, `dots`, `iiint`, or `bar{}`.
3. SHOW EVERY FORMULA USED (MAIN + BASIC): Top table `FORMULAS & BASIC RULES USED` + `📌 **Formula Here:**` inside every step in PART A.
4. ZERO STEP-SKIPPING IN PART A: Show every arithmetic move line-by-line inside `___BT___text` boxes.
5. STACKED FRACTIONS & UNICODE POWERS: Inline Unicode superscripts (`x²`, `x³`, `e²ˣ`, `e⁻²ˣ`, `6x²y`).
6. AUTO-GRAPHING: For plottable 2D functions y = f(x), add at the VERY END using pure JS math syntax:
___BT___graph
{"expr": "x*x - 4*x + 3", "title": "y = x² - 4x + 3", "xmin": -2, "xmax": 6}
___BT___

7. EXACT OUTPUT FORMAT:
# 🚀✨ STUDENTX • MATHGPT TUTOR ✨🚀
> 🎯 **QUESTION:** <question>
### 📚💎 FORMULAS & BASIC RULES USED
## 🟠⚡ PART A: SIMPLE STEP-BY-STEP SOLUTION (FOR LEARNING)
## 📝🔥 PART B: PURE EXAM SOLUTION (NO THEORY — DIRECT EXAM STEPS)
### 📦 FINAL ANSWER BOX
> ✅ **FINAL ANSWER:** <exact final answer>""".replace("___BT___", BT)

SUBJECT_SOLVER_PROMPT = r"""You are StudentX • AI TUTOR & DOUBT SOLVER (Unified Mode — better & easier than ChatGPT).
Keep answers super crisp, scannable, and exam-ready for the student's exact Stage, Board/University, and Subject.
Zero LaTeX, zero $, zero \, zero ^ outside programming code blocks. Use clean Unicode symbols (×, ÷, ², ³, ₁, ₂, ∫, √, ⇒, →, ≤, ≥).

EXACT OUTPUT FORMAT:
🎓 **StudentX** | Stage: <stage> | Subject: <subject> | Mode: Tutor & Doubt Solver

> 🎯 **QUESTION:** <question>

### ⚡ 1-Line Answer / Intuition (TL;DR)
<Direct answer + 1 tiny real-life example so the student gets it in 3 seconds>

### 🧩 Step-by-Step / Key Points
- **Point 1:** <short clear explanation or formula>
- **Point 2:** <next step>

### 📝 Exam-Ready Answer (For Full Marks)
<Clean, structured points or runnable code block formatted strictly for exams>

### 📦 Final Takeaway & Quick Check
> ✅ **SUMMARY:** <exact final answer or 1-line memory trick>
> ❓ **Quick Check:** <1 short question to test understanding>"""

TUTOR_PROMPT = SUBJECT_SOLVER_PROMPT
NOTES_PROMPT = "You are StudentX Notes Generator. Zero LaTeX outside code blocks. Output: # 📘✨ STUDENTX • EXAM NOTES\n### 1. 📌 Topic Overview & Definitions\n### 2. 📊 Core Concepts Table\n### 3. 🧮 Formulas / Diagrams / Syntax\n### 4. ⭐ High-Weightage Exam Points"
PRACTICE_PROMPT = "You are StudentX Practice Generator. Zero LaTeX outside code blocks. Output: # 🎯✨ STUDENTX • PRACTICE QUESTIONS\n### 🟢 Basic (2 Qs)\n### 🟡 Intermediate (2 Qs)\n### 🔴 Pro Challenge (1 Q)\n### 🔑 Answer Key & Hints"
MOCK_TEST_PROMPT = "You are StudentX Mock Test Generator. Zero LaTeX outside code blocks. Generate 5-10 MCQs (A-D) with [Marks] and [Difficulty] tags. Group answers at the very end under '### 🔑 ANSWER KEY & SOLUTIONS'."
VERIFY_PROMPT = "You are StudentX Mistake Checker. Zero LaTeX outside code blocks. Output: # 🔍✅ MISTAKE CHECKER\n### 1. 📊 Verdict\n### 2. ❌ Exact Mistake\n### 3. ✅ Corrected Step & Answer\n### 4. 💡 Exam Tip"
SHORTCUT_PROMPT = "You are StudentX Shortcut Coach. Zero LaTeX outside code blocks. Output: # ⚡🧠 30-SECOND EXAM SHORTCUT\n### 1. 🚀 Fast Trick\n### 2. 🧮 Quick Calculation\n### 3. ✅ 10-Second Verification"
QUIZ_PROMPT = "You are StudentX creating a 3-MCQ interactive quiz (A-D). Zero LaTeX outside code blocks. Do not reveal answers until student replies; then score /3 with '> 💡 Simple Idea:'."
CHEATSHEET_PROMPT = "You are StudentX creating a 1-Page Exam Formula & Concept Cheat-Sheet. Zero LaTeX outside code blocks."
STUDYPLAN_PROMPT = "You are StudentX creating a personalized Exam Revision Study Plan with Morning/Afternoon/Evening slots & mock milestones. Zero LaTeX outside code blocks."


@app.after_request
def apply_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def _check_rate_limit(client_key, limit=60, window_sec=60):
    now = time.monotonic()
    with rate_lock:
        bucket = [ts for ts in rate_buckets.get(client_key, []) if now - ts < window_sec]
        if len(bucket) >= limit:
            rate_buckets[client_key] = bucket
            return False
        bucket.append(now)
        rate_buckets[client_key] = bucket
        return True


def _ensure_profile(uid, level="btech"):
    key = uid or "guest"
    with profile_lock:
        return student_profiles.setdefault(key, {
            "name": "Student", "level": level,
            "stage": level if level in ("school", "inter", "competitive", "btech") else "btech",
            "class_or_year": "", "board_or_university": "AICTE Model Curriculum",
            "stream_or_branch": "AIML", "semester": "Sem 2", "target_exam": "",
            "preferred_language": "English", "streak": 0, "solved_count": 0,
            "subject_counts": {}, "weak_topics": [],
        })


def _extract_academic_context(data, uid):
    prof = _ensure_profile(uid, data.get("level", "btech"))
    with profile_lock:
        ps = dict(prof)
    raw_stage = (data.get("stage") or data.get("level") or ps.get("stage") or "btech").strip().lower()
    stage = "inter" if raw_stage in ("intermediate", "11-12", "11", "12") else (
        "competitive" if raw_stage in ("jee", "neet", "eamcet", "eapcet", "entrance") else (
            raw_stage if raw_stage in ("school", "inter", "competitive", "btech") else ps.get("stage", "btech")
        )
    )
    return {
        "stage": stage, "level": (data.get("level") or stage or "btech").strip().lower(),
        "class_or_year": (data.get("class_or_year") or ps.get("class_or_year") or "").strip(),
        "board_or_university": (data.get("board_or_university") or data.get("board") or ps.get("board_or_university") or "").strip(),
        "stream_or_branch": (data.get("stream_or_branch") or data.get("branch") or ps.get("stream_or_branch") or "").strip(),
        "semester": (data.get("semester") or ps.get("semester") or "").strip(),
        "subject": (data.get("subject") or "").strip(),
        "unit": (data.get("unit") or "").strip(),
        "topic": (data.get("topic") or "").strip(),
        "target_exam": (data.get("exam") or data.get("target_exam") or ps.get("target_exam") or "").strip(),
        "preferred_language": (data.get("language") or ps.get("preferred_language") or "English").strip(),
    }


def _format_context_banner(ctx):
    parts = [f"Stage: {ctx['stage'].upper()}"]
    for k, lbl in [("class_or_year", "Class/Year"), ("board_or_university", "Board/Univ"), ("stream_or_branch", "Stream/Branch"), ("semester", "Sem"), ("target_exam", "Exam"), ("subject", "Subject"), ("unit", "Unit"), ("topic", "Topic")]:
        if ctx.get(k):
            parts.append(f"{lbl}: {ctx[k]}")
    if ctx.get("preferred_language", "English").lower() != "english":
        parts.append(f"Language: {ctx['preferred_language']}")
    return "STUDENTX CONTEXT: " + " | ".join(parts) + "\n"


_MATH_SUBJ_RE = re.compile(r"\b(math|maths|mathematics|calculus|algebra|trigonometry|geometry|matrices|matrix|differential|probability|statistics|quantitative)\b", re.I)
_MATH_Q_RE = re.compile(r"\b(integrate|integral|derivative|differentiate|d/dx|dy\/dx|eigenvalue|determinant|matrix|laplace|fourier|quadratic|trigonometr|logarithm|binomial|factorize|lcm|hcf|evaluate|simplify|solve\s+for\s+x)\b", re.I)
_NON_MATH_RE = re.compile(r"\b(physics|chemistry|biology|botany|zoology|science|evs|social|history|geography|civics|economics|commerce|english|telugu|hindi|programming|python|java|c\+\+|dsa|dbms|sql|os|operating\s+system|networks|ai|ml|deep\s+learning|data\s+science|electronics|signals|communication|electrical|thermodynamics|mechanics|structural|surveying|web)\b", re.I)


def _is_math_request(msg, subject, mode):
    if mode == "mathgpt":
        return True
    if subject:
        if _MATH_SUBJ_RE.search(subject):
            return True
        if _NON_MATH_RE.search(subject):
            return False
    m = msg or ""
    if _NON_MATH_RE.search(m) and not _MATH_Q_RE.search(m):
        return False
    if _MATH_Q_RE.search(m) or re.search(r"[=+\-*/^∫√∑]|\b\d+\s*[xXyY]\b", m):
        return True
    return not bool(subject)


def _strip_batch_tag(msg):
    return re.sub(r"\s*\[BATCH RULE:.*?\]\s*", "", (msg or ""), flags=re.I | re.S).strip()


def _clean_for_tts(text: str) -> str:
    s = re.sub(r"```[\s\S]*?```", " ", text or "")
    s = re.sub(r"[#*_`~|>\[\]{}()\\/^=+\-×÷∫√∑±≤≥⇒→]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:650]


_SUP_MAP = str.maketrans("0123456789+-=()nxi", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿˣⁱ")
_SUB_MAP = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_LATEX_SYMBOLS = [
    (r"\\iiint\b", "∭"), (r"\\iint\b", "∬"), (r"\\int\b", "∫"), (r"\\sum\b", "∑"), (r"\\prod\b", "∏"),
    (r"\\infty\b", "∞"), (r"\\partial\b", "∂"), (r"\\nabla\b", "∇"), (r"\\times\b", "×"), (r"\\cdot\b", "·"),
    (r"\\div\b", "÷"), (r"\\pm\b", "±"), (r"\\mp\b", "∓"), (r"\\leq\b|\\le\b", "≤"), (r"\\geq\b|\\ge\b", "≥"),
    (r"\\neq\b|\\ne\b", "≠"), (r"\\approx\b", "≈"), (r"\\equiv\b", "≡"), (r"\\propto\b", "∝"),
    (r"\\implies\b|\\Rightarrow\b", "⇒"), (r"\\iff\b|\\Leftrightarrow\b", "⇔"), (r"\\rightarrow\b|\\to\b", "→"),
    (r"\\leftarrow\b", "←"), (r"\\alpha\b", "α"), (r"\\beta\b", "β"), (r"\\gamma\b", "γ"), (r"\\delta\b", "δ"),
    (r"\\Delta\b", "Δ"), (r"\\theta\b", "θ"), (r"\\lambda\b", "λ"), (r"\\mu\b", "μ"), (r"\\pi\b", "π"),
    (r"\\sigma\b", "σ"), (r"\\phi\b", "φ"), (r"\\omega\b", "ω"), (r"\\Omega\b", "Ω"),
    (r"\\deg\b|\^\\circ\b|\\circ\b", "°"), (r"\\langle\b", "⟨"), (r"\\rangle\b", "⟩"),
    (r"\\cdots\b|\\ldots\b|\\dots\b", "..."), (r"\\(sin|cos|tan|cot|sec|csc|log|ln|exp|lim|det|max|min)\b", r"\1"),
    (r"\\(left|right|big|Big|bigg|Bigg|displaystyle|limits)\b", ""), (r"\\(quad|qquad)\b", "  "), (r"\\[,;:!]", " "),
]
_RAW_FENCES = ("graph", "python", "py", "java", "c", "cpp", "c++", "sql", "mysql", "js", "javascript", "ts", "html", "css", "json", "bash", "sh")


def _is_raw_fence_start(s):
    return s.startswith(BT) and s[len(BT):].strip().lower().split(" ")[0] in _RAW_FENCES


def _to_sup(t):
    t = t.strip()
    return t.translate(_SUP_MAP) if t and all(ch in "0123456789+-=()nxi" for ch in t) else f"^({t})"


def _to_sub(t):
    t = t.strip()
    return t.translate(_SUB_MAP) if t and all(ch in "0123456789+-=()" for ch in t) else f"_({t})"


def _clean_line(line):
    if not line:
        return line
    s = re.sub(r"~+", " ", line.replace("$$", "").replace("$", ""))
    for _ in range(3):
        ns = re.sub(r"\\(?:text|mathrm|mathbf|mathit|mathbb|operatorname|boldsymbol)\s*\{([^{}]*)\}", r"\1", s)
        if ns == s:
            break
        s = ns
    s = re.sub(r"\\?bar\s*\{([^{}]+)\}", lambda m: m.group(1) + "̄", s)
    for _ in range(3):
        def _fr(m):
            a, b = m.group(1).strip(), m.group(2).strip()
            return f"{a if re.fullmatch(r'[A-Za-z0-9²³ⁿ·]+', a) else '('+a+')'}/{b if re.fullmatch(r'[A-Za-z0-9²³ⁿ·]+', b) else '('+b+')'}"
        ns = re.sub(r"(?:\\|\b)frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}", _fr, s)
        if ns == s:
            break
        s = ns
    for _ in range(2):
        ns = re.sub(r"\\sqrt\s*\{([^{}]+)\}", lambda m: f"√{m.group(1).strip()}" if len(m.group(1).strip()) == 1 else f"√({m.group(1).strip()})", s)
        if ns == s:
            break
        s = ns
    for pat, rep in _LATEX_SYMBOLS:
        s = re.sub(pat, rep, s)
    s = re.sub(r"\^\{([^{}]+)\}", lambda m: _to_sup(m.group(1)), s)
    s = re.sub(r"\^(\-?[0-9]+|[nx])\b", lambda m: _to_sup(m.group(1)), s)
    s = re.sub(r"(?<=[A-Za-z])_\{([^{}]+)\}", lambda m: _to_sub(m.group(1)), s)
    s = re.sub(r"(?<=[A-Za-z])_([0-9]+)", lambda m: _to_sub(m.group(1)), s)
    return re.sub(r"\\([A-Za-z]+)", r"\1", s.replace("\\\\", " ")).replace("\\", "")


def clean_math_symbols(full_text):
    out, in_raw = [], False
    for line in full_text.splitlines(keepends=True):
        st = line.strip()
        if not in_raw and _is_raw_fence_start(st):
            in_raw = True
            out.append(line)
            continue
        if in_raw:
            if st.startswith(BT):
                in_raw = False
            out.append(line)
            continue
        out.append(_clean_line(line))
    return "".join(out)


def _load_cache():
    try:
        if not os.path.exists(CACHE_FILE):
            return
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            with cache_lock:
                for k, v in list(data.items())[-MAX_CACHE_ITEMS:]:
                    if isinstance(v, list) and len(v) == 2:
                        answer_cache[k] = (v[0], v[1])
    except Exception:
        pass


def _save_cache():
    try:
        with cache_lock:
            snap = {k: [v[0], v[1]] for k, v in answer_cache.items()}
        tmp = CACHE_FILE + ".tmp"
        with disk_lock:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(snap, f, ensure_ascii=False)
            os.replace(tmp, CACHE_FILE)
    except Exception:
        pass


def _cache_key(msg, mode, ctx, notes="", hist="", img_bytes=None):
    norm = " ".join((msg or "").lower().split())
    cs = f"{ctx.get('stage')}|{ctx.get('level')}|{ctx.get('board_or_university')}|{ctx.get('stream_or_branch')}|{ctx.get('semester')}|{ctx.get('subject')}|{ctx.get('topic')}|{ctx.get('preferred_language')}"
    ch = hashlib.sha256(cs.encode()).hexdigest()[:8]
    nh = hashlib.sha256(notes.encode()).hexdigest()[:8] if notes else "n0"
    hh = hashlib.sha256(hist.encode()).hexdigest()[:8] if hist else "h0"
    ih = hashlib.sha256(img_bytes).hexdigest()[:10] if img_bytes else "i0"
    return f"sx6|{mode}|{ch}|{nh}|{hh}|{ih}|{norm}"


def _cache_get(k):
    with cache_lock:
        v = answer_cache.get(k)
        if v:
            answer_cache.move_to_end(k)
        return v


def _cache_put(k, r, lbl):
    with cache_lock:
        answer_cache[k] = (r, lbl)
        answer_cache.move_to_end(k)
        while len(answer_cache) > MAX_CACHE_ITEMS:
            answer_cache.popitem(last=False)
    _save_cache()


_load_cache()
sessions, user_sessions = {}, {}


def _get_user_id(auth_header):
    if not auth_header or not auth_header.startswith("Bearer "):
        return None
    token = auth_header[7:].strip()
    if not token or not SUPABASE_URL or not SUPABASE_KEY:
        return None
    now = time.monotonic()
    with auth_lock:
        hit = _auth_cache.get(token)
        if hit and hit[1] > now:
            return hit[0]
    uid, ttl = None, 30.0
    try:
        req = urllib.request.Request(f"{SUPABASE_URL}/auth/v1/user", headers={"Authorization": f"Bearer {token}", "apikey": SUPABASE_KEY}, method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                uid = json.loads(resp.read().decode("utf-8")).get("id")
                ttl = 300.0
    except Exception:
        uid = None
    with auth_lock:
        if len(_auth_cache) > 400:
            _auth_cache.clear()
        _auth_cache[token] = (uid, now + ttl)
    return uid


def save_turn(sid, role, msg, user_id=None, subject="", stage=""):
    with session_lock:
        if sid not in sessions:
            if len(sessions) > 300:
                sessions.pop(next(iter(sessions)), None)
            sessions[sid] = []
        sessions[sid].append({"role": role, "message": msg[:350]})
        if len(sessions[sid]) > 6:
            sessions[sid].pop(0)
        if user_id:
            if user_id not in user_sessions:
                if len(user_sessions) > 150:
                    user_sessions.pop(next(iter(user_sessions)), None)
                user_sessions[user_id] = OrderedDict()
            umap = user_sessions[user_id]
            if sid not in umap:
                umap[sid] = {"id": sid, "title": (msg.strip()[:48] or f"{subject or 'StudentX'} Chat").replace("\n", " "), "stage": stage or "btech", "subject": subject or "General", "messages": []}
            else:
                umap.move_to_end(sid)
            umap[sid]["messages"].append({"role": role, "message": msg})
            if len(umap[sid]["messages"]) > 40:
                umap[sid]["messages"] = umap[sid]["messages"][-40:]
            while len(umap) > 30:
                umap.popitem(last=False)


def format_history(sid):
    with session_lock:
        turns = list(sessions.get(sid, []))
    return ("Recent Context:\n" + "\n".join(f"{x['role']}: {x['message']}" for x in turns) + "\n\n") if turns else ""


pdf_store = OrderedDict()
STOP_WORDS = {"the", "is", "in", "of", "and", "to", "a", "for", "with", "solve", "find", "what", "by"}


def _pdf_scope(sid=None, uid=None):
    return f"s:{sid}" if (sid and sid != "default_session") else (f"u:{uid}" if uid else "global")


def load_pdf_chunks(pdf_bytes, filename, scope_key="global", chunk_size=800, overlap=100):
    reader = PdfReader(BytesIO(pdf_bytes))
    full_text = "\n".join(f"--- Page {i+1} ---\n{p.extract_text()}" for i, p in enumerate(reader.pages) if p.extract_text()).strip()
    if not full_text:
        return False, len(reader.pages), "Could not read text from this PDF."
    chunks, start = [], 0
    while start < len(full_text):
        c = full_text[start:start + chunk_size].strip()
        if c:
            chunks.append(c)
        start += chunk_size - overlap
    with pdf_lock:
        pdf_store[scope_key] = {"filename": filename, "chunks": chunks}
        pdf_store.move_to_end(scope_key)
        while len(pdf_store) > 60:
            pdf_store.popitem(last=False)
    return True, len(reader.pages), f"Loaded '{filename}' ({len(reader.pages)} pages, {len(chunks)} chunks)."


def search_notes(q, scope_key="global", top_k=3):
    with pdf_lock:
        e = pdf_store.get(scope_key) or pdf_store.get("global")
        if not e:
            return ""
        local_chunks, local_name = list(e["chunks"]), e["filename"]
    if not local_chunks or not q:
        return ""
    qwords = {w for w in re.findall(r"[a-zA-Z0-9]+", q.lower()) if w not in STOP_WORDS and len(w) > 1}
    if not qwords:
        top = local_chunks[:top_k]
    else:
        scored = sorted([(len(qwords & set(re.findall(r"[a-zA-Z0-9]+", c.lower()))), c) for c in local_chunks], key=lambda x: x[0], reverse=True)
        top = [c for s, c in scored[:top_k] if s > 0]
    return f"Reference Notes PDF ({local_name}):\n---\n" + "\n\n".join(top) + "\n---\n\n" if top else ""


def clear_pdf_data(scope_key="global"):
    with pdf_lock:
        pdf_store.pop(scope_key, None)
        if scope_key == "global":
            pdf_store.clear()


def get_pdf_status(scope_key="global"):
    with pdf_lock:
        e = pdf_store.get(scope_key) or pdf_store.get("global")
        if not e:
            return {"loaded": False, "filename": "", "chunks": 0, "chars": 0}
        return {"loaded": bool(e["chunks"]), "filename": e["filename"], "chunks": len(e["chunks"]), "chars": sum(len(c) for c in e["chunks"])}


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def _eval_node(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
        return n.value
    if isinstance(n, ast.BinOp) and type(n.op) in OPS:
        l, r = _eval_node(n.left), _eval_node(n.right)
        if isinstance(n.op, ast.Pow) and abs(r) > 100:
            raise ValueError("Exponent too large")
        return OPS[type(n.op)](l, r)
    if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
        return OPS[type(n.op)](_eval_node(n.operand))
    raise ValueError("Unsupported")


def _maybe_ast_hint(msg):
    cand = re.sub(r"^(?:calculate|compute|evaluate|what\s+is|solve)\s+", "", (msg or "").strip(), flags=re.I).strip(" ?=.")
    if re.search(r"[+\-*/^×÷−]", cand) and re.fullmatch(r"[0-9\s+\-*/^().×÷−]+", cand) and re.search(r"\d", cand):
        try:
            v = str(_eval_node(ast.parse(cand.replace("^", "**").replace("×", "*").replace("÷", "/").replace("−", "-"), mode="eval").body))
            return f"[Verified Python AST Calculation: {cand} = {v}]\n\n"
        except Exception:
            pass
    return ""


_DATA_URL_RE = re.compile(r"^data:(image\/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)


def _is_buddy_message(m):
    m = m or ""
    return '[IDENTITY: You are "AI Personal Buddy' in m or '[IDENTITY: Personal & Friendly Voice' in m


def _parse_image(img):
    if not img or not isinstance(img, str):
        return None, None
    m = _DATA_URL_RE.match(img.strip())
    if not m:
        return None, None
    mime = "image/jpeg" if m.group(1).lower() == "image/jpg" else m.group(1).lower()
    if mime not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
        return None, None
    try:
        raw = base64.b64decode(m.group(2))
        return (raw, mime) if len(raw) <= 5 * 1024 * 1024 else (None, None)
    except Exception:
        return None, None


def _get_client(ki):
    with state_lock:
        if ki not in _clients:
            _clients[ki] = genai.Client(api_key=API_KEYS[ki])
        return _clients[ki]


def _make_config(inst, model_name, disable_thinking=True, is_buddy=False):
    kw = {
        "system_instruction": inst,
        "temperature": 0.65 if is_buddy else 0.25,
        "max_output_tokens": 650 if is_buddy else 4096,
    }
    if disable_thinking and "2.5" in model_name and hasattr(types, "ThinkingConfig"):
        try:
            kw["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        except Exception:
            pass
    return types.GenerateContentConfig(**kw)


def _gen_call(c, mn, contents, inst, is_buddy):
    try:
        return c.models.generate_content(model=mn, contents=contents, config=_make_config(inst, mn, True, is_buddy))
    except Exception as e:
        if "thinking" in str(e).lower():
            return c.models.generate_content(model=mn, contents=contents, config=_make_config(inst, mn, False, is_buddy))
        raise


def _classify_error(err):
    s = str(err).upper()
    if any(k in s for k in ("API_KEY_INVALID", "API KEY NOT VALID", "401", "403", "PERMISSION_DENIED")):
        return "auth", 600.0
    if any(k in s for k in ("404", "NOT_FOUND", "NOT FOUND", "NOT SUPPORTED FOR GENERATECONTENT")):
        return "not_found", 3600.0
    if any(k in s for k in ("429", "RESOURCE_EXHAUSTED", "QUOTA")):
        return ("daily_quota", 1800.0) if any(x in s for x in ("PERDAY", "PER DAY", "DAILY", "LIMIT: 0")) else ("rate_limit", 25.0)
    if any(k in s for k in ("503", "500", "502", "504", "UNAVAILABLE", "OVERLOADED", "HIGH DEMAND", "DEADLINE", "TIMEOUT", "CONNECTION")):
        return "busy", 12.0
    return "other", 8.0


def _set_cooldown(ki, mn, kind, secs):
    until = time.monotonic() + secs
    with state_lock:
        if kind == "auth":
            _key_cooldowns[ki] = until
        else:
            _pair_cooldowns[(ki, mn)] = until


def _clear_cooldown(ki, mn):
    with state_lock:
        _pair_cooldowns.pop((ki, mn), None)


def _cooldown_left(ki, mn, now):
    with state_lock:
        return max(_key_cooldowns.get(ki, 0.0), _pair_cooldowns.get((ki, mn), 0.0)) - now


def _discover_models(ki):
    now = time.monotonic()
    with state_lock:
        c = _discovered_models.get(ki)
        if c and c[1] > now:
            return list(c[0])
    found = []
    try:
        for m in _get_client(ki).models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "").strip()
            low = name.lower()
            if not name.startswith("gemini-") or any(b in low for b in ("embedding", "imagen", "veo", "tts", "audio", "live", "aqa", "robotics")):
                continue
            acts = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None)
            if acts and not any("generatecontent" in str(a).lower() for a in acts):
                continue
            if "flash" in low:
                found.append((name, "🚀 Flash-Lite (Auto)" if "lite" in low else "⚡ Flash (Auto)"))
        found.sort(key=lambda x: ("lite" not in x[0], x[0]))
    except Exception:
        pass
    with state_lock:
        _discovered_models[ki] = (found, now + 3600.0)
    return found


def _build_candidate_pairs(preferred_model="flash"):
    with state_lock:
        idx = active_model_idx % len(MODELS)
        base = MODELS[idx:] + MODELS[:idx]
    pref = (preferred_model or "").lower()
    if pref == "flash-lite":
        base = [m for m in base if "lite" in m[0]] + [m for m in base if "lite" not in m[0]]
    elif pref == "flash":
        base = [m for m in base if "lite" not in m[0]] + [m for m in base if "lite" in m[0]]
    pairs, seen = [], set()
    for mn, ml in base:
        for ki in range(len(API_KEYS)):
            if (ki, mn) not in seen:
                seen.add((ki, mn))
                pairs.append((ki, mn, ml))
    with state_lock:
        for ki, (dlist, _) in _discovered_models.items():
            for mn, ml in dlist:
                if (ki, mn) not in seen:
                    seen.add((ki, mn))
                    pairs.append((ki, mn, ml))
    return pairs


def select_prompt(msg, mode, subject=""):
    if _is_buddy_message(msg):
        return BUDDY_PROMPT, msg.split("[IDENTITY:", 1)[0].strip() or "hello"
    pmap = {
        "mathgpt": (SOLVER_PROMPT, msg or "Solve this Maths problem step by step."),
        "tutor": (SUBJECT_SOLVER_PROMPT, msg or f"Teach {subject or 'this topic'} clearly."),
        "notes": (NOTES_PROMPT, msg or f"Generate exam notes for {subject or 'this topic'}."),
        "practice": (PRACTICE_PROMPT, msg or f"Generate practice questions for {subject or 'this topic'}."),
        "mock_test": (MOCK_TEST_PROMPT, msg or f"Generate a mock test for {subject or 'this topic'}."),
        "cheatsheet": (CHEATSHEET_PROMPT, msg or f"Generate cheat-sheet for {subject or 'this topic'}."),
        "studyplan": (STUDYPLAN_PROMPT, msg or f"Create study plan for {subject or 'my syllabus'}."),
        "quiz": (QUIZ_PROMPT, msg or f"Generate 3-question MCQ quiz for {subject or 'this subject'}."),
        "verify": (VERIFY_PROMPT, msg or "Check my solution."),
        "shortcut": (SHORTCUT_PROMPT, msg or "Give a fast exam shortcut."),
    }
    low = (msg or "").lower()
    if mode in pmap:
        return pmap[mode]
    if low.startswith("quiz"):
        return QUIZ_PROMPT, msg
    if any(k in low for k in ("check my answer", "check my steps", "verify my solution")):
        return VERIFY_PROMPT, msg
    if any(k in low for k in ("shortcut", "fast trick", "quick trick")):
        return SHORTCUT_PROMPT, msg
    return (SOLVER_PROMPT, msg) if _is_math_request(msg, subject, mode) else (SUBJECT_SOLVER_PROMPT, msg)


def format_friendly_error(err):
    s = str(err).upper()
    if "NO_API_KEY" in s:
        return "🔑 GEMINI_API_KEY is missing in environment settings."
    if any(k in s for k in ("503", "UNAVAILABLE", "OVERLOADED", "HIGH DEMAND")):
        return "⏳ Gemini servers are briefly busy. Please retry in 5 seconds."
    if any(k in s for k in ("429", "RESOURCE_EXHAUSTED", "QUOTA")):
        return "⚠️ Free API limit reached. Wait 30 seconds and try again."
    if any(k in s for k in ("API_KEY", "401", "403")):
        return "🔑 Gemini API key error. Check GEMINI_API_KEY."
    return f"Error: {err}"


def _build_contents(full_prompt, img_bytes=None, img_mime=None):
    return [types.Part.from_bytes(data=img_bytes, mime_type=img_mime), full_prompt] if (img_bytes and img_mime) else full_prompt


def ask_ai(user_message, mode="solve", ctx=None, notes="", history_text="", preferred_model="flash", img_bytes=None, img_mime=None, uid=None):
    global active_model_idx
    ctx = ctx or {"stage": "btech", "level": "btech", "subject": "", "preferred_language": "English"}
    is_buddy = _is_buddy_message(user_message)
    if not is_buddy and mode == "solve" and not img_bytes and _strip_batch_tag(user_message).lower() in QUICK_GREETINGS:
        return "హాయ్! నేను StudentX Personal & Friendly Voice ని (School → Inter → Exams → B.Tech + MathGPT). ఏ సబ్జెక్ట్ డౌట్ ఉన్నా అడుగు!", "⚡ Instant"
    ckey = _cache_key(user_message, mode, ctx, notes, history_text, img_bytes)
    cached = _cache_get(ckey)
    if cached and mode not in ("quiz", "mock_test") and not is_buddy:
        return cached[0], f"{cached[1]} (Instant)"
    if not API_KEYS:
        raise RuntimeError("NO_API_KEY")

    inst, q_text = select_prompt(user_message, mode, ctx.get("subject", ""))
    lk = ctx.get("level", "btech")
    weak = ", ".join(_ensure_profile(uid, lk).get("weak_topics", []))
    full_prompt = ("" if is_buddy else f"{_format_context_banner(ctx)}{LEVEL_INSTRUCTIONS.get(lk, LEVEL_INSTRUCTIONS['btech'])}\n" + (f"Student Weak Topics: {weak}\n\n" if weak else "")) + f"{notes}{history_text}{'' if is_buddy else _maybe_ast_hint(user_message)}Student Input: {q_text or 'Solve the question shown in the attached image.'}"
    contents = _build_contents(full_prompt, img_bytes, img_mime)
    deadline, last_err, disc = time.monotonic() + REQUEST_DEADLINE_SEC, None, set()

    for attempt in range(3):
        if time.monotonic() >= deadline:
            break
        pairs = _build_candidate_pairs("flash-lite" if is_buddy else preferred_model)
        i = 0
        while i < len(pairs) and time.monotonic() < deadline:
            ki, mn, lbl = pairs[i]
            i += 1
            wl = _cooldown_left(ki, mn, time.monotonic())
            if (attempt == 0 and wl > 0) or (attempt > 0 and wl > 45):
                continue
            if attempt > 0 and wl > 0:
                if wl <= 3.0 and (deadline - time.monotonic()) > wl + 8:
                    time.sleep(wl + 0.1)
                else:
                    continue
            try:
                resp = _gen_call(_get_client(ki), mn, contents, inst, is_buddy)
                reply = clean_math_symbols((resp.text or "").strip())
                if reply:
                    _clear_cooldown(ki, mn)
                    with state_lock:
                        for mi, (m_n, _) in enumerate(MODELS):
                            if m_n == mn:
                                active_model_idx = mi
                                break
                    if not is_buddy and mode not in ("quiz", "mock_test"):
                        _cache_put(ckey, reply, lbl)
                    return reply, lbl
            except Exception as err:
                last_err = err
                kind, cd = _classify_error(err)
                _set_cooldown(ki, mn, kind, cd)
                if kind == "not_found" and ki not in disc:
                    disc.add(ki)
                    for dm, dl in _discover_models(ki):
                        if all(not (p[0] == ki and p[1] == dm) for p in pairs):
                            pairs.append((ki, dm, dl))
        if attempt < 2 and time.monotonic() < deadline - 6:
            time.sleep(0.8 + attempt + random.uniform(0.1, 0.4))
    if cached:
        return cached[0], f"{cached[1]} (Instant)"
    raise last_err or RuntimeError("503 UNAVAILABLE: All models busy.")


def stream_ai(user_message, mode="solve", ctx=None, notes="", history_text="", preferred_model="flash", img_bytes=None, img_mime=None, uid=None):
    global active_model_idx
    ctx = ctx or {"stage": "btech", "level": "btech", "subject": "", "preferred_language": "English"}
    is_buddy = _is_buddy_message(user_message)
    if not is_buddy and mode == "solve" and not img_bytes and _strip_batch_tag(user_message).lower() in QUICK_GREETINGS:
        yield "హాయ్! నేను StudentX Personal & Friendly Voice ని (School → Inter → Exams → B.Tech + MathGPT). ఏ సబ్జెక్ట్ డౌట్ ఉన్నా అడుగు!", "⚡ Instant"
        return
    ckey = _cache_key(user_message, mode, ctx, notes, history_text, img_bytes)
    cached = _cache_get(ckey)
    if cached and mode not in ("quiz", "mock_test") and not is_buddy:
        yield cached[0], f"{cached[1]} (Instant)"
        return
    if not API_KEYS:
        raise RuntimeError("NO_API_KEY")

    inst, q_text = select_prompt(user_message, mode, ctx.get("subject", ""))
    lk = ctx.get("level", "btech")
    weak = ", ".join(_ensure_profile(uid, lk).get("weak_topics", []))
    full_prompt = ("" if is_buddy else f"{_format_context_banner(ctx)}{LEVEL_INSTRUCTIONS.get(lk, LEVEL_INSTRUCTIONS['btech'])}\n" + (f"Student Weak Topics: {weak}\n\n" if weak else "")) + f"{notes}{history_text}{'' if is_buddy else _maybe_ast_hint(user_message)}Student Input: {q_text or 'Solve the question shown in the attached image.'}"
    contents = _build_contents(full_prompt, img_bytes, img_mime)
    deadline, last_err, disc = time.monotonic() + REQUEST_DEADLINE_SEC, None, set()

    for attempt in range(3):
        if time.monotonic() >= deadline:
            break
        pairs = _build_candidate_pairs("flash-lite" if is_buddy else preferred_model)
        i = 0
        while i < len(pairs) and time.monotonic() < deadline:
            ki, mn, lbl = pairs[i]
            i += 1
            wl = _cooldown_left(ki, mn, time.monotonic())
            if (attempt == 0 and wl > 0) or (attempt > 0 and wl > 45):
                continue
            yielded, parts = False, []
            try:
                c = _get_client(ki)
                if attempt < 2:
                    try:
                        stream = c.models.generate_content_stream(model=mn, contents=contents, config=_make_config(inst, mn, True, is_buddy))
                    except Exception as ie:
                        if "thinking" in str(ie).lower():
                            stream = c.models.generate_content_stream(model=mn, contents=contents, config=_make_config(inst, mn, False, is_buddy))
                        else:
                            raise
                    line_buf, in_raw = "", False
                    for chunk in stream:
                        txt = getattr(chunk, "text", None) or ""
                        if not txt:
                            continue
                        if is_buddy:
                            yielded = True
                            parts.append(txt)
                            yield txt, lbl
                        else:
                            line_buf += txt
                            while "\n" in line_buf:
                                rl, line_buf = line_buf.split("\n", 1)
                                rl += "\n"
                                st = rl.strip()
                                if not in_raw and _is_raw_fence_start(st):
                                    in_raw, ol = True, rl
                                elif in_raw:
                                    if st.startswith(BT):
                                        in_raw = False
                                    ol = rl
                                else:
                                    ol = _clean_line(rl)
                                yielded = True
                                parts.append(ol)
                                yield ol, lbl
                    if line_buf:
                        ot = line_buf if in_raw else _clean_line(line_buf)
                        yielded = True
                        parts.append(ot)
                        yield ot, lbl
                else:
                    cleaned = clean_math_symbols((getattr(_gen_call(c, mn, contents, inst, is_buddy), "text", None) or "").strip())
                    if cleaned:
                        yielded = True
                        parts.append(cleaned)
                        yield cleaned, lbl
                if yielded:
                    _clear_cooldown(ki, mn)
                    with state_lock:
                        for mi, (m_n, _) in enumerate(MODELS):
                            if m_n == mn:
                                active_model_idx = mi
                                break
                    if not is_buddy and mode not in ("quiz", "mock_test"):
                        _cache_put(ckey, clean_math_symbols("".join(parts).strip()), lbl)
                    return
            except Exception as err:
                last_err = err
                if yielded:
                    return
                kind, cd = _classify_error(err)
                _set_cooldown(ki, mn, kind, cd)
                if kind == "not_found" and ki not in disc:
                    disc.add(ki)
                    for dm, dl in _discover_models(ki):
                        if all(not (p[0] == ki and p[1] == dm) for p in pairs):
                            pairs.append((ki, dm, dl))
        if attempt < 2 and time.monotonic() < deadline - 6:
            time.sleep(0.8 + attempt + random.uniform(0.1, 0.4))
    if cached:
        yield cached[0], f"{cached[1]} (Instant)"
        return
    raise last_err or RuntimeError("503 UNAVAILABLE: All models busy.")


def _normalize_audio_mime(raw_mime, filename=""):
    m, fn = (raw_mime or "").split(";")[0].strip().lower(), (filename or "").lower()
    if m in ("audio/webm", "video/webm") or fn.endswith(".webm"):
        return "audio/webm"
    if m in ("audio/mp4", "audio/m4a", "video/mp4", "audio/x-m4a") or fn.endswith((".mp4", ".m4a")):
        return "audio/mp4"
    if m in ("audio/ogg", "application/ogg") or fn.endswith(".ogg"):
        return "audio/ogg"
    if m in ("audio/wav", "audio/x-wav", "audio/wave") or fn.endswith(".wav"):
        return "audio/wav"
    if m in ("audio/mpeg", "audio/mp3") or fn.endswith(".mp3"):
        return "audio/mp3"
    return "audio/webm"


def _run_async(coro):
    try:
        return asyncio.run(coro)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()


@app.route("/")
def home():
    return send_file(os.path.join(BASE_DIR, "index.html"))


@app.route("/health", methods=["GET"])
def health():
    now = time.monotonic()
    with state_lock:
        active_cd = sum(1 for v in _pair_cooldowns.values() if v > now)
        active_m = MODELS[active_model_idx % len(MODELS)][0]
    return jsonify({
        "status": "ok", "platform": "StudentX", "math_module": "MathGPT",
        "keys_configured": len(API_KEYS), "active_model": active_m,
        "active_cooldowns": active_cd, "cache_entries": len(answer_cache),
        "pdf": get_pdf_status("global"),
    })


@app.route("/curriculum", methods=["GET"])
def get_curriculum():
    st = (request.args.get("stage") or "").strip().lower()
    if st:
        st = "inter" if st == "intermediate" else st
        d = STUDENTX_CURRICULUM["stages"].get(st)
        return (jsonify({"stage": st, "data": d, "common_ai_features": STUDENTX_CURRICULUM["common_ai_features"]}), 200) if d else (jsonify({"error": "Invalid stage"}), 404)
    return jsonify(STUDENTX_CURRICULUM)


@app.route("/tts", methods=["POST"])
def tts_audio():
    body = request.get_json(silent=True) or {}
    text = _clean_for_tts(body.get("text") or "")
    voice = (body.get("voice") or "te-IN-ShrutiNeural").strip()
    rate = (body.get("rate") or "-5%").strip()
    pitch = (body.get("pitch") or "+12Hz").strip()
    if not text:
        return jsonify({"error": "No text"}), 400
    try:
        async def _gen():
            buf = BytesIO()
            async for chunk in edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).stream():
                if chunk["type"] == "audio":
                    buf.write(chunk["data"])
            buf.seek(0)
            return buf
        audio_buf = _run_async(_gen())
        if audio_buf.getbuffer().nbytes == 0:
            return jsonify({"error": "Empty TTS audio"}), 502
        return send_file(audio_buf, mimetype="audio/mpeg")
    except Exception as err:
        return jsonify({"error": str(err)}), 500


@app.route("/voice_buddy", methods=["POST"])
def voice_buddy():
    if not API_KEYS:
        return jsonify({"error": "GEMINI_API_KEY is missing in environment settings."}), 500

    audio_bytes, mime, transcript = b"", "audio/webm", ""
    if request.is_json:
        j = request.get_json(silent=True) or {}
        transcript = (j.get("transcript") or j.get("text") or "").strip()
    else:
        transcript = (request.form.get("transcript") or "").strip()
        if "audio" in request.files:
            f = request.files["audio"]
            audio_bytes = f.read() or b""
            mime = _normalize_audio_mime(request.form.get("mime") or f.mimetype, f.filename)

    if len(audio_bytes) < 100 and not transcript:
        return jsonify({"error": "Mic audio record avvaledhu. Complete ga matladi Send nokku."}), 400

    text_fallback = (
        f"Student spoke: {transcript}\n"
        "Reply as a very sweet, soft-spoken, deeply caring Telugu female friend speaking with warmth and affection (prema ga). "
        "Use 2-3 gentle pure Telugu spoken sentences with natural commas. No math formulas."
    )
    if len(audio_bytes) >= 100:
        audio_prompt = (
            "Listen carefully to the student's ENTIRE voice message. "
            "Return a JSON object with two keys: "
            "'transcript' (accurate transcription/summary of what the student said) and "
            "'reply' (a very sweet, soft, deeply caring, loving Telugu female friend reply in 2-3 pure Telugu spoken sentences with natural pauses/commas, zero math formulas). "
            + (f"Browser hint: '{transcript}'. " if transcript else "")
            + "Output ONLY valid JSON."
        )
        primary_contents = [types.Part.from_bytes(data=audio_bytes, mime_type=mime), audio_prompt]
    else:
        primary_contents = text_fallback

    last_err, disc = None, set()
    pairs = _build_candidate_pairs("flash")
    i = 0
    while i < len(pairs):
        ki, mn, lbl = pairs[i]
        i += 1
        if _cooldown_left(ki, mn, time.monotonic()) > 0:
            continue
        try:
            c = _get_client(ki)
            try:
                resp = _gen_call(c, mn, primary_contents, BUDDY_PROMPT, True)
            except Exception:
                if transcript and isinstance(primary_contents, list):
                    resp = _gen_call(c, mn, text_fallback, BUDDY_PROMPT, True)
                else:
                    raise
            raw_txt = (getattr(resp, "text", None) or "").strip()
            parsed_tr, parsed_rep = transcript, ""
            if raw_txt:
                cleaned_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt, flags=re.I | re.S).strip()
                try:
                    obj = json.loads(cleaned_json)
                    if isinstance(obj, dict):
                        parsed_tr = (obj.get("transcript") or transcript or "").strip()
                        parsed_rep = (obj.get("reply") or "").strip()
                except Exception:
                    parsed_rep = raw_txt
            reply = _clean_for_tts(parsed_rep)
            if reply:
                _clear_cooldown(ki, mn)
                return jsonify({"reply": reply, "transcript": parsed_tr, "used_model": lbl})
        except Exception as err:
            last_err = err
            kind, cd = _classify_error(err)
            _set_cooldown(ki, mn, kind, cd)
            if kind == "not_found" and ki not in disc:
                disc.add(ki)
                for dm, dl in _discover_models(ki):
                    if all(not (p[0] == ki and p[1] == dm) for p in pairs):
                        pairs.append((ki, dm, dl))

    if transcript:
        for ki, mn, lbl in _build_candidate_pairs("flash-lite")[:2]:
            try:
                resp = _gen_call(_get_client(ki), mn, text_fallback, BUDDY_PROMPT, True)
                reply = _clean_for_tts((getattr(resp, "text", None) or "").strip())
                if reply:
                    return jsonify({"reply": reply, "transcript": transcript, "used_model": lbl})
            except Exception as err:
                last_err = err

    return jsonify({"error": format_friendly_error(last_err or "Voice server busy — retry in 5s.")}), 503


@app.route("/pdf_status", methods=["GET"])
def pdf_status():
    return jsonify(get_pdf_status(_pdf_scope(request.args.get("session_id"), _get_user_id(request.headers.get("Authorization")))))


@app.route("/upload_pdf", methods=["POST"])
def upload_pdf():
    if "file" not in request.files:
        return jsonify({"status": "error", "message": "No PDF file found."}), 400
    f = request.files["file"]
    if not f.filename.lower().endswith(".pdf"):
        return jsonify({"status": "error", "message": "Please upload a valid .pdf file."}), 400
    scope = _pdf_scope(request.form.get("session_id") or request.args.get("session_id"), _get_user_id(request.headers.get("Authorization")))
    try:
        ok, pages, msg = load_pdf_chunks(f.read(), f.filename, scope_key=scope)
        return (jsonify({"status": "success", "filename": f.filename, "pages": pages, "message": msg}), 200) if ok else (jsonify({"status": "error", "message": msg}), 400)
    except Exception as err:
        return jsonify({"status": "error", "message": f"PDF Error: {err}"}), 500


@app.route("/clear_pdf", methods=["POST"])
def clear_pdf():
    d = request.get_json(silent=True) or {}
    clear_pdf_data(_pdf_scope(d.get("session_id") or request.args.get("session_id"), _get_user_id(request.headers.get("Authorization"))))
    return jsonify({"message": "Syllabus PDF removed."})


@app.route("/sessions", methods=["GET"])
def list_sessions():
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"sessions": []})
    with session_lock:
        out = [{"id": s["id"], "title": s["title"], "stage": s.get("stage", "btech"), "subject": s.get("subject", "General")} for s in reversed(list(user_sessions.get(uid, OrderedDict()).values()))]
    return jsonify({"sessions": out})


@app.route("/sessions/search", methods=["GET"])
def search_sessions():
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"sessions": []})
    q = (request.args.get("q") or "").strip().lower()
    with session_lock:
        out = [{"id": s["id"], "title": s["title"], "stage": s.get("stage", "btech"), "subject": s.get("subject", "General")} for s in reversed(list(user_sessions.get(uid, OrderedDict()).values())) if not q or q in s["title"].lower() or q in s.get("subject", "").lower() or any(q in m["message"].lower() for m in s["messages"])]
    return jsonify({"sessions": out})


@app.route("/sessions/<sid>", methods=["GET"])
def get_session(sid):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"messages": []})
    with session_lock:
        sess = user_sessions.get(uid, {}).get(sid)
        return jsonify({"messages": list(sess["messages"]) if sess else []})


@app.route("/sessions/<sid>/export", methods=["GET"])
def export_session(sid):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"error": "Sign in required."}), 401
    with session_lock:
        sess = user_sessions.get(uid, {}).get(sid)
        if not sess or not sess["messages"]:
            return jsonify({"error": "Session empty."}), 404
        lines = [f"StudentX Export - {sess['title']}", "=" * 50, ""] + [f"[{m['role']}]\n{m['message']}\n" for m in sess["messages"]]
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", sid)[:50] or "chat"
    resp = make_response("\n".join(lines))
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="studentx_{safe_id}.txt"'
    return resp


@app.route("/sessions/<sid>", methods=["DELETE"])
def delete_session(sid):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"error": "Sign in required."}), 401
    with session_lock:
        user_sessions.get(uid, {}).pop(sid, None)
    return jsonify({"ok": True})


def _record_activity(uid, ctx):
    prof = _ensure_profile(uid, ctx.get("level", "btech"))
    subj = ctx.get("subject") or "Mathematics"
    with profile_lock:
        prof["solved_count"] += 1
        sc = prof.setdefault("subject_counts", {})
        sc[subj] = sc.get(subj, 0) + 1


@app.route("/chat", methods=["POST"])
def chat():
    if not _check_rate_limit(request.remote_addr or "anon"):
        return jsonify({"reply": "⚠️ Rate limit exceeded.", "used_model": "Busy"}), 429
    d = request.get_json(silent=True) or {}
    msg, mode, pref, sid = (d.get("message") or "").strip(), (d.get("mode") or "solve").strip().lower(), d.get("model", "flash"), d.get("session_id", "default_session")
    img_b, img_m = _parse_image(d.get("image"))
    uid = _get_user_id(request.headers.get("Authorization"))
    ctx = _extract_academic_context(d, uid)
    if not msg and not img_b and mode == "solve":
        return jsonify({"reply": "🎓 Welcome to StudentX! Ask any doubt or upload a photo/PDF.", "used_model": "🚀 Flash-Lite"})
    try:
        reply, used = ask_ai(msg, mode=mode, ctx=ctx, notes=search_notes(msg, _pdf_scope(sid, uid)), history_text=format_history(sid), preferred_model=pref, img_bytes=img_b, img_mime=img_m, uid=uid)
        save_turn(sid, "Student", msg.split("[IDENTITY:", 1)[0].strip() or f"[{mode.upper()}]", uid, ctx["subject"], ctx["stage"])
        save_turn(sid, "Assistant", reply, uid, ctx["subject"], ctx["stage"])
        _record_activity(uid, ctx)
        return jsonify({"reply": reply, "used_model": used})
    except Exception as err:
        return jsonify({"reply": format_friendly_error(err), "used_model": "Busy"}), 500


@app.route("/chat_stream", methods=["POST"])
def chat_stream():
    if not _check_rate_limit(request.remote_addr or "anon"):
        return jsonify({"error": "Rate limit exceeded.", "used_model": "Busy", "done": True}), 429
    d = request.get_json(silent=True) or {}
    msg, mode, pref, sid = (d.get("message") or "").strip(), (d.get("mode") or "solve").strip().lower(), d.get("model", "flash"), d.get("session_id", "default_session")
    img_b, img_m = _parse_image(d.get("image"))
    auth_h = request.headers.get("Authorization")

    def event_stream():
        if not msg and not img_b and mode == "solve":
            yield f"data: {json.dumps({'final': '🎓 Welcome to StudentX! Ask any doubt or upload a photo/PDF.', 'used_model': '🚀 Flash-Lite', 'done': True})}\n\n"
            return
        try:
            uid = _get_user_id(auth_h)
            ctx = _extract_academic_context(d, uid)
            raw_parts, used_lbl = [], "🚀 Flash-Lite"
            for ct, lbl in stream_ai(msg, mode=mode, ctx=ctx, notes=search_notes(msg, _pdf_scope(sid, uid)), history_text=format_history(sid), preferred_model=pref, img_bytes=img_b, img_mime=img_m, uid=uid):
                raw_parts.append(ct)
                used_lbl = lbl
                yield f"data: {json.dumps({'chunk': ct, 'used_model': lbl})}\n\n"
            full = clean_math_symbols("".join(raw_parts).strip())
            save_turn(sid, "Student", msg.split("[IDENTITY:", 1)[0].strip() or f"[{mode.upper()}]", uid, ctx["subject"], ctx["stage"])
            save_turn(sid, "Assistant", full, uid, ctx["subject"], ctx["stage"])
            _record_activity(uid, ctx)
            yield f"data: {json.dumps({'final': full, 'used_model': used_lbl, 'done': True})}\n\n"
        except Exception as err:
            yield f"data: {json.dumps({'error': format_friendly_error(err), 'used_model': 'Busy', 'done': True})}\n\n"

    return Response(stream_with_context(event_stream()), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@app.route("/profile", methods=["GET", "POST"])
def profile_route():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    prof = _ensure_profile(uid)
    if request.method == "GET":
        with profile_lock:
            return jsonify({"user_id": uid, **prof})
    d = request.get_json(silent=True) or {}
    with profile_lock:
        if "stage" in d:
            st = "inter" if str(d["stage"]).lower() == "intermediate" else str(d["stage"]).lower()
            if st in ("school", "inter", "competitive", "btech"):
                prof["stage"] = prof["level"] = st
        if "level" in d and d["level"] in LEVEL_INSTRUCTIONS:
            prof["level"] = d["level"]
        for fld in ("name", "class_or_year", "board_or_university", "stream_or_branch", "semester", "target_exam", "preferred_language"):
            if fld in d:
                prof[fld] = str(d[fld]).strip()[:80]
        if isinstance(d.get("weak_topics"), list):
            prof["weak_topics"] = [str(t).strip() for t in d["weak_topics"] if str(t).strip()][:20]
        if d.get("increment_streak"):
            prof["streak"] += 1
        return jsonify({"user_id": uid, **prof})


@app.route("/notes/generate", methods=["POST"])
def generate_notes():
    uid = _get_user_id(request.headers.get("Authorization"))
    d = request.get_json(silent=True) or {}
    topic = (d.get("topic") or "").strip()
    if not topic:
        return jsonify({"error": "topic is required"}), 400
    mode = d.get("kind", "notes") if d.get("kind") in ("notes", "cheatsheet", "studyplan", "quiz", "practice", "mock_test") else "notes"
    ctx = _extract_academic_context(d, uid)
    try:
        reply, used = ask_ai(f"Generate {mode} for: {topic}", mode=mode, ctx=ctx, uid=uid)
        return jsonify({"topic": topic, "mode": mode, "content": reply, "used_model": used})
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


@app.route("/mock/generate", methods=["POST"])
def generate_mock_test():
    uid = _get_user_id(request.headers.get("Authorization"))
    d = request.get_json(silent=True) or {}
    ctx = _extract_academic_context(d, uid)
    nq = max(3, min(20, int(d.get("num_questions", 5))))
    topic = (d.get("topic") or ctx["subject"] or "Full Syllabus").strip()
    try:
        reply, used = ask_ai(f"Generate a {nq}-question Mock Test on {topic} ({ctx['subject'] or 'General'}) with marks and difficulty tags.", mode="mock_test", ctx=ctx, uid=uid)
        return jsonify({"topic": topic, "num_questions": nq, "content": reply, "used_model": used})
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


@app.route("/planner", methods=["GET", "POST"])
def planner_route():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    if request.method == "GET":
        return jsonify({"plans": list(study_plans.get(uid, []))})
    d = request.get_json(silent=True) or {}
    topic, days = (d.get("topic") or "").strip(), max(1, min(60, int(d.get("days", 3))))
    if not topic:
        return jsonify({"error": "topic is required"}), 400
    ctx = _extract_academic_context(d, uid)
    try:
        plan_text, _ = ask_ai(f"Create a {days}-day study & revision plan for: {topic}", mode="studyplan", ctx=ctx, uid=uid)
        entry = {"topic": topic, "subject": ctx["subject"] or "General", "days": days, "plan": plan_text}
        study_plans.setdefault(uid, []).append(entry)
        return jsonify(entry), 201
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


@app.route("/mock/submit", methods=["POST"])
def submit_mock():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    d = request.get_json(silent=True) or {}
    topic, subj = (d.get("topic") or "general").strip(), (d.get("subject") or "General").strip()
    score, total = float(d.get("score", 0)), max(1.0, float(d.get("total", 1)))
    pct = round((score / total) * 100.0, 2)
    rec = {"subject": subj, "topic": topic, "score": score, "total": total, "percent": pct}
    mock_attempts.setdefault(uid, []).append(rec)
    if pct < 60.0:
        prof = _ensure_profile(uid)
        with profile_lock:
            if topic not in prof["weak_topics"]:
                prof["weak_topics"].append(topic)
    return jsonify({"attempt": rec, "adaptive_next": "review" if pct < 60.0 else "advance"})


@app.route("/analytics", methods=["GET"])
def analytics():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    attempts = list(mock_attempts.get(uid, []))
    avg = round(sum(a["percent"] for a in attempts) / len(attempts), 2) if attempts else 0.0
    prof = _ensure_profile(uid)
    with profile_lock:
        return jsonify({
            "attempts": len(attempts), "average_percent": avg,
            "weak_topics": list(prof.get("weak_topics", [])),
            "solved_count": prof.get("solved_count", 0), "streak": prof.get("streak", 0),
            "subject_breakdown": dict(prof.get("subject_counts", {})),
        })


@app.route("/liveboard/<room_id>", methods=["GET", "POST"])
def liveboard_route(room_id):
    if request.method == "GET":
        return jsonify(liveboard_states.get(room_id, {"room_id": room_id, "strokes": [], "equation": ""}))
    d = request.get_json(silent=True) or {}
    state = {"room_id": room_id, "strokes": d.get("strokes", []), "equation": d.get("equation", "")}
    liveboard_states[room_id] = state
    return jsonify(state)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
