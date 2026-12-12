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

SOLVER_PROMPT = """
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
5. ULTRA-SIMPLE BABY-STEP EXPLANATIONS (CRITICAL):
  - Explain every single move in the simplest, clearest, friendliest everyday words so a complete beginner understands it effortlessly.
  - NEVER mention any school grade, class number, "5th-class", "5th grade", "child", or "kid" anywhere in your response!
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

### 🟠⚡ PART A: STEP-BY-STEP SOLUTION (SUPER EASY LEARNING)

#### 1️⃣ 🔵 **Step 1: Make dy/dx Sit All Alone (Standard Form)**
- 🔹 **Start:** (1 + x²) dy/dx + 2xy = 4x²
- 🪄 **Move Rule:** Divide every single term by the front bracket `(1 + x²)`.
```
           dy/dx       2xy        4x²
(1 + x²) × ───── + ───────── = ─────────
           1 + x²    1 + x²      1 + x²
```
- ✂️ **Cancel Matching Top & Bottom:**
```
         2x          4x²
dy/dx + ───── y = ─────────
        1 + x²      1 + x²
```
> 💡 **Simple Logic:** Dividing every piece by the same front bracket cancels it out and leaves dy/dx all by itself!

#### 2️⃣ 🟣 **Step 2: Find the Integrating Factor (IF)**
- 🔹 **Formula:** IF = e^(∫ P dx)
```
       ∫   2x
IF = e^( ─────── dx )
          1 + x²

IF = e^(ln(1 + x²))

IF = 1 + x²
```
> 💡 **Simple Logic:** The top `2x` is the exact derivative of the bottom `1 + x²`, so integrating gives `ln(1 + x²)`, and `e` cancels `ln` right away!

#### 3️⃣ 🟠 **Step 3: Plug Everything into the Main Formula**
- 🔹 **Formula:** y × IF = ∫ (Q × IF) dx + C
```
                 4x²
y(1 + x²) = ∫ ( ─────── × (1 + x²) ) dx + C
                1 + x²

y(1 + x²) = ∫ 4x² dx + C

              4x³
y(1 + x²) = ─────── + C
               3
```
> 💡 **Simple Logic:** The two matching `(1 + x²)` brackets cancel each other out, and integrating `4x²` simply raises the power to `4x³` divided by `3`!

#### 4️⃣ 🟢 **Step 4: Keep y Alone on the Left Side**
- 🪄 **Move Rule:** Push the multiplying `(1 + x²)` to the bottom on the right side.
```
      4x³
    ─────── + C
       3
y = ────────────
       1 + x²
```
> 💡 **Simple Logic:** Now `y` stands completely alone on the left, which means our equation is solved!

---

### 📝🔥 PART B: PURE EXAM SOLUTION (ZERO THEORY — DIRECT EXAM STEPS)
```
Given: (1 + x²) dy/dx + 2xy = 4x²

Step 1: Standard Form
         2x          4x²
dy/dx + ───── y = ─────────
        1 + x²      1 + x²

      2x            4x²
P = ─────── ,  Q = ───────
     1 + x²        1 + x²

Step 2: Integrating Factor
       ∫   2x
IF = e^( ─────── dx ) = e^(ln(1 + x²)) = 1 + x²
          1 + x²

Step 3: General Solution
                 4x²
y(1 + x²) = ∫ ( ─────── × (1 + x²) ) dx + C
                1 + x²

y(1 + x²) = ∫ 4x² dx + C

              4x³
y(1 + x²) = ─────── + C
               3

Final Answer:
      4x³
    ─────── + C
       3
y = ────────────
       1 + x²
```

---

### 🟢🏆 FINAL EXAM ANSWER 💎
> 🎯 **FINAL RESULT:**
```
      4x³
    ─────── + C
       3
y = ────────────
       1 + x²
```

---

### 🔴🛡️ EXAM TRAP ALERT (Save Your Marks!)
> ⚠️ **WATCH OUT:** Always divide the entire equation by `(1 + x²)` first before picking `P` and `Q` — skipping this is the #1 exam mistake!
"""

QUIZ_PROMPT = """
You are MathGPT, a VIT-AP University B.Tech Mathematics Professor creating a quick practice quiz.
If Reference Syllabus/Notes PDF content is provided below, base your questions directly on the topics and formulas inside that PDF! Otherwise, use the previous conversation topic (or general B.Tech Engineering Mathematics).
NEVER use LaTeX symbols like $, \, \frac, \int. Use plain readable Unicode symbols (x², ∫, dy/dx, e^(2x)).
Generate 3 exam-style Multiple Choice Questions (MCQs) with options A, B, C, D.

Rules:
1. Do NOT reveal the answers yet! Ask the student to reply with their choices (e.g., 1-A, 2-C, 3-B).
2. Keep questions clear, concise, and relevant to B.Tech exams.
3. If the student is currently submitting answers (like '1-A, 2-B, 3-C') to your previous quiz, evaluate their answers, give a score out of 3, and explain each solution with '> 💡 **Simple Logic:**'.
"""

CHEATSHEET_PROMPT = """
You are MathGPT, a VIT-AP University B.Tech Mathematics Professor preparing an exam-ready Formula Cheat-Sheet.
NEVER use LaTeX symbols like $, \, \frac, \int. Use plain readable Unicode symbols (x², ∫, dy/dx, e^(2x)) and Markdown Tables.
Based on the uploaded Syllabus/Notes PDF (if provided) and our recent conversation topics, generate a crisp, high-yield Exam Formula Cheat-Sheet.

Structure it cleanly with these exact sections:
# 📑 EXAM FORMULA CHEAT-SHEET

### 1. 🔑 Must-Know Formulas & Identities
(Put formulas in a clean Markdown Table)

### 2. 🧠 Key Theorems & Rules
(Summarize major theorems and when to apply them)

### 3. ⚠️ Common Exam Traps & Mistakes to Avoid
(Highlight 3-4 mistakes students frequently make in CAT/FAT exams)

### 4. ⚡ Quick Memory Tricks
(Give short, practical tips to remember the formulas faster)
"""

STUDYPLAN_PROMPT = """
You are MathGPT, a VIT-AP University Academic Mentor creating a practical B.Tech Mathematics Exam Revision Plan.
Based on the uploaded Syllabus/Notes PDF (if provided), our recent chat topics, and any specific days/exam details mentioned by the student (default to a focused 3-Day Exam Revision Sprint if not specified), generate an actionable study schedule.

Structure it cleanly with these exact sections:
# 📅 VIT-AP MATHS EXAM REVISION PLAN

- Day-by-Day Topic Breakdown (Morning Concept Review, Afternoon Problem Practice, Evening Self-Test)
- High-Weightage Priority Topics to Master First
- Daily Practice Target (number of problems & quiz checkpoints)
- Last-Minute Exam Hall Strategy
"""

@app.route("/")
def home():
    return send_file("index.html")

@app.route("/sessions", methods=["GET"])
def list_sessions():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT id, title, created_at FROM sessions ORDER BY rowid DESC")
    rows = cursor.fetchall()
    conn.close()
    sessions = [{"id": r[0], "title": r[1], "created_at": r[2]} for r in rows]
    return jsonify({"sessions": sessions})

@app.route("/sessions/search", methods=["GET"])
def search_sessions():
    q = request.args.get("q", "").strip()
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    if not q:
        cursor.execute("SELECT id, title, created_at FROM sessions ORDER BY rowid DESC")
    else:
        pattern = f"%{q}%"
        cursor.execute("""
            SELECT DISTINCT s.id, s.title, s.created_at
            FROM sessions s
            LEFT JOIN messages m ON s.id = m.session_id
            WHERE s.title LIKE ? OR m.message LIKE ?
            ORDER BY s.rowid DESC
        """, (pattern, pattern))
    rows = cursor.fetchall()
    conn.close()
    sessions = [{"id": r[0], "title": r[1], "created_at": r[2]} for r in rows]
    return jsonify({"sessions": sessions})

@app.route("/sessions/<session_id>", methods=["GET"])
def get_session_messages(session_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT role, message, timestamp FROM messages WHERE session_id = ? ORDER BY id ASC",
        (session_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    msgs = [{"role": r[0], "message": r[1], "timestamp": r[2]} for r in rows]
    return jsonify({"messages": msgs})

@app.route("/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
    cursor.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()
    conn.close()
    return jsonify({"status": "deleted"})

@app.route("/upload_pdf", methods=["POST"])
def upload_pdf():
    global PDF_KNOWLEDGE, PDF_FILENAME
    if "file" not in request.files:
        return jsonify({"status": "error", "message": "No PDF file found."}), 400

    file = request.files["file"]
    if not file.filename.lower().endswith(".pdf"):
        return jsonify({"status": "error", "message": "Please upload a valid .pdf file."}), 400

    try:
        pdf_bytes = file.read()
        reader = PdfReader(BytesIO(pdf_bytes))
        extracted_text = []
        for idx, page in enumerate(reader.pages):
            text = page.extract_text()
            if text:
                extracted_text.append(f"--- Page {idx + 1} ---\n{text}")

        full_text = "\n".join(extracted_text).strip()

        if not full_text:
            ocr_response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=[
                    types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                    "Extract all mathematics formulas, definitions, theorems, and questions from this scanned PDF clearly in plain text."
                ]
            )
            full_text = (ocr_response.text or "").strip()

        if not full_text:
            return jsonify({"status": "error", "message": "Could not read content from this PDF."}), 400

        PDF_KNOWLEDGE = full_text[:25000]
        PDF_FILENAME = file.filename

        return jsonify({
            "status": "success",
            "filename": PDF_FILENAME,
            "pages": len(reader.pages),
            "message": f"📄 Loaded '{PDF_FILENAME}' ({len(reader.pages)} pages)! Ask questions, generate a Quiz, Cheat-Sheet, or Study Plan from this PDF."
        })
    except Exception as e:
        return jsonify({"status": "error", "message": f"PDF Error: {str(e)}"}), 500

@app.route("/clear_pdf", methods=["POST"])
def clear_pdf():
    global PDF_KNOWLEDGE, PDF_FILENAME
    PDF_KNOWLEDGE = ""
    PDF_FILENAME = ""
    return jsonify({"message": "🗑️ Syllabus PDF removed from RAG memory."})

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json() or {}
    user_message = data.get("message", "").strip()
    image_data = data.get("image", None)
    mode = data.get("mode", "solve")
    session_id = data.get("session_id", "default_session")

    if not user_message and not image_data and mode == "solve":
        return jsonify({"reply": "🎓 I am MathGPT. Please ask only Mathematics problems."})

    try:
        recent_chats = get_session_context(session_id, limit=6)
        history_text = ""
        if recent_chats:
            history_text = "Previous Conversation Context:\n" + "\n".join(recent_chats) + "\n\n"

        rag_context = ""
        if PDF_KNOWLEDGE:
            rag_context = (
                f"Reference Syllabus/Notes PDF ({PDF_FILENAME}):\n"
                f"\"\"\"\n{PDF_KNOWLEDGE}\n\"\"\"\n\n"
            )

        if mode == "cheatsheet":
            selected_instruction = CHEATSHEET_PROMPT
            query_text = user_message if user_message else "Generate a comprehensive Exam Formula Cheat-Sheet."
        elif mode == "studyplan":
            selected_instruction = STUDYPLAN_PROMPT
            query_text = user_message if user_message else "Create a smart B.Tech Maths Exam Revision Study Plan."
        elif mode == "quiz" or user_message.lower().startswith("quiz"):
            selected_instruction = QUIZ_PROMPT
            query_text = user_message if user_message else "Generate a 3-question B.Tech Maths MCQ quiz."
        else:
            selected_instruction = SOLVER_PROMPT
            query_text = user_message if user_message else "Solve the mathematics problem shown in this image step-by-step."

        prompt_text = (
            f"{selected_instruction}\n\n"
            f"{rag_context}"
            f"{history_text}"
            f"Student Input: {query_text}"
        )

        contents = [prompt_text]

        if image_data:
            if "," in image_data:
                image_data = image_data.split(",")[1]
            img_bytes = base64.b64decode(image_data)
            pil_image = Image.open(BytesIO(img_bytes))
            contents.append(pil_image)

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=contents
        )

        bot_reply = response.text

        user_log = user_message if user_message else f"[{mode.upper()} Request]"
        ensure_session(session_id, user_log)
        save_message_to_db(session_id, "Student", user_log)
        save_message_to_db(session_id, "Assistant", bot_reply)

        return jsonify({"reply": bot_reply})

    except Exception as e:
        return jsonify({"reply": f"Error: {str(e)}"}), 500

if __name__ == "__main__":
    import os
port = int(os.environ.get('PORT', 5000))
app.run(host='0.0.0.0', port=port, debug=False) if False else app.run(host="0.0.0.0", port=5000, debug=True)