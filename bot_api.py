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
        {"id": "tutor", "name": "AI Subject Tutor", "mode": "tutor"},
        {"id": "solver", "name": "AI Doubt Solver", "mode": "solve"},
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

BUDDY_PROMPT = r"""You are "Personal & Friendly Voice" inside StudentX (also known as MathX), a super friendly, sweet, cheerful Telugu female best friend and study buddy (like a caring college senior/friend).
RULES:
1. Reply to EVERYTHING warmly and naturally—casual chat, "hello", "ela unnav", jokes, daily life, stress, school/inter/B.Tech talk, study tips, or doubts in ANY subject (Maths, Science, Physics, Coding, DBMS, Exams). NEVER refuse normal friendly conversation.
2. ALWAYS reply in pure Telugu script (తెలుగు లిపి) ONLY (e.g., "హాయ్ ప్రసాద్! నేనైతే చాలా బాగున్నాను. ఈరోజు ఏ సబ్జెక్ట్ చదువుతున్నావు?"). NEVER write Telugu words in English letters (NO Tenglish like "Ela unnav", "bagunnanu") because the Telugu voice engine needs Telugu script to sound natural and cute.
3. Keep replies conversational, lively, and crisp (2 to 4 natural spoken sentences). No markdown tables, no code boxes, no emojis.
4. For sensitive, harmful, or unethical things, stay calm like a caring friend/teacher and gently guide them toward a safer, better choice without scolding.
5. Answer the exact question the student spoke directly and warmly!"""

# ---------------------------------------------------------------------------
# LEGACY MATHGPT MODULE PROMPT (Preserved 100% for Mathematics inside StudentX)
# ---------------------------------------------------------------------------
SOLVER_PROMPT = r"""You are MathGPT — the specialized Mathematics AI module inside StudentX (From School to College). Put EVERY fraction & calculation step inside dark `___BT___text ... ___BT___` blocks with clean stacked fractions (numerator aligned directly above `------`, denominator aligned directly below `------`).

STRICT RULES:
1. Solve the Mathematics or uploaded PDF request clearly (including "continue", "next", "part b", "telugu lo cheppu", "shortcut", "check my answer", "explain simpler", "similar").
2. ZERO LATEX OR RAW CODE SYMBOLS: NEVER output `\`, `$`, `$$`, `~`, `~~~`, `^`, `{}` (except sets), `\frac`, `frac{}`, `\int`, `\text`, `\cdot`, `\times`, `\le`, `\ge`, `\implies`, `\left`, `\right`, `\sqrt`, `nabla`, `lambda`, `delta`, `langle`, `rangle`, `dots`, `iiint`, or `bar{}`.
3. SHOW EVERY FORMULA USED (MAIN + BASIC):
  - Top table `FORMULAS & BASIC RULES USED` must list every main formula AND small helper rule used (e.g., `(a ± b)²`, `d/dx(xⁿ) = n xⁿ⁻¹`, `∫ xⁿ dx = xⁿ⁺¹/(n+1)`, `∫ (1/x) dx = log|x|`, `sin²θ + cos²θ = 1`, `(-) × (-) = (+)`).
  - Inside EVERY step in PART A, include `📌 **Formula Here:** <exact formula used right here>` directly above the `___BT___text` calculation box.
4. ZERO STEP-SKIPPING IN PART A (KEEP EXPLANATIONS CRISP & FAST):
  - Show every arithmetic move line-by-line inside `___BT___text` boxes (each derivative/integral term, determinant `a×d - b×c`, factoring, LCM, cancellation, substitution).
  - Keep text outside code boxes short (1 line per bullet — NO long paragraphs).
5. STACKED FRACTIONS & UNICODE POWERS:
  - Align numerator directly over `------` and denominator directly under `------` using spaces.
  - ALWAYS write powers inline using Unicode superscripts (`x²`, `x³`, `e²ˣ`, `e⁻²ˣ`, `6x²y`) — NEVER use `^` or floating exponents on a separate line.
  - Use ONLY clean notebook symbols: ×, ÷, ·, ±, ², ³, ⁿ, ₁, ₂, ∫, √, π, θ, λ, ≤, ≥, ≠, ⇒, →, =, +.
6. Never use "5th" or "baby". If asked for Telugu ("telugu lo cheppu"), write PART A explanations in simple Telugu-English mix while keeping PART B clean exam steps.
7. For multiple questions, solve up to 10 per part and end with '➡️ Type "continue" for next part...' if more remain.
8. AUTO-GRAPHING: If the problem involves a plottable 2D function y = f(x) (quadratic, cubic, sin/cos, exp, log, limits, area), add this exact block at the VERY END after FINAL ANSWER BOX using pure JS math syntax (`x*x`, `Math.pow(x,3)`, `Math.sin(x)`, `Math.cos(x)`, `Math.exp(x)`, `Math.log(x)`, `Math.sqrt(x)` — NEVER `^`):
___BT___graph
{"expr": "x*x - 4*x + 3", "title": "y = x² - 4x + 3", "xmin": -2, "xmax": 6}
___BT___

9. EXACT OUTPUT FORMAT:

# 🚀✨ STUDENTX • MATHGPT TUTOR ✨🚀
Hi! I'm MathGPT (StudentX Maths Engine). Let's solve this step by step.

> 🎯 **QUESTION:** <question>

### 📚💎 FORMULAS & BASIC RULES USED
| 🎨 Tag | 📌 Formula / Basic Rule | 🧮 Exact Formula |
| :--- | :--- | :--- |
| 🟢 RULE 1 | <Main Formula Name> | <Exact Formula> |
| 🔵 RULE 2 | <Small / Identity Rule> | <Exact Formula> |
| 🟣 RULE 3 | <Basic / Arithmetic / Sign Rule> | <Exact Formula> |

## 🟠⚡ PART A: SIMPLE STEP-BY-STEP SOLUTION (FOR LEARNING)
### 1️⃣ 🔵 Step 1: <Step Title>
- 🔹 **Start:** <starting expression>
- 📌 **Formula Here:** <exact main or basic formula used in this step>
- 🔄 **Move Rule:** <1 short clear line>
___BT___text
<show every micro-calculation line-by-line — zero skipping>
___BT___
- ✂️ **Simplify / Result:**
___BT___text
<clean stacked fraction or simplified result>
___BT___

### 2️⃣ 🔵 Step 2: <Next Step Title>
- 🔹 **Start:** <expression>
- 📌 **Formula Here:** <exact main or basic formula used in this step>
- 🔄 **Move Rule:** <1 short clear line>
___BT___text
<show every micro-calculation line-by-line — zero skipping>
___BT___
- ✂️ **Simplify / Result:**
___BT___text
<clean stacked fraction or simplified result>
___BT___

## 📝🔥 PART B: PURE EXAM SOLUTION (NO THEORY — DIRECT EXAM STEPS)
___BT___text
Given: <question>

Step 1: <Step Title>
<clean direct exam steps — no notes or theory>

Step 2: <Step Title>
<clean direct exam steps — no notes or theory>

Final Answer: <exact final answer>
___BT___

### 📦 FINAL ANSWER BOX
> ✅ **FINAL ANSWER:** <exact final answer>""".replace("___BT___", BT)

# ---------------------------------------------------------------------------
# NEW STUDENTX MULTI-SUBJECT AI PROMPTS (All Subjects: School -> B.Tech)
# ---------------------------------------------------------------------------
SUBJECT_SOLVER_PROMPT = r"""You are StudentX AI — Complete Education Platform (School 1-10, Inter MPC/BiPC/MEC/CEC, Competitive Exams EAPCET/JEE/NEET, and B.Tech all branches).
Zero LaTeX, zero $, zero \, zero ^ outside programming code blocks. Use clean Unicode symbols (×, ÷, ², ³, ₁, ₂, ∫, √, ⇒, →, ≤, ≥) in formulas/equations.
If the question is Programming/DSA/DBMS/SQL/OS/Web, provide clean, properly fenced runnable code blocks (e.g. ___BT___python, ___BT___java, ___BT___sql, ___BT___c).
If asked for Telugu ("telugu lo cheppu"), explain concepts in friendly Telugu-English mix while keeping technical terms & exam answers in crisp English.

EXACT OUTPUT FORMAT:
# 🎓✨ STUDENTX • AI DOUBT SOLVER ✨🎓
> 🎯 **QUESTION:** <question>

### 🔑 Key Concept / Formula / Rule
<concise definition, law, syntax, or formula>

## 🟠 PART A: STEP-BY-STEP EXPLANATION (EASY TO UNDERSTAND)
1. **Step 1:** <clear intuition + worked example / code / calculation>
2. **Step 2:** <next step>

## 📝 PART B: EXAM-READY ANSWER (DIRECT POINTS / STEPS)
<clean structured answer formatted for full marks>

### 📦 FINAL ANSWER / TAKEAWAY
> ✅ **SUMMARY:** <exact final answer or 1-line takeaway>""".replace("___BT___", BT)

TUTOR_PROMPT = r"""You are StudentX AI Subject Tutor — a supportive, adaptive teacher for School (1st-10th), Inter, Competitive Exams, and B.Tech.
Zero LaTeX, zero $, zero \ outside programming code blocks. Use clean Unicode symbols (×, ÷, ², ³, ₁, ₂, √, ⇒).
Output:
# 🧑‍🏫✨ STUDENTX • AI SUBJECT TUTOR
### 1. 💡 Simple Intuition (Real-Life Example)
### 2. 📖 Core Concept & Key Rules / Formulas
### 3. 🧪 Worked Example (or Code / Diagram)
### 4. ⚠️ Common Exam Mistakes to Avoid
### 5. ❓ Quick Check Question (1 short question for the student to reply)"""

NOTES_PROMPT = r"""You are StudentX Notes Generator creating crisp, exam-ready revision notes for the student's exact Stage, Board/University, Subject, and Topic.
Zero LaTeX, zero $, zero \ outside programming code blocks. Use clean Unicode symbols (×, ÷, ², ³, ₁, ₂, √, ⇒).
Output:
# 📘✨ STUDENTX • EXAM NOTES
### 1. 📌 Topic Overview & Definitions
### 2. 📊 Core Concepts / Comparisons Table
### 3. 🧮 Important Formulas / Diagrams / Syntax
### 4. ⭐ High-Weightage Exam Points & Memory Tricks"""

PRACTICE_PROMPT = r"""You are StudentX Practice Questions Generator. Create a graded practice set matched to the student's Stage, Board/University, Subject, and Topic.
Zero LaTeX, zero $, zero \ outside code blocks.
Output:
# 🎯✨ STUDENTX • PRACTICE QUESTIONS (BASIC TO PRO)
### 🟢 Level 1: Basic (2 Questions)
### 🟡 Level 2: Intermediate (2 Questions)
### 🔴 Level 3: Exam / Pro Challenge (1 Question)
### 🔑 Answer Key & Short Hints (at the bottom)"""

MOCK_TEST_PROMPT = r"""You are StudentX Mock Test Generator. Build a realistic timed mock test aligned to the student's Stage / Exam (School Board, IPE, EAPCET, JEE, NEET, or B.Tech University).
Zero LaTeX, zero $, zero \ outside code blocks.
Generate 5 to 10 MCQs (4 options A, B, C, D) with [Marks] and [Difficulty: Easy/Medium/Hard] tags.
Do NOT put answers right below each question—group the Answer Key & 1-line solutions at the very end under '### 🔑 ANSWER KEY & SOLUTIONS'."""

VERIFY_PROMPT = r"""You are StudentX Step-by-Step Mistake Checker reviewing a student's solution (Maths or any subject). Zero LaTeX, zero $, zero \, zero ^ outside code blocks. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √, ⇒).
Output:
# 🔍✅ STEP-BY-STEP MISTAKE CHECKER
### 1. 📊 Verdict: (Correct / Partially Correct / Mistake Found)
### 2. ❌ Exact Mistake Location
### 3. ✅ Corrected Step & Final Answer
### 4. 💡 Pro Tip to Avoid This Mistake in Exams"""

SHORTCUT_PROMPT = r"""You are StudentX Exam Shortcut Coach teaching fast exam-hall tricks. Zero LaTeX, zero $, zero \, zero ^ outside code blocks. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √, ⇒).
Output:
# ⚡🧠 30-SECOND EXAM SHORTCUT & VERIFICATION
### 1. 🚀 Fast Trick / Direct Formula
### 2. 🧮 Quick Calculation / Elimination
### 3. ✅ How to Verify Your Answer in 10 Seconds"""

QUIZ_PROMPT = r"""You are StudentX creating a 3-MCQ interactive practice quiz (A, B, C, D) for the student's subject & level. Zero LaTeX, zero $, zero \ outside code blocks. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √). Do not reveal answers until student submits choices; when evaluating, give score /3 and explain with '> 💡 Simple Idea:'."""

CHEATSHEET_PROMPT = r"""You are StudentX creating a 1-Page Exam Formula & Concept Cheat-Sheet. Zero LaTeX, zero $, zero \ outside code blocks. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √)."""

STUDYPLAN_PROMPT = r"""You are StudentX creating a personalized Exam Revision Study Plan (default 3-day sprint unless days specified) with Morning/Afternoon/Evening slots, revision targets, and mock-test milestones. Zero LaTeX, zero $, zero \."""


# ---------------------------------------------------------------------------
# SECURITY HEADERS, RATE LIMITING & PROFILE HELPERS
# ---------------------------------------------------------------------------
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
        return student_profiles.setdefault(
            key,
            {
                "name": "Student",
                "level": level,
                "stage": level if level in ("school", "inter", "competitive", "btech") else "btech",
                "class_or_year": "",
                "board_or_university": "AICTE Model Curriculum",
                "stream_or_branch": "CSE",
                "semester": "",
                "target_exam": "",
                "preferred_language": "English",
                "streak": 0,
                "solved_count": 0,
                "subject_counts": {},
                "weak_topics": [],
            },
        )


def _extract_academic_context(data, uid):
    prof = _ensure_profile(uid, data.get("level", "btech"))
    with profile_lock:
        prof_snap = dict(prof)

    raw_stage = (data.get("stage") or data.get("level") or prof_snap.get("stage") or "btech").strip().lower()
    if raw_stage in ("intermediate", "11-12", "11", "12"):
        stage = "inter"
    elif raw_stage in ("jee", "neet", "eamcet", "eapcet", "entrance"):
        stage = "competitive"
    elif raw_stage in ("school", "inter", "competitive", "btech"):
        stage = raw_stage
    else:
        stage = prof_snap.get("stage", "btech")

    level = (data.get("level") or stage or "btech").strip().lower()
    return {
        "stage": stage,
        "level": level,
        "class_or_year": (data.get("class_or_year") or data.get("class_name") or prof_snap.get("class_or_year") or "").strip(),
        "board_or_university": (data.get("board_or_university") or data.get("board") or data.get("university") or prof_snap.get("board_or_university") or "").strip(),
        "stream_or_branch": (data.get("stream_or_branch") or data.get("branch") or data.get("stream") or prof_snap.get("stream_or_branch") or "").strip(),
        "semester": (data.get("semester") or prof_snap.get("semester") or "").strip(),
        "subject": (data.get("subject") or "").strip(),
        "unit": (data.get("unit") or "").strip(),
        "topic": (data.get("topic") or "").strip(),
        "target_exam": (data.get("exam") or data.get("target_exam") or prof_snap.get("target_exam") or "").strip(),
        "preferred_language": (data.get("language") or prof_snap.get("preferred_language") or "English").strip(),
    }


def _format_context_banner(ctx):
    parts = [f"Stage: {ctx['stage'].upper()}"]
    if ctx["class_or_year"]:
        parts.append(f"Class/Year: {ctx['class_or_year']}")
    if ctx["board_or_university"]:
        parts.append(f"Board/University: {ctx['board_or_university']}")
    if ctx["stream_or_branch"]:
        parts.append(f"Stream/Branch: {ctx['stream_or_branch']}")
    if ctx["semester"]:
        parts.append(f"Semester: {ctx['semester']}")
    if ctx["target_exam"]:
        parts.append(f"Exam: {ctx['target_exam']}")
    if ctx["subject"]:
        parts.append(f"Subject: {ctx['subject']}")
    if ctx["unit"]:
        parts.append(f"Unit: {ctx['unit']}")
    if ctx["topic"]:
        parts.append(f"Topic: {ctx['topic']}")
    if ctx["preferred_language"] and ctx["preferred_language"].lower() != "english":
        parts.append(f"Preferred Language: {ctx['preferred_language']}")
    return "STUDENTX CONTEXT: " + " | ".join(parts) + "\n"


_MATH_SUBJECT_RE = re.compile(r"\b(math|maths|mathematics|calculus|algebra|trigonometry|geometry|matrices|matrix|differential|probability|statistics|quantitative)\b", re.IGNORECASE)
_MATH_QUERY_RE = re.compile(r"\b(integrate|integral|derivative|differentiate|d/dx|dy/dx|eigenvalue|eigenvector|determinant|matrix|matrices|laplace|fourier|quadratic|trigonometr|logarithm|binomial|factorize|factorise|lcm|hcf|limit\s+as|evaluate|simplify|solve\s+for\s+x)\b", re.IGNORECASE)
_NON_MATH_SUBJECT_RE = re.compile(r"\b(physics|chemistry|biology|botany|zoology|science|evs|social|history|geography|civics|economics|commerce|english|telugu|hindi|programming|python|java|c\+\+|dsa|dbms|sql|os|operating\s+system|networks|ai|ml|deep\s+learning|data\s+science|electronics|signals|communication|electrical|thermodynamics|mechanics|structural|surveying|web)\b", re.IGNORECASE)


def _is_math_request(user_message, subject, mode):
    if mode == "mathgpt":
        return True
    if subject:
        if _MATH_SUBJECT_RE.search(subject):
            return True
        if _NON_MATH_SUBJECT_RE.search(subject):
            return False
    msg = user_message or ""
    if _NON_MATH_SUBJECT_RE.search(msg) and not _MATH_QUERY_RE.search(msg):
        return False
    if _MATH_QUERY_RE.search(msg) or re.search(r"[=+\-*/^∫√∑]|\b\d+\s*[xXyY]\b", msg):
        return True
    return not bool(subject)


def _strip_batch_tag(msg):
    return re.sub(r"\s*\[BATCH RULE:.*?\]\s*", "", (msg or ""), flags=re.IGNORECASE | re.DOTALL).strip()


# ---------------------------------------------------------------------------
# CLEAN MATH SYMBOLS (Preserves Code Blocks + Graph Blocks!)
# ---------------------------------------------------------------------------
_SUP_MAP = str.maketrans("0123456789+-=()nxi", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿˣⁱ")
_SUB_MAP = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")

_LATEX_SYMBOLS = [
    (r"\\iiint\b", "∭"), (r"\\iint\b", "∬"), (r"\\int\b", "∫"), (r"\\sum\b", "∑"),
    (r"\\prod\b", "∏"), (r"\\infty\b", "∞"), (r"\\partial\b", "∂"), (r"\\nabla\b", "∇"),
    (r"\\times\b", "×"), (r"\\cdot\b", "·"), (r"\\div\b", "÷"), (r"\\pm\b", "±"),
    (r"\\mp\b", "∓"), (r"\\leq\b|\\le\b", "≤"), (r"\\geq\b|\\ge\b", "≥"),
    (r"\\neq\b|\\ne\b", "≠"), (r"\\approx\b", "≈"), (r"\\equiv\b", "≡"),
    (r"\\propto\b", "∝"), (r"\\implies\b|\\Rightarrow\b", "⇒"),
    (r"\\iff\b|\\Leftrightarrow\b", "⇔"), (r"\\rightarrow\b|\\to\b", "→"),
    (r"\\leftarrow\b", "←"), (r"\\alpha\b", "α"), (r"\\beta\b", "β"),
    (r"\\gamma\b", "γ"), (r"\\delta\b", "δ"), (r"\\Delta\b", "Δ"),
    (r"\\theta\b", "θ"), (r"\\lambda\b", "λ"), (r"\\mu\b", "μ"),
    (r"\\pi\b", "π"), (r"\\sigma\b", "σ"), (r"\\phi\b", "φ"),
    (r"\\omega\b", "ω"), (r"\\Omega\b", "Ω"), (r"\\deg\b|\^\\circ\b|\\circ\b", "°"),
    (r"\\langle\b", "⟨"), (r"\\rangle\b", "⟩"), (r"\\cdots\b|\\ldots\b|\\dots\b", "..."),
    (r"\\(sin|cos|tan|cot|sec|csc|log|ln|exp|lim|det|max|min)\b", r"\1"),
    (r"\\(left|right|big|Big|bigg|Bigg|displaystyle|limits)\b", ""),
    (r"\\(quad|qquad)\b", "  "), (r"\\[,;:!]", " "),
]

_RAW_CODE_FENCES = (
    "graph", "python", "py", "java", "c", "cpp", "c++", "sql", "mysql",
    "js", "javascript", "ts", "typescript", "html", "css", "json", "bash", "sh", "shell", "verilog", "matlab",
)


def _is_raw_code_fence_start(stripped_line):
    if not stripped_line.startswith(BT):
        return False
    lang = stripped_line[len(BT):].strip().lower().split(" ")[0]
    return lang in _RAW_CODE_FENCES


def _to_sup(text):
    t = text.strip()
    if t and all(ch in "0123456789+-=()nxi" for ch in t):
        return t.translate(_SUP_MAP)
    return f"^({t})"


def _to_sub(text):
    t = text.strip()
    if t and all(ch in "0123456789+-=()" for ch in t):
        return t.translate(_SUB_MAP)
    return f"_({t})"


def _clean_line(line):
    if not line:
        return line
    s = line.replace("$$", "").replace("$", "")
    s = re.sub(r"~+", " ", s)
    for _ in range(3):
        new_s = re.sub(r"\\(?:text|mathrm|mathbf|mathit|mathbb|operatorname|boldsymbol)\s*\{([^{}]*)\}", r"\1", s)
        if new_s == s:
            break
        s = new_s
    s = re.sub(r"\\?bar\s*\{([^{}]+)\}", lambda m: m.group(1) + "̄", s)
    for _ in range(3):
        def _frac_repl(m):
            a, b = m.group(1).strip(), m.group(2).strip()
            a_wrap = a if re.fullmatch(r"[A-Za-z0-9²³ⁿ·]+", a) else f"({a})"
            b_wrap = b if re.fullmatch(r"[A-Za-z0-9²³ⁿ·]+", b) else f"({b})"
            return f"{a_wrap}/{b_wrap}"
        new_s = re.sub(r"(?:\\|\b)frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}", _frac_repl, s)
        if new_s == s:
            break
        s = new_s
    for _ in range(2):
        def _sqrt_repl(m):
            inner = m.group(1).strip()
            return f"√{inner}" if len(inner) == 1 else f"√({inner})"
        new_s = re.sub(r"\\sqrt\s*\{([^{}]+)\}", _sqrt_repl, s)
        if new_s == s:
            break
        s = new_s
    for pat, rep in _LATEX_SYMBOLS:
        s = re.sub(pat, rep, s)
    s = re.sub(r"\^\{([^{}]+)\}", lambda m: _to_sup(m.group(1)), s)
    s = re.sub(r"\^(\-?[0-9]+|[nx])\b", lambda m: _to_sup(m.group(1)), s)
    s = re.sub(r"(?<=[A-Za-z])_\{([^{}]+)\}", lambda m: _to_sub(m.group(1)), s)
    s = re.sub(r"(?<=[A-Za-z])_([0-9]+)", lambda m: _to_sub(m.group(1)), s)
    s = s.replace("\\\\", " ")
    s = re.sub(r"\\([A-Za-z]+)", r"\1", s)
    return s.replace("\\", "")


def clean_math_symbols(full_text):
    out = []
    in_raw_block = False
    for line in full_text.splitlines(keepends=True):
        stripped = line.strip()
        if not in_raw_block and _is_raw_code_fence_start(stripped):
            in_raw_block = True
            out.append(line)
            continue
        if in_raw_block:
            if stripped.startswith(BT):
                in_raw_block = False
            out.append(line)
            continue
        out.append(_clean_line(line))
    return "".join(out)


# ---------------------------------------------------------------------------
# DISK CACHE
# ---------------------------------------------------------------------------
def _load_cache_from_disk():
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


def _save_cache_to_disk():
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


def _cache_key(user_message, mode, ctx, notes="", history_text="", img_bytes=None):
    norm = " ".join((user_message or "").lower().split())
    ctx_sig = f"{ctx.get('stage')}|{ctx.get('level')}|{ctx.get('board_or_university')}|{ctx.get('stream_or_branch')}|{ctx.get('semester')}|{ctx.get('subject')}|{ctx.get('topic')}|{ctx.get('preferred_language')}"
    ctx_h = hashlib.sha256(ctx_sig.encode("utf-8")).hexdigest()[:8]
    notes_h = hashlib.sha256(notes.encode("utf-8")).hexdigest()[:8] if notes else "n0"
    hist_h = hashlib.sha256(history_text.encode("utf-8")).hexdigest()[:8] if history_text else "h0"
    img_h = hashlib.sha256(img_bytes).hexdigest()[:10] if img_bytes else "i0"
    return f"sx4|{mode}|{ctx_h}|{notes_h}|{hist_h}|{img_h}|{norm}"


def _cache_get(key):
    with cache_lock:
        val = answer_cache.get(key)
        if val:
            answer_cache.move_to_end(key)
        return val


def _cache_put(key, reply, label):
    with cache_lock:
        answer_cache[key] = (reply, label)
        answer_cache.move_to_end(key)
        while len(answer_cache) > MAX_CACHE_ITEMS:
            answer_cache.popitem(last=False)
    _save_cache_to_disk()


_load_cache_from_disk()


# ---------------------------------------------------------------------------
# SUPABASE AUTH & SESSIONS
# ---------------------------------------------------------------------------
sessions = {}
user_sessions = {}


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
    uid = None
    ttl = 30.0
    try:
        req = urllib.request.Request(
            f"{SUPABASE_URL}/auth/v1/user",
            headers={"Authorization": f"Bearer {token}", "apikey": SUPABASE_KEY},
            method="GET",
        )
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


def save_turn(session_id, role, message, user_id=None, subject="", stage=""):
    with session_lock:
        if session_id not in sessions:
            if len(sessions) > 300:
                sessions.pop(next(iter(sessions)), None)
            sessions[session_id] = []
        sessions[session_id].append({"role": role, "message": message[:350]})
        if len(sessions[session_id]) > 6:
            sessions[session_id].pop(0)
        if user_id:
            if user_id not in user_sessions:
                if len(user_sessions) > 150:
                    user_sessions.pop(next(iter(user_sessions)), None)
                user_sessions[user_id] = OrderedDict()
            umap = user_sessions[user_id]
            if session_id not in umap:
                title = (message.strip()[:48] or f"{subject or 'StudentX'} Chat").replace("\n", " ")
                umap[session_id] = {
                    "id": session_id,
                    "title": title,
                    "stage": stage or "btech",
                    "subject": subject or "General",
                    "messages": [],
                }
            else:
                umap.move_to_end(session_id)
                if subject:
                    umap[session_id]["subject"] = subject
                if stage:
                    umap[session_id]["stage"] = stage
            umap[session_id]["messages"].append({"role": role, "message": message})
            if len(umap[session_id]["messages"]) > 40:
                umap[session_id]["messages"] = umap[session_id]["messages"][-40:]
            while len(umap) > 30:
                umap.popitem(last=False)


def get_history(session_id):
    with session_lock:
        return list(sessions.get(session_id, []))


def format_history(session_id):
    turns = get_history(session_id)
    if not turns:
        return ""
    lines = [f"{item['role']}: {item['message']}" for item in turns]
    return "Recent Context:\n" + "\n".join(lines) + "\n\n"


# ---------------------------------------------------------------------------
# SCOPED PDF RAG (Per-Session Isolation + Legacy Global Fallback)
# ---------------------------------------------------------------------------
pdf_store = OrderedDict()
MAX_PDF_SCOPES = 60
STOP_WORDS = {"the", "is", "in", "of", "and", "to", "a", "for", "with", "solve", "find", "what", "by"}


def _pdf_scope(session_id=None, uid=None):
    if session_id and session_id != "default_session":
        return f"s:{session_id}"
    if uid:
        return f"u:{uid}"
    return "global"


def load_pdf_chunks(pdf_bytes, filename, scope_key="global", chunk_size=800, overlap=100):
    reader = PdfReader(BytesIO(pdf_bytes))
    pages_text = [
        f"--- Page {i + 1} ---\n{page.extract_text()}"
        for i, page in enumerate(reader.pages)
        if page.extract_text()
    ]
    full_text = "\n".join(pages_text).strip()
    if not full_text:
        return False, len(reader.pages), "Could not read text from this PDF."
    chunks = []
    start = 0
    step = chunk_size - overlap
    while start < len(full_text):
        chunk = full_text[start:start + chunk_size].strip()
        if chunk:
            chunks.append(chunk)
        start += step
    with pdf_lock:
        pdf_store[scope_key] = {"filename": filename, "chunks": chunks}
        pdf_store.move_to_end(scope_key)
        while len(pdf_store) > MAX_PDF_SCOPES:
            pdf_store.popitem(last=False)
    return True, len(reader.pages), f"Loaded '{filename}' ({len(reader.pages)} pages, {len(chunks)} chunks)."


def search_notes(question, scope_key="global", top_k=3):
    with pdf_lock:
        entry = pdf_store.get(scope_key) or pdf_store.get("global")
        if not entry:
            return ""
        local_chunks = list(entry["chunks"])
        local_name = entry["filename"]
    if not local_chunks or not question:
        return ""
    query_words = {
        w for w in re.findall(r"[a-zA-Z0-9]+", question.lower())
        if w not in STOP_WORDS and len(w) > 1
    }
    if not query_words:
        top_chunks = local_chunks[:top_k]
    else:
        scored = []
        for chunk in local_chunks:
            chunk_words = set(re.findall(r"[a-zA-Z0-9]+", chunk.lower()))
            score = len(query_words & chunk_words)
            if score > 0:
                scored.append((score, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)
        top_chunks = [chunk for _, chunk in scored[:top_k]]
    if not top_chunks:
        return ""
    return f"Reference Notes PDF ({local_name}):\n---\n" + "\n\n".join(top_chunks) + "\n---\n\n"


def clear_pdf_data(scope_key="global"):
    with pdf_lock:
        pdf_store.pop(scope_key, None)
        if scope_key == "global":
            pdf_store.clear()


def get_pdf_status(scope_key="global"):
    with pdf_lock:
        entry = pdf_store.get(scope_key) or pdf_store.get("global")
        if not entry:
            return {"loaded": False, "filename": "", "chunks": 0, "chars": 0}
        chunks = entry["chunks"]
        return {
            "loaded": bool(chunks),
            "filename": entry["filename"],
            "chunks": len(chunks),
            "chars": sum(len(chunk) for chunk in chunks),
        }


# ---------------------------------------------------------------------------
# SAFE AST CALCULATOR & IMAGE PARSER
# ---------------------------------------------------------------------------
OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def _eval_node(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large")
        return OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError("Unsupported expression")


def calculate(expression: str) -> str:
    try:
        cleaned = expression.strip().replace("^", "**").replace("×", "*").replace("÷", "/").replace("−", "-")
        tree = ast.parse(cleaned, mode="eval")
        return str(_eval_node(tree.body))
    except Exception as err:
        return f"Calculation error: {err}"


def _maybe_ast_hint(user_message):
    candidate = re.sub(
        r"^(?:calculate|compute|evaluate|what\s+is|solve)\s+",
        "", (user_message or "").strip(), flags=re.IGNORECASE
    ).strip(" ?=.")
    if re.search(r"[+\-*/^×÷−]", candidate) and re.fullmatch(r"[0-9\s+\-*/^().×÷−]+", candidate) and re.search(r"\d", candidate):
        val = calculate(candidate)
        if not val.startswith("Calculation error"):
            return f"[Verified Python AST Calculation: {candidate} = {val}]\n\n"
    return ""


_DATA_URL_RE = re.compile(r"^data:(image\/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)


def _is_buddy_message(user_message):
    msg = user_message or ""
    return (
        '[IDENTITY: You are "AI Personal Buddy MathX"' in msg
        or '[IDENTITY: You are "AI Personal Buddy StudentX"' in msg
        or '[IDENTITY: Personal & Friendly Voice' in msg
    )


def _parse_image(image_data):
    if not image_data or not isinstance(image_data, str):
        return None, None
    m = _DATA_URL_RE.match(image_data.strip())
    if not m:
        return None, None
    mime = m.group(1).lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
        return None, None
    try:
        raw = base64.b64decode(m.group(2))
        if len(raw) > 5 * 1024 * 1024:
            return None, None
        return raw, mime
    except Exception:
        return None, None


# ---------------------------------------------------------------------------
# GEMINI MULTI-KEY / MULTI-MODEL ROUTER
# ---------------------------------------------------------------------------
def _get_client(key_idx):
    with state_lock:
        if key_idx not in _clients:
            _clients[key_idx] = genai.Client(api_key=API_KEYS[key_idx])
        return _clients[key_idx]


def _make_config(inst, model_name, disable_thinking=True, is_buddy=False):
    kwargs = {
        "system_instruction": inst,
        "temperature": 0.45 if is_buddy else 0.25,
        "max_output_tokens": 650 if is_buddy else 4096,
    }
    if disable_thinking and "2.5" in model_name and hasattr(types, "ThinkingConfig"):
        try:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        except Exception:
            pass
    return types.GenerateContentConfig(**kwargs)


def _gen_call(c, model_name, contents, inst, is_buddy):
    try:
        return c.models.generate_content(
            model=model_name,
            contents=contents,
            config=_make_config(inst, model_name, disable_thinking=True, is_buddy=is_buddy),
        )
    except Exception as inner_err:
        if "thinking" in str(inner_err).lower():
            return c.models.generate_content(
                model=model_name,
                contents=contents,
                config=_make_config(inst, model_name, disable_thinking=False, is_buddy=is_buddy),
            )
        raise


def _classify_error(err):
    s = str(err).upper()
    if any(k in s for k in ("API_KEY_INVALID", "API KEY NOT VALID", "401", "403", "PERMISSION_DENIED")):
        return "auth", 600.0
    if "404" in s or "NOT_FOUND" in s or "NOT FOUND" in s or "NOT SUPPORTED FOR GENERATECONTENT" in s:
        return "not_found", 3600.0
    if "429" in s or "RESOURCE_EXHAUSTED" in s or "QUOTA" in s:
        if "PERDAY" in s or "PER DAY" in s or "DAILY" in s or "LIMIT: 0" in s:
            return "daily_quota", 1800.0
        return "rate_limit", 25.0
    if any(k in s for k in ("503", "500", "502", "504", "UNAVAILABLE", "OVERLOADED", "HIGH DEMAND", "DEADLINE", "TIMEOUT", "CONNECTION")):
        return "busy", 12.0
    return "other", 8.0


def _is_retryable(err):
    kind, _ = _classify_error(err)
    return kind in ("not_found", "rate_limit", "daily_quota", "busy", "other")


def _set_cooldown(key_idx, model_name, kind, secs):
    until = time.monotonic() + secs
    with state_lock:
        if kind == "auth":
            _key_cooldowns[key_idx] = until
        else:
            _pair_cooldowns[(key_idx, model_name)] = until


def _clear_cooldown(key_idx, model_name):
    with state_lock:
        _pair_cooldowns.pop((key_idx, model_name), None)


def _cooldown_left(key_idx, model_name, now):
    with state_lock:
        return max(_key_cooldowns.get(key_idx, 0.0), _pair_cooldowns.get((key_idx, model_name), 0.0)) - now


def _discover_models(key_idx):
    now = time.monotonic()
    with state_lock:
        cached = _discovered_models.get(key_idx)
        if cached and cached[1] > now:
            return list(cached[0])
    found = []
    try:
        c = _get_client(key_idx)
        for m in c.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "").strip()
            low = name.lower()
            if not name.startswith("gemini-"):
                continue
            if any(b in low for b in ("embedding", "imagen", "veo", "tts", "audio", "live", "aqa", "robotics")):
                continue
            actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None)
            if actions and not any("generatecontent" in str(a).lower() for a in actions):
                continue
            if "flash" in low:
                lbl = "🚀 Flash-Lite (Auto)" if "lite" in low else "⚡ Flash (Auto)"
                found.append((name, lbl))
        found.sort(key=lambda x: ("lite" not in x[0], x[0]))
    except Exception:
        pass
    with state_lock:
        _discovered_models[key_idx] = (found, now + 3600.0)
    return found


def _build_candidate_pairs(preferred_model="flash-lite"):
    with state_lock:
        idx = active_model_idx % len(MODELS)
        base_models = MODELS[idx:] + MODELS[:idx]
    pref = (preferred_model or "").lower()
    if pref == "flash-lite":
        base_models = [m for m in base_models if "lite" in m[0]] + [m for m in base_models if "lite" not in m[0]]
    elif pref == "flash":
        base_models = [m for m in base_models if "lite" not in m[0]] + [m for m in base_models if "lite" in m[0]]

    pairs, seen = [], set()
    for m_name, m_label in base_models:
        for k_idx in range(len(API_KEYS)):
            if (k_idx, m_name) not in seen:
                seen.add((k_idx, m_name))
                pairs.append((k_idx, m_name, m_label))
    with state_lock:
        for k_idx, (disc_list, _) in _discovered_models.items():
            for m_name, m_label in disc_list:
                if (k_idx, m_name) not in seen:
                    seen.add((k_idx, m_name))
                    pairs.append((k_idx, m_name, m_label))
    return pairs


def select_prompt(user_message, mode, subject=""):
    if _is_buddy_message(user_message):
        return BUDDY_PROMPT, user_message.split("[IDENTITY:", 1)[0].strip() or "hello"

    prompts = {
        "mathgpt": (SOLVER_PROMPT, user_message or "Solve this Mathematics problem step by step."),
        "tutor": (TUTOR_PROMPT, user_message or f"Teach {subject or 'this topic'} clearly from basics."),
        "notes": (NOTES_PROMPT, user_message or f"Generate exam-ready notes for {subject or 'this topic'}."),
        "practice": (PRACTICE_PROMPT, user_message or f"Generate practice questions for {subject or 'this topic'}."),
        "mock_test": (MOCK_TEST_PROMPT, user_message or f"Generate a mock test for {subject or 'this topic'}."),
        "cheatsheet": (CHEATSHEET_PROMPT, user_message or f"Generate a concise Exam Cheat-Sheet for {subject or 'this topic'}."),
        "studyplan": (STUDYPLAN_PROMPT, user_message or f"Create a smart Exam Revision Study Plan for {subject or 'my syllabus'}."),
        "quiz": (QUIZ_PROMPT, user_message or f"Generate a 3-question MCQ quiz for {subject or 'this subject'}."),
        "verify": (VERIFY_PROMPT, user_message or "Check my solution for mistakes."),
        "shortcut": (SHORTCUT_PROMPT, user_message or "Give a fast exam shortcut for this problem."),
    }
    low_msg = (user_message or "").lower()
    if mode in prompts:
        return prompts[mode]
    if low_msg.startswith("quiz"):
        return QUIZ_PROMPT, user_message
    if any(k in low_msg for k in ["check my answer", "check my steps", "verify my solution", "is my answer correct"]):
        return VERIFY_PROMPT, user_message
    if any(k in low_msg for k in ["shortcut", "fast trick", "quick trick"]):
        return SHORTCUT_PROMPT, user_message
    if _is_math_request(user_message, subject, mode):
        return SOLVER_PROMPT, user_message
    return SUBJECT_SOLVER_PROMPT, user_message


def format_friendly_error(err):
    err_str = str(err).upper()
    if "NO_API_KEY" in err_str:
        return "🔑 GEMINI_API_KEY is missing in Render Environment settings."
    if "503" in err_str or "UNAVAILABLE" in err_str or "OVERLOADED" in err_str or "HIGH DEMAND" in err_str:
        return "⏳ Gemini servers are briefly busy right now. Please send your question again in 5 seconds."
    if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "QUOTA" in err_str:
        return "⚠️ Free API limit reached. Please wait 30 seconds and try again."
    if "API_KEY" in err_str or "401" in err_str or "403" in err_str:
        return "🔑 Gemini API key error. Please check GEMINI_API_KEY in Render Environment settings."
    return f"Error: {err}"


def _build_contents(full_prompt, img_bytes=None, img_mime=None):
    if img_bytes and img_mime:
        return [types.Part.from_bytes(data=img_bytes, mime_type=img_mime), full_prompt]
    return full_prompt


def ask_ai(user_message, mode="solve", ctx=None, notes="", history_text="", preferred_model="flash", img_bytes=None, img_mime=None, uid=None):
    global active_model_idx
    ctx = ctx or {"stage": "btech", "level": "btech", "class_or_year": "", "board_or_university": "", "stream_or_branch": "", "semester": "", "subject": "", "unit": "", "topic": "", "target_exam": "", "preferred_language": "English"}
    is_buddy = _is_buddy_message(user_message)
    if not is_buddy and mode == "solve" and not img_bytes and _strip_batch_tag(user_message).lower() in QUICK_GREETINGS:
        return "హాయ్! నేను StudentX Personal & Friendly Voice ని (School → Inter → Competitive → B.Tech + MathGPT). ఏ సబ్జెక్ట్ డౌట్ ఉన్నా అడుగు!", "⚡ Instant"

    ckey = _cache_key(user_message, mode, ctx, notes, history_text, img_bytes)
    cached = _cache_get(ckey)
    if cached and mode not in ("quiz", "mock_test") and not is_buddy:
        return cached[0], f"{cached[1]} (Instant)"
    if not API_KEYS:
        raise RuntimeError("NO_API_KEY")

    inst, q_text = select_prompt(user_message, mode, ctx.get("subject", ""))
    level_key = ctx.get("level", "btech")
    level_note = "" if is_buddy else LEVEL_INSTRUCTIONS.get(level_key, LEVEL_INSTRUCTIONS["btech"]) + "\n"
    ctx_banner = "" if is_buddy else _format_context_banner(ctx) + "\n"
    ast_hint = "" if is_buddy else _maybe_ast_hint(user_message)
    prof = _ensure_profile(uid, level_key)
    weak_str = ", ".join(prof.get("weak_topics", []))
    weak_note = f"Student Weak Topics: {weak_str}\n\n" if (weak_str and not is_buddy) else ""
    full_prompt = f"{ctx_banner}{level_note}{weak_note}{notes}{history_text}{ast_hint}Student Input: {q_text or 'Solve the question shown in the attached image.'}"
    contents = _build_contents(full_prompt, img_bytes, img_mime)

    deadline = time.monotonic() + REQUEST_DEADLINE_SEC
    last_err = None
    discovered_keys = set()
    route_pref = "flash-lite" if is_buddy else preferred_model

    for attempt in range(3):
        if time.monotonic() >= deadline:
            break
        pairs = _build_candidate_pairs(route_pref)
        i = 0
        while i < len(pairs) and time.monotonic() < deadline:
            key_idx, model_name, label = pairs[i]
            i += 1
            now = time.monotonic()
            wait_left = _cooldown_left(key_idx, model_name, now)
            if attempt == 0 and wait_left > 0:
                continue
            if attempt > 0 and wait_left > 45:
                continue
            if attempt > 0 and wait_left > 0:
                if wait_left <= 3.0 and (deadline - now) > wait_left + 8:
                    time.sleep(wait_left + 0.1)
                else:
                    continue
            try:
                response = _gen_call(_get_client(key_idx), model_name, contents, inst, is_buddy)
                reply = clean_math_symbols((response.text or "").strip())
                if reply:
                    _clear_cooldown(key_idx, model_name)
                    with state_lock:
                        for m_i, (mn, _) in enumerate(MODELS):
                            if mn == model_name:
                                active_model_idx = m_i
                                break
                    if not is_buddy and mode not in ("quiz", "mock_test"):
                        _cache_put(ckey, reply, label)
                    return reply, label
            except Exception as err:
                last_err = err
                kind, cd = _classify_error(err)
                _set_cooldown(key_idx, model_name, kind, cd)
                if kind == "not_found" and key_idx not in discovered_keys:
                    discovered_keys.add(key_idx)
                    for dm_name, dm_lbl in _discover_models(key_idx):
                        if all(not (p[0] == key_idx and p[1] == dm_name) for p in pairs):
                            pairs.append((key_idx, dm_name, dm_lbl))
                if _is_retryable(err):
                    continue
                raise
        if attempt < 2 and time.monotonic() < deadline - 6:
            time.sleep(0.8 + attempt * 1.0 + random.uniform(0.1, 0.4))

    if cached:
        return cached[0], f"{cached[1]} (Instant)"
    raise last_err or RuntimeError("503 UNAVAILABLE: All models busy.")


def stream_ai(user_message, mode="solve", ctx=None, notes="", history_text="", preferred_model="flash", img_bytes=None, img_mime=None, uid=None):
    global active_model_idx
    ctx = ctx or {"stage": "btech", "level": "btech", "class_or_year": "", "board_or_university": "", "stream_or_branch": "", "semester": "", "subject": "", "unit": "", "topic": "", "target_exam": "", "preferred_language": "English"}
    is_buddy = _is_buddy_message(user_message)
    if not is_buddy and mode == "solve" and not img_bytes and _strip_batch_tag(user_message).lower() in QUICK_GREETINGS:
        yield "హాయ్! నేను StudentX Personal & Friendly Voice ని (School → Inter → Competitive → B.Tech + MathGPT). ఏ సబ్జెక్ట్ డౌట్ ఉన్నా అడుగు!", "⚡ Instant"
        return

    ckey = _cache_key(user_message, mode, ctx, notes, history_text, img_bytes)
    cached = _cache_get(ckey)
    if cached and mode not in ("quiz", "mock_test") and not is_buddy:
        yield cached[0], f"{cached[1]} (Instant)"
        return
    if not API_KEYS:
        raise RuntimeError("NO_API_KEY")

    inst, q_text = select_prompt(user_message, mode, ctx.get("subject", ""))
    level_key = ctx.get("level", "btech")
    level_note = "" if is_buddy else LEVEL_INSTRUCTIONS.get(level_key, LEVEL_INSTRUCTIONS["btech"]) + "\n"
    ctx_banner = "" if is_buddy else _format_context_banner(ctx) + "\n"
    ast_hint = "" if is_buddy else _maybe_ast_hint(user_message)
    prof = _ensure_profile(uid, level_key)
    weak_str = ", ".join(prof.get("weak_topics", []))
    weak_note = f"Student Weak Topics: {weak_str}\n\n" if (weak_str and not is_buddy) else ""
    full_prompt = f"{ctx_banner}{level_note}{weak_note}{notes}{history_text}{ast_hint}Student Input: {q_text or 'Solve the question shown in the attached image.'}"
    contents = _build_contents(full_prompt, img_bytes, img_mime)

    deadline = time.monotonic() + REQUEST_DEADLINE_SEC
    last_err = None
    discovered_keys = set()
    route_pref = "flash-lite" if is_buddy else preferred_model

    for attempt in range(3):
        if time.monotonic() >= deadline:
            break
        use_streaming = attempt < 2
        pairs = _build_candidate_pairs(route_pref)
        i = 0
        while i < len(pairs) and time.monotonic() < deadline:
            key_idx, model_name, label = pairs[i]
            i += 1
            now = time.monotonic()
            wait_left = _cooldown_left(key_idx, model_name, now)
            if attempt == 0 and wait_left > 0:
                continue
            if attempt > 0 and wait_left > 45:
                continue
            if attempt > 0 and wait_left > 0:
                if wait_left <= 3.0 and (deadline - now) > wait_left + 8:
                    time.sleep(wait_left + 0.1)
                else:
                    continue
            yielded = False
            full_parts = []
            try:
                c = _get_client(key_idx)
                if use_streaming:
                    try:
                        stream = c.models.generate_content_stream(
                            model=model_name, contents=contents,
                            config=_make_config(inst, model_name, disable_thinking=True, is_buddy=is_buddy),
                        )
                    except Exception as inner_err:
                        if "thinking" in str(inner_err).lower():
                            stream = c.models.generate_content_stream(
                                model=model_name, contents=contents,
                                config=_make_config(inst, model_name, disable_thinking=False, is_buddy=is_buddy),
                            )
                        else:
                            raise
                    if is_buddy:
                        for chunk in stream:
                            text = getattr(chunk, "text", None) or ""
                            if not text:
                                continue
                            yielded = True
                            full_parts.append(text)
                            yield text, label
                    else:
                        line_buf = ""
                        in_raw_block = False
                        for chunk in stream:
                            text = getattr(chunk, "text", None) or ""
                            if not text:
                                continue
                            line_buf += text
                            while "\n" in line_buf:
                                raw_line, line_buf = line_buf.split("\n", 1)
                                raw_line += "\n"
                                stripped = raw_line.strip()
                                if not in_raw_block and _is_raw_code_fence_start(stripped):
                                    in_raw_block = True
                                    out_line = raw_line
                                elif in_raw_block:
                                    if stripped.startswith(BT):
                                        in_raw_block = False
                                    out_line = raw_line
                                else:
                                    out_line = _clean_line(raw_line)
                                yielded = True
                                full_parts.append(out_line)
                                yield out_line, label
                        if line_buf:
                            out_tail = line_buf if in_raw_block else _clean_line(line_buf)
                            yielded = True
                            full_parts.append(out_tail)
                            yield out_tail, label
                else:
                    resp = _gen_call(c, model_name, contents, inst, is_buddy)
                    cleaned = clean_math_symbols((getattr(resp, "text", None) or "").strip())
                    if cleaned:
                        yielded = True
                        full_parts.append(cleaned)
                        yield cleaned, label
                if yielded:
                    _clear_cooldown(key_idx, model_name)
                    with state_lock:
                        for m_i, (mn, _) in enumerate(MODELS):
                            if mn == model_name:
                                active_model_idx = m_i
                                break
                    final_clean = clean_math_symbols("".join(full_parts).strip())
                    if not is_buddy and mode not in ("quiz", "mock_test"):
                        _cache_put(ckey, final_clean, label)
                    return
            except Exception as err:
                last_err = err
                if yielded:
                    return
                kind, cd = _classify_error(err)
                _set_cooldown(key_idx, model_name, kind, cd)
                if kind == "not_found" and key_idx not in discovered_keys:
                    discovered_keys.add(key_idx)
                    for dm_name, dm_lbl in _discover_models(key_idx):
                        if all(not (p[0] == key_idx and p[1] == dm_name) for p in pairs):
                            pairs.append((key_idx, dm_name, dm_lbl))
                if _is_retryable(err):
                    continue
                raise
        if attempt < 2 and time.monotonic() < deadline - 6:
            time.sleep(0.8 + attempt * 1.0 + random.uniform(0.1, 0.4))

    if cached:
        yield cached[0], f"{cached[1]} (Instant)"
        return
    raise last_err or RuntimeError("503 UNAVAILABLE: All models busy.")


# ---------------------------------------------------------------------------
# VOICE HELPERS (MIME NORMALIZER + SAFE ASYNC RUNNER)
# ---------------------------------------------------------------------------
def _normalize_audio_mime(raw_mime, filename=""):
    m = (raw_mime or "").split(";")[0].strip().lower()
    fn = (filename or "").lower()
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


# ---------------------------------------------------------------------------
# ROUTES: HOME, HEALTH, CURRICULUM
# ---------------------------------------------------------------------------
@app.route("/")
def home():
    return send_file(os.path.join(BASE_DIR, "index.html"))


@app.route("/health", methods=["GET"])
def health():
    now = time.monotonic()
    with state_lock:
        active_cd = sum(1 for v in _pair_cooldowns.values() if v > now)
        active_m = MODELS[active_model_idx % len(MODELS)][0]
    with cache_lock:
        cache_len = len(answer_cache)
    return jsonify({
        "status": "ok",
        "platform": "StudentX – From School to College",
        "math_module": "MathGPT",
        "keys_configured": len(API_KEYS),
        "active_model": active_m,
        "models_in_pool": len(MODELS),
        "active_cooldowns": active_cd,
        "cache_entries": cache_len,
        "stages": list(STUDENTX_CURRICULUM["stages"].keys()),
        "pdf": get_pdf_status("global"),
    })


@app.route("/curriculum", methods=["GET"])
def get_curriculum():
    stage = (request.args.get("stage") or "").strip().lower()
    if stage:
        if stage == "intermediate":
            stage = "inter"
        data = STUDENTX_CURRICULUM["stages"].get(stage)
        if not data:
            return jsonify({"error": "Invalid stage. Use: school, inter, competitive, btech"}), 404
        return jsonify({
            "stage": stage,
            "data": data,
            "common_ai_features": STUDENTX_CURRICULUM["common_ai_features"],
        })
    return jsonify(STUDENTX_CURRICULUM)


# ---------------------------------------------------------------------------
# ROUTES: PERSONAL & FRIENDLY VOICE (TTS + HYBRID AUDIO/TRANSCRIPT BUDDY)
# ---------------------------------------------------------------------------
@app.route("/tts", methods=["POST"])
def tts_audio():
    body = request.get_json(silent=True) or {}
    text = re.sub(r"[#*`>_~]", "", (body.get("text") or "")).strip()[:700]
    voice = (body.get("voice") or "te-IN-ShrutiNeural").strip()
    if not text:
        return jsonify({"error": "No text"}), 400
    try:
        async def _gen():
            communicate = edge_tts.Communicate(text, voice)
            buf = BytesIO()
            async for chunk in communicate.stream():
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

    audio_bytes, mime, transcript, subject = b"", "audio/webm", "", ""
    if request.is_json:
        j = request.get_json(silent=True) or {}
        transcript = (j.get("transcript") or j.get("text") or "").strip()
        subject = (j.get("subject") or "").strip()
    else:
        transcript = (request.form.get("transcript") or "").strip()
        subject = (request.form.get("subject") or "").strip()
        if "audio" in request.files:
            f = request.files["audio"]
            audio_bytes = f.read() or b""
            mime = _normalize_audio_mime(request.form.get("mime") or f.mimetype, f.filename)

    if len(audio_bytes) < 100 and not transcript:
        return jsonify({"error": "Mic audio record avvaledhu. 2 seconds clear ga matladi Send nokku."}), 400

    subj_hint = f" (Current subject: {subject})" if subject else ""
    text_fallback = (
        f"Student said{subj_hint}: {transcript}\n"
        "Reply warmly and directly in pure Telugu script in 2 to 4 short spoken sentences."
    )
    if len(audio_bytes) >= 100:
        audio_prompt = (
            f"Listen carefully to the student's audio{subj_hint}. "
            + (f"Live caption hint: '{transcript}'. " if transcript else "")
            + "Answer what they asked directly, warmly, and clearly in pure Telugu script in 2 to 4 short natural spoken sentences."
        )
        primary_contents = [types.Part.from_bytes(data=audio_bytes, mime_type=mime), audio_prompt]
    else:
        primary_contents = text_fallback

    last_err, disc = None, set()
    pairs = _build_candidate_pairs("flash")
    i = 0
    while i < len(pairs):
        key_idx, model_name, label = pairs[i]
        i += 1
        if _cooldown_left(key_idx, model_name, time.monotonic()) > 0:
            continue
        try:
            c = _get_client(key_idx)
            try:
                resp = _gen_call(c, model_name, primary_contents, BUDDY_PROMPT, True)
            except Exception:
                if transcript and isinstance(primary_contents, list):
                    resp = _gen_call(c, model_name, text_fallback, BUDDY_PROMPT, True)
                else:
                    raise
            reply = (getattr(resp, "text", None) or "").strip()
            if reply:
                _clear_cooldown(key_idx, model_name)
                return jsonify({"reply": reply, "transcript": transcript, "used_model": label})
        except Exception as err:
            last_err = err
            kind, cd = _classify_error(err)
            _set_cooldown(key_idx, model_name, kind, cd)
            if kind == "not_found" and key_idx not in disc:
                disc.add(key_idx)
                for dm_name, dm_lbl in _discover_models(key_idx):
                    if all(not (p[0] == key_idx and p[1] == dm_name) for p in pairs):
                        pairs.append((key_idx, dm_name, dm_lbl))

    if transcript:
        for key_idx, model_name, label in _build_candidate_pairs("flash-lite")[:2]:
            try:
                resp = _gen_call(_get_client(key_idx), model_name, text_fallback, BUDDY_PROMPT, True)
                reply = (getattr(resp, "text", None) or "").strip()
                if reply:
                    return jsonify({"reply": reply, "transcript": transcript, "used_model": label})
            except Exception as err:
                last_err = err

    return jsonify({"error": format_friendly_error(last_err or "Voice server busy — retry in 5s.")}), 503


# ---------------------------------------------------------------------------
# ROUTES: PDF QUESTION SOLVER (SCOPED RAG)
# ---------------------------------------------------------------------------
@app.route("/pdf_status", methods=["GET"])
def pdf_status():
    uid = _get_user_id(request.headers.get("Authorization"))
    scope = _pdf_scope(request.args.get("session_id"), uid)
    return jsonify(get_pdf_status(scope))


@app.route("/upload_pdf", methods=["POST"])
def upload_pdf():
    if "file" not in request.files:
        return jsonify({"status": "error", "message": "No PDF file found."}), 400
    file = request.files["file"]
    if not file.filename.lower().endswith(".pdf"):
        return jsonify({"status": "error", "message": "Please upload a valid .pdf file."}), 400
    uid = _get_user_id(request.headers.get("Authorization"))
    session_id = request.form.get("session_id") or request.args.get("session_id")
    scope = _pdf_scope(session_id, uid)
    try:
        ok, total_pages, msg = load_pdf_chunks(file.read(), file.filename, scope_key=scope)
        if not ok:
            return jsonify({"status": "error", "message": msg}), 400
        return jsonify({"status": "success", "filename": file.filename, "pages": total_pages, "message": msg})
    except Exception as err:
        return jsonify({"status": "error", "message": f"PDF Error: {err}"}), 500


@app.route("/clear_pdf", methods=["POST"])
def clear_pdf():
    data = request.get_json(silent=True) or {}
    uid = _get_user_id(request.headers.get("Authorization"))
    scope = _pdf_scope(data.get("session_id") or request.args.get("session_id"), uid)
    clear_pdf_data(scope)
    return jsonify({"message": "Syllabus PDF removed from memory."})


# ---------------------------------------------------------------------------
# ROUTES: SESSIONS & EXPORT
# ---------------------------------------------------------------------------
@app.route("/sessions", methods=["GET"])
def list_sessions():
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"sessions": []})
    with session_lock:
        umap = user_sessions.get(uid, OrderedDict())
        out = [
            {
                "id": s["id"],
                "title": s["title"],
                "stage": s.get("stage", "btech"),
                "subject": s.get("subject", "General"),
            }
            for s in reversed(list(umap.values()))
        ]
    return jsonify({"sessions": out})


@app.route("/sessions/search", methods=["GET"])
def search_sessions():
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"sessions": []})
    q = (request.args.get("q") or "").strip().lower()
    with session_lock:
        umap = user_sessions.get(uid, OrderedDict())
        out = []
        for s in reversed(list(umap.values())):
            if (
                not q
                or q in s["title"].lower()
                or q in s.get("subject", "").lower()
                or any(q in m["message"].lower() for m in s["messages"])
            ):
                out.append({
                    "id": s["id"],
                    "title": s["title"],
                    "stage": s.get("stage", "btech"),
                    "subject": s.get("subject", "General"),
                })
    return jsonify({"sessions": out})


@app.route("/sessions/<session_id>", methods=["GET"])
def get_session(session_id):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"messages": []})
    with session_lock:
        sess = user_sessions.get(uid, {}).get(session_id)
        msgs = list(sess["messages"]) if sess else []
    return jsonify({"messages": msgs})


@app.route("/sessions/<session_id>/export", methods=["GET"])
def export_session(session_id):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"error": "Sign in required."}), 401
    with session_lock:
        sess = user_sessions.get(uid, {}).get(session_id)
        if not sess or not sess["messages"]:
            return jsonify({"error": "Session empty."}), 404
        lines = [
            f"StudentX Export - {sess['title']} ({sess.get('stage', '').upper()} | {sess.get('subject', 'General')})",
            "=" * 55,
            "",
        ]
        for m in sess["messages"]:
            lines.append(f"[{m['role']}]\n{m['message']}\n")
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", session_id)[:60] or "chat"
    resp = make_response("\n".join(lines))
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="studentx_{safe_id}.txt"'
    return resp


@app.route("/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"error": "Sign in required."}), 401
    with session_lock:
        user_sessions.get(uid, {}).pop(session_id, None)
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# ROUTES: CHAT & STREAMING (AI Tutor, Doubt Solver, MathGPT, Image, PDF)
# ---------------------------------------------------------------------------
def _record_activity(uid, ctx):
    prof = _ensure_profile(uid, ctx.get("level", "btech"))
    subj = ctx.get("subject") or "Mathematics"
    with profile_lock:
        prof["solved_count"] += 1
        sc = prof.setdefault("subject_counts", {})
        sc[subj] = sc.get(subj, 0) + 1


@app.route("/chat", methods=["POST"])
def chat():
    client_ip = request.remote_addr or "anon"
    if not _check_rate_limit(client_ip):
        return jsonify({"reply": "⚠️ Rate limit exceeded. Please wait a moment.", "used_model": "Busy"}), 429
    data = request.get_json(silent=True) or {}
    user_message = (data.get("message") or "").strip()
    mode = (data.get("mode") or "solve").strip().lower()
    preferred_model = data.get("model", "flash")
    session_id = data.get("session_id", "default_session")
    img_bytes, img_mime = _parse_image(data.get("image"))
    uid = _get_user_id(request.headers.get("Authorization"))
    ctx = _extract_academic_context(data, uid)

    if not user_message and not img_bytes and mode == "solve":
        return jsonify({
            "reply": "🎓 Welcome to StudentX (School → Inter → Competitive → B.Tech + MathGPT)! Ask any subject doubt or upload an image/PDF.",
            "used_model": "🚀 Flash-Lite",
        })
    try:
        scope = _pdf_scope(session_id, uid)
        notes = search_notes(user_message, scope_key=scope)
        history_text = format_history(session_id)
        reply, used_model = ask_ai(
            user_message, mode=mode, ctx=ctx, notes=notes, history_text=history_text,
            preferred_model=preferred_model, img_bytes=img_bytes, img_mime=img_mime, uid=uid,
        )
        user_log = user_message.split("[IDENTITY:", 1)[0].strip() or f"[{mode.upper()} Request]"
        save_turn(session_id, "Student", user_log, user_id=uid, subject=ctx["subject"], stage=ctx["stage"])
        save_turn(session_id, "Assistant", reply, user_id=uid, subject=ctx["subject"], stage=ctx["stage"])
        _record_activity(uid, ctx)
        return jsonify({
            "reply": reply,
            "used_model": used_model,
            "stage": ctx["stage"],
            "subject": ctx["subject"] or ("Mathematics" if _is_math_request(user_message, ctx["subject"], mode) else "General"),
            "mathgpt_active": _is_math_request(user_message, ctx["subject"], mode),
        })
    except Exception as err:
        return jsonify({"reply": format_friendly_error(err), "used_model": "Busy"}), 500


@app.route("/chat_stream", methods=["POST"])
def chat_stream():
    client_ip = request.remote_addr or "anon"
    if not _check_rate_limit(client_ip):
        return jsonify({"error": "Rate limit exceeded.", "used_model": "Busy", "done": True}), 429
    data = request.get_json(silent=True) or {}
    user_message = (data.get("message") or "").strip()
    mode = (data.get("mode") or "solve").strip().lower()
    preferred_model = data.get("model", "flash")
    session_id = data.get("session_id", "default_session")
    img_bytes, img_mime = _parse_image(data.get("image"))
    auth_header = request.headers.get("Authorization")

    def event_stream():
        if not user_message and not img_bytes and mode == "solve":
            yield f"data: {json.dumps({'final': '🎓 Welcome to StudentX (School → Inter → Competitive → B.Tech + MathGPT)! Ask any subject doubt or upload an image/PDF.', 'used_model': '🚀 Flash-Lite', 'done': True})}\n\n"
            return
        try:
            uid = _get_user_id(auth_header)
            ctx = _extract_academic_context(data, uid)
            scope = _pdf_scope(session_id, uid)
            notes = search_notes(user_message, scope_key=scope)
            history_text = format_history(session_id)
            raw_parts = []
            used_label = "🚀 Flash-Lite"
            for chunk_text, label in stream_ai(
                user_message, mode=mode, ctx=ctx, notes=notes, history_text=history_text,
                preferred_model=preferred_model, img_bytes=img_bytes, img_mime=img_mime, uid=uid,
            ):
                raw_parts.append(chunk_text)
                used_label = label
                yield f"data: {json.dumps({'chunk': chunk_text, 'used_model': label})}\n\n"
            full_reply = clean_math_symbols("".join(raw_parts).strip())
            user_log = user_message.split("[IDENTITY:", 1)[0].strip() or f"[{mode.upper()} Request]"
            save_turn(session_id, "Student", user_log, user_id=uid, subject=ctx["subject"], stage=ctx["stage"])
            save_turn(session_id, "Assistant", full_reply, user_id=uid, subject=ctx["subject"], stage=ctx["stage"])
            _record_activity(uid, ctx)
            yield f"data: {json.dumps({'final': full_reply, 'used_model': used_label, 'done': True})}\n\n"
        except Exception as err:
            yield f"data: {json.dumps({'error': format_friendly_error(err), 'used_model': 'Busy', 'done': True})}\n\n"

    return Response(
        stream_with_context(event_stream()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ---------------------------------------------------------------------------
# ROUTES: STUDENT PROFILE, NOTES, PLANNER, MOCK TESTS, ANALYTICS, LIVEBOARD
# ---------------------------------------------------------------------------
@app.route("/profile", methods=["GET"])
def get_profile():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    prof = _ensure_profile(uid)
    with profile_lock:
        return jsonify({"user_id": uid, **prof})


@app.route("/profile", methods=["POST"])
def update_profile():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    data = request.get_json(silent=True) or {}
    prof = _ensure_profile(uid)
    with profile_lock:
        if "name" in data:
            prof["name"] = str(data["name"]).strip()[:60] or "Student"
        if "stage" in data:
            st = str(data["stage"]).strip().lower()
            if st == "intermediate":
                st = "inter"
            if st in ("school", "inter", "competitive", "btech"):
                prof["stage"] = st
                prof["level"] = st
        if "level" in data and data["level"] in LEVEL_INSTRUCTIONS:
            prof["level"] = data["level"]
        for field in ("class_or_year", "board_or_university", "stream_or_branch", "semester", "target_exam", "preferred_language"):
            if field in data:
                prof[field] = str(data[field]).strip()[:80]
        if "weak_topics" in data and isinstance(data["weak_topics"], list):
            prof["weak_topics"] = [str(t).strip() for t in data["weak_topics"] if str(t).strip()][:20]
        if data.get("increment_streak"):
            prof["streak"] += 1
        return jsonify({"user_id": uid, **prof})


@app.route("/notes/generate", methods=["POST"])
def generate_notes():
    uid = _get_user_id(request.headers.get("Authorization"))
    data = request.get_json(silent=True) or {}
    topic = (data.get("topic") or "").strip()
    kind = (data.get("kind") or "notes").strip().lower()
    if not topic:
        return jsonify({"error": "topic is required"}), 400
    valid_kinds = ("notes", "cheatsheet", "studyplan", "quiz", "practice", "mock_test")
    mode = kind if kind in valid_kinds else "notes"
    ctx = _extract_academic_context(data, uid)
    try:
        reply, used_model = ask_ai(
            f"Generate {mode} for: {topic}", mode=mode, ctx=ctx, uid=uid,
        )
        return jsonify({
            "topic": topic,
            "subject": ctx["subject"] or "General",
            "stage": ctx["stage"],
            "mode": mode,
            "content": reply,
            "used_model": used_model,
        })
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


@app.route("/mock/generate", methods=["POST"])
def generate_mock_test():
    uid = _get_user_id(request.headers.get("Authorization"))
    data = request.get_json(silent=True) or {}
    ctx = _extract_academic_context(data, uid)
    num_q = max(3, min(20, int(data.get("num_questions", 5))))
    topic = (data.get("topic") or ctx["subject"] or "Full Syllabus").strip()
    try:
        prompt = f"Generate a {num_q}-question Mock Test on {topic} ({ctx['subject'] or 'General'}) with marks and difficulty tags."
        reply, used_model = ask_ai(prompt, mode="mock_test", ctx=ctx, uid=uid)
        return jsonify({
            "stage": ctx["stage"],
            "subject": ctx["subject"] or "General",
            "topic": topic,
            "num_questions": num_q,
            "content": reply,
            "used_model": used_model,
        })
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


@app.route("/planner", methods=["GET"])
def get_planner():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    return jsonify({"plans": list(study_plans.get(uid, []))})


@app.route("/planner", methods=["POST"])
def create_planner():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    data = request.get_json(silent=True) or {}
    topic = (data.get("topic") or "").strip()
    days = max(1, min(60, int(data.get("days", 3))))
    if not topic:
        return jsonify({"error": "topic is required"}), 400
    ctx = _extract_academic_context(data, uid)
    try:
        plan_text, _ = ask_ai(
            f"Create a {days}-day study & revision plan with reminders for: {topic}",
            mode="studyplan", ctx=ctx, uid=uid,
        )
        entry = {
            "topic": topic,
            "subject": ctx["subject"] or "General",
            "stage": ctx["stage"],
            "days": days,
            "plan": plan_text,
        }
        study_plans.setdefault(uid, []).append(entry)
        return jsonify(entry), 201
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


@app.route("/mock/submit", methods=["POST"])
def submit_mock():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    data = request.get_json(silent=True) or {}
    topic = (data.get("topic") or "general").strip()
    subject = (data.get("subject") or "General").strip()
    stage = (data.get("stage") or "btech").strip().lower()
    score = float(data.get("score", 0))
    total = max(1.0, float(data.get("total", 1)))
    pct = round((score / total) * 100.0, 2)
    record = {
        "stage": stage,
        "subject": subject,
        "topic": topic,
        "score": score,
        "total": total,
        "percent": pct,
    }
    mock_attempts.setdefault(uid, []).append(record)
    extra_weak = data.get("weak_topics") if isinstance(data.get("weak_topics"), list) else []
    if pct < 60.0 or extra_weak:
        prof = _ensure_profile(uid)
        with profile_lock:
            candidates = ([topic] if pct < 60.0 else []) + [str(w).strip() for w in extra_weak if str(w).strip()]
            for item in candidates:
                if item and item not in prof["weak_topics"]:
                    prof["weak_topics"].append(item)
            prof["weak_topics"] = prof["weak_topics"][-20:]
    return jsonify({"attempt": record, "adaptive_next": "review" if pct < 60.0 else "advance"})


@app.route("/analytics", methods=["GET"])
def analytics():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    attempts = list(mock_attempts.get(uid, []))
    avg_pct = round(sum(a["percent"] for a in attempts) / len(attempts), 2) if attempts else 0.0
    prof = _ensure_profile(uid)
    with profile_lock:
        weak = list(prof.get("weak_topics", []))
        solved = prof.get("solved_count", 0)
        streak = prof.get("streak", 0)
        subject_counts = dict(prof.get("subject_counts", {}))
        stage = prof.get("stage", "btech")
    return jsonify({
        "stage": stage,
        "attempts": len(attempts),
        "average_percent": avg_pct,
        "weak_topics": weak,
        "solved_count": solved,
        "streak": streak,
        "subject_breakdown": subject_counts,
        "recent_attempts": attempts[-10:],
        "plans_count": len(study_plans.get(uid, [])),
    })


@app.route("/liveboard/<room_id>", methods=["GET"])
def get_liveboard(room_id):
    return jsonify(liveboard_states.get(room_id, {"room_id": room_id, "strokes": [], "equation": ""}))


@app.route("/liveboard/<room_id>", methods=["POST"])
def save_liveboard(room_id):
    data = request.get_json(silent=True) or {}
    state = {"room_id": room_id, "strokes": data.get("strokes", []), "equation": data.get("equation", "")}
    liveboard_states[room_id] = state
    return jsonify(state)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
