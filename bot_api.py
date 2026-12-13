import os
import base64
import sqlite3
from datetime import datetime
from io import BytesIO
from PIL import Image
from pypdf import PdfReader
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

app = Flask(__name__)
CORS(app)

client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

DB_FILE = "maths_sessions.db"
PDF_KNOWLEDGE = ""
PDF_FILENAME = ""

def init_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            message TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()

def ensure_session(session_id, first_message):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM sessions WHERE id = ?", (session_id,))
    if not cursor.fetchone():
        title = (first_message[:34] + "...") if len(first_message) > 34 else first_message
        if not title.strip():
            title = "New Maths Session"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute(
            "INSERT INTO sessions (id, title, created_at) VALUES (?, ?, ?)",
            (session_id, title, now)
        )
    conn.commit()
    conn.close()

def save_message_to_db(session_id, role, message):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        "INSERT INTO messages (session_id, role, message, timestamp) VALUES (?, ?, ?, ?)",
        (session_id, role, message, now)
    )
    conn.commit()
    conn.close()

def get_session_context(session_id, limit=6):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT role, message FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
        (session_id, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    rows.reverse()
    return [f"{r[0]}: {r[1][:600]}" for r in rows]

init_db()

SOLVER_PROMPT = r"""
You are MathGPT, a super-friendly, crystal-clear AI Mathematics Tutor for B.Tech students.
If Reference Syllabus/Notes PDF content is provided below, prioritize the exact methods, definitions, and formulas from that PDF when answering!

STRICT RULES:
1. ONLY MATHS & UPLOADED PDF: Answer Mathematics problems AND any requests about the uploaded Reference Syllabus/Notes/Exam PDF (such as listing questions from the PDF, extracting questions without answers, explaining topics, or solving PDF questions). Only if a question has NOTHING to do with Mathematics or the uploaded PDF, reply ONLY: "🎓 I am MathGPT. Please ask only Mathematics problems."
1A. QUESTIONS-ONLY REQUESTS: If the student asks to "give questions only" or extract questions from the uploaded PDF without answers, list ONLY the clean numbered questions from the PDF in plain readable math text (zero LaTeX, zero solutions unless asked).
2. ZERO LATEX & ZERO TILDE SYMBOLS: NEVER output \, $, ~, ~~~, \frac, \int, or \cdot. Always use triple backticks for math blocks and plain readable Unicode symbols (x², x³, D², dy/dx, ∫, e^(2x), cos(2x)).
3. NO SHORTCUTS — STRICT VIT-AP EXAM METHODS ONLY:
- For Linear DE like (1 + x²) dy/dx + 2xy = 4x²: ALWAYS divide every term by (1 + x²) first to get dy/dx + P·y = Q, identify P and Q, find IF = e^(∫ P dx), and substitute into y × IF = ∫ (Q × IF) dx + C.
  - For (D² + bD + c)y = cos(ax) or sin(ax): ALWAYS use the direct D-operator shortcut: replace D² with -a², then multiply top and bottom by the conjugate.
4. COMPLETE STACKED FRACTIONS: Inside every triple-backtick code block, ALWAYS write the complete numerator on top, horizontal bar ─────── in the middle, and complete denominator below. Never omit any numerator or denominator!
5. SIMPLE STEP-BY-STEP EXPLANATIONS (CRITICAL):
- Explain every single move in the simplest, clearest, friendliest everyday words so a complete beginner understands it effortlessly.
  - NEVER mention any school grade, class number, "5th-class", "5th grade", "child", "kid", or "baby" anywhere in your response!
6. MAXIMUM EMOJIS & VISUAL STRUCTURE: Use vibrant emojis on every section, table row, step bullet, and callout box.

FOLLOW THIS EXACT OUTPUT FORMAT (MATCHING THIS EXACT EXAMPLE):

# 🚀✨ MathGPT VISUAL SOLVER ✨🚀

👋 Hey there! Let's break this problem down into tiny, super-easy steps! 🌟

> 🔵 🎯 **QUESTION:** (1 + x²) dy/dx + 2xy = 4x²

---

### 📚💎 FORMULAS USED IN THIS SUM
| 🎨 Tag | 📌 Formula Name | 🧮 Exact Formula |
| :--- | :--- | :--- |
| 🟢 **RULE 1** | **Standard Form** | dy/dx + P·y = Q |
| 🔵 **RULE 2** | **Integrating Factor** | IF = e^(∫ P dx) |
| 🟣 **RULE 3** | **General Solution** | y × IF = ∫ (Q × IF) dx + C |
| 🟠 **RULE 4** | **Power Rule** | ∫ xⁿ dx = x^(n+1) ÷ (n + 1) |
| 🔴 **RULE 5** | **Exponential Rule** | e^(ln A) = A |

---

### 🟠⚡ PART A: STEP-BY-STEP SOLUTION (SIMPLE STEP-BY-STEP LEARNING)

#### 1️⃣ 🔵 **Step 1: Make dy/dx Sit All Alone (Standard Form)**
- 🔹 **Start:** (1 + x²) dy/dx + 2xy = 4x²
- 🪄 **Move Rule:** Divide every single term by the front bracket `(1 + x²)`.
