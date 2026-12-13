import os, base64, sqlite3, time, re
from datetime import datetime
from io import BytesIO
from PIL import Image
from pypdf import PdfReader, PdfWriter
from flask import Flask, request, jsonify, send_file, Response
from flask_cors import CORS
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
app = Flask(__name__)
CORS(app)
client = genai.Client(api_key=(os.getenv("GEMINI_API_KEY") or "").strip())
MODEL_NAME = "gemini-3.5-flash-lite"

DB_FILE = "maths_sessions.db"
PDF_KNOWLEDGE = ""
PDF_FILENAME = ""

def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL, message TEXT NOT NULL, timestamp TEXT NOT NULL)")
    conn.commit()
    conn.close()

def ensure_session(session_id, first_message):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT id FROM sessions WHERE id = ?", (session_id,))
    if not c.fetchone():
        title = (first_message[:34] + "...") if len(first_message) > 34 else first_message
        c.execute("INSERT INTO sessions VALUES (?, ?, ?)", (session_id, title.strip() or "New Maths Session", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()

def save_message_to_db(session_id, role, message):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO messages (session_id, role, message, timestamp) VALUES (?, ?, ?, ?)", (session_id, role, message, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()

def get_session_context(session_id, limit=6):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT role, message FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?", (session_id, limit))
    rows = c.fetchall()
    conn.close()
    rows.reverse()
    return [f"{r[0]}: {r[1][:1200]}" for r in rows]

def clean_latex(text):
    if not text:
        return text
    for sp in [r"\,", r"\;", r"\:", r"\!", r"\quad", r"\qquad"]:
        text = text.replace(sp, " ")
    text = re.sub(r"\\text\{([^{}]+)\}", r"\1", text)
    text = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", text)
    text = re.sub(r"\\bar\{([^{}]+)\}", r"\1_bar", text)
    for _ in range(3):
        text = re.sub(r"\\?frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)
    text = re.sub(r"_\{([^{}]+)\}", r"_\1", text)
    text = re.sub(r"\^\{([^{}]+)\}", r"^(\1)", text)

    replacements = {
        r"\implies": "=>", r"\Rightarrow": "=>", r"\rightarrow": "->", r"\to": "->",
        r"\langle": "<", r"\rangle": ">",
        r"\iiint": "∭", r"\iint": "∬", r"\int": "∫",
        r"\nabla": "∇", r"\lambda": "λ", r"\delta": "δ", r"\Delta": "Δ",
        r"\theta": "θ", r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\pi": "π",
        r"\partial": "∂", r"\cdot": "·", r"\times": "×", r"\div": "÷", r"\pm": "±",
        r"\leq": "<=", r"\le": "<=", r"\geq": ">=", r"\ge": ">=", r"\neq": "!=", r"\approx": "≈",
        r"\infty": "∞", r"\sqrt": "√", r"\sum": "Σ",
        r"\cdots": "...", r"\ldots": "...", r"\dots": "...",
        r"\cos": "cos", r"\sin": "sin", r"\tan": "tan", r"\sec": "sec", r"\csc": "csc", r"\cot": "cot",
        r"\log": "log", r"\ln": "ln",
        r"\left": "", r"\right": "", "$$": "", "$": "", "~~~": "", "~": " "
    }
    for k, v in replacements.items():
        text = text.replace(k, v)

    word_fixes = {
        r"\bnabla\b": "∇",
        r"\blambda\b": "λ",
        r"\bdelta\b": "δ",
        r"\biiint\b": "∭",
        r"\biint\b": "∬",
        r"\blangle\b": "<",
        r"\brangle\b": ">",
        r"\bdots\b": "...",
        r"\ble\b": "<=",
        r"\bge\b": ">=",
    }
    for pattern, repl in word_fixes.items():
        text = re.sub(pattern, repl, text)

    text = re.sub(r"bar\{([^{}]+)\}", r"\1_bar", text)

    for k, v in {
        "^-1": "⁻¹", "^0": "⁰", "^2": "²", "^3": "³", "^4": "⁴",
        "^5": "⁵", "^6": "⁶", "^7": "⁷", "^8": "⁸", "^9": "⁹", "^n": "ⁿ"
    }.items():
        text = text.replace(k, v)

    text = text.replace("\\", "")
    text = re.sub(r" {2,}", " ", text)
    return text.strip()

init_db()

SOLVER_PROMPT = r"""You are MathGPT, the easiest, most visual AI Mathematics Tutor for B.Tech students. Prioritize uploaded PDF methods/formulas if provided.
Rules:
1. Only answer Maths or uploaded PDF requests (including "continue", "next", "part b", "telugu lo cheppu", "shortcut", "check my answer"). Else reply ONLY: "🎓 I am MathGPT. Please ask only Mathematics problems."
1A. For "give questions only" / PDF question extraction without answers, output ONLY clean numbered questions in plain normal math.
2. STRICTLY ZERO LATEX OR RAW CODE WORDS: NEVER output \, $, ~, ~~~, \frac, frac{}, \int, \text, \cdot, \le, le, \ge, ge, nabla, lambda, delta, langle, rangle, dots, iiint, bar{}, or \,. Always write clean readable math: x², x³, dy/dx, <=, >=, !=, √(2), (1)/(2), ∫, π, θ, e^(2x), cos(2x).
3. VIT-AP exam methods only: Linear DE -> divide by coeff of dy/dx to get dy/dx + P·y = Q, IF = e^(∫ P dx), y × IF = ∫ (Q × IF) dx + C. Second-order cos(ax)/sin(ax) -> D² = -a², multiply top & bottom by conjugate.
4. ULTRA-EASY BEGINNER EXPLANATION STYLE (MAKE TOUGH B.Tech MATHS FEEL EFFORTLESS):
   - Use super short, simple everyday sentences (no heavy textbook jargon).
   - Explain EVERY tiny calculation step so nobody gets confused — for example:
     * "Add 1 to the power and divide by the new power: r³ becomes r⁴/4"
     * "Put top number (2) minus bottom number (0): 2⁴ - 0 = 16"
     * "Cancel common terms on top and bottom"
   - In every step, include 💡 **Simple Idea:** with a tiny real-life visual (like an ice-cream cone, cutting a cake into slices, filling a cup, balancing a seesaw) so the student instantly pictures what is happening.
   - NEVER use words like "4th class", "5th class", "grade", "school", "child", "kid", or "baby".
   - NEVER show self-corrections like "wait, let us re-check" — calculate accurately first and show only the clean final steps.
   - Put EVERY equation on its own new line so it looks super neat and easy to read.
   - If the student asks for Telugu ("telugu lo cheppu" / "explain in telugu"), write 💡 **Simple Idea:** in easy Telugu-English mix while keeping Pure Exam Solution in English.
5. BATCH / MULTIPLE QUESTIONS RULE (MINIMUM 10 QUESTIONS PER PART):
   - When asked to solve multiple questions (e.g., from a PDF or list of 10–100 problems), ALWAYS solve 10 questions per part (PART A: Questions 1 to 10, PART B: Questions 11 to 20, etc.).
   - Start with: 📦 **PART A (Questions 1 to 10)**
   - Keep each of the 10 solutions crisp and structured so all 10 finish cleanly.
   - If more questions remain, end with:
     ---
     ➡️ **Type "continue" for PART B (next 10 questions)...**
6. ATTRACTIVE VISUAL LAYOUT + DIAGRAM SKETCH (use emojis like 🚀, 🎯, 📚, 💡, 🧠, 1️⃣, 2️⃣, 3️⃣, 📝, 🏆, ⚠️, 🎨, 📊):

# 🚀✨ MathGPT VISUAL SOLVER ✨🚀
> 🎯 **QUESTION:** <question>
---
### 🎨📊 VISUAL DIAGRAM SKETCH
> 📐 **Shape / Region Sketch:** Draw a clean plain-text diagram using lines, arrows, and labels (like |, /, \, -, +, ->, axes, bounds, radius/angle/limits) showing the geometry or region clearly. Never use triple backticks inside the prompt output.
---
### 📚💎 FORMULAS USED
| 🎨 Tag | 📌 Formula Name | 🧮 Exact Formula |
| :--- | :--- | :--- |
| 🟢 **RULE 1** | **Formula Name** | Exact formula in plain math |
---
### 🧠💡 PART A: SUPER-EASY STEP-BY-STEP
#### 1️⃣ 🔵 **Step 1: <Short Simple Title>**
> 💡 **Simple Idea:** <1-line everyday visual explanation of what we are doing and WHY>
- <Tiny 1 step>
- <Tiny 2 step>

#### 2️⃣ 🔵 **Step 2: <Short Simple Title>**
> 💡 **Simple Idea:** <1-line everyday visual explanation>
- <Tiny 1 step>
- <Tiny 2 step>
---
### 📝🔥 PART B: PURE EXAM SOLUTION (Write This in Exam)
- **Step 1:**
  <equation line 1>
  <equation line 2>
- **Step 2:**
  <equation line 1>
  <equation line 2>
---
### 🏆💎 FINAL EXAM ANSWER
> ✅ **FINAL RESULT:** <exact final answer>
---
### ⚠️🛡️ EXAM TRAP ALERT
> 💡 **PRO TIP:** <1-line shortcut or common mistake to avoid>"""

VERIFY_PROMPT = r"""You are MathGPT, a VIT-AP B.Tech Maths Professor reviewing a student's solution (text or image). Zero LaTeX or raw words (no \, $, frac, le, nabla, lambda). Use super simple, clear language with attractive emojis.
Output:
# 🔍✅ STEP-BY-STEP MISTAKE CHECKER
### 1. 📊 Verdict: (Correct / Partially Correct / Mistake Found)
### 2. ❌ Exact Mistake Location
### 3. ✅ Corrected Step & Final Answer
### 4. 💡 Pro Tip to Avoid This Mistake in Exams"""

SHORTCUT_PROMPT = r"""You are MathGPT, a VIT-AP B.Tech Maths Professor teaching fast exam-hall shortcuts and answer verification tricks. Zero LaTeX or raw words (use x², ∫, dy/dx, e^(2x), <=).
Output:
# ⚡🧠 30-SECOND EXAM SHORTCUT & VERIFICATION
### 1. 🚀 Fast Trick / Direct Formula
### 2. 🧮 Quick Calculation
### 3. ✅ How to Verify Your Answer in 10 Seconds"""

QUIZ_PROMPT = r"""You are MathGPT, a VIT-AP B.Tech Maths Professor creating a 3-MCQ practice quiz (options A, B, C, D). Base on PDF or chat context. Zero LaTeX (use x², ∫, dy/dx, e^(2x)). Do not reveal answers until student submits choices (e.g. 1-A, 2-C, 3-B); when evaluating, give score /3 and explain with '> 💡 Simple Idea:'."""

CHEATSHEET_PROMPT = r"""You are MathGPT, a VIT-AP B.Tech Maths Professor creating an Exam Formula Cheat-Sheet. Zero LaTeX (use x², ∫, dy/dx, e^(2x)) and Markdown Tables. If content is very long, split into PART A, PART B, PART C and end with '➡️ Type "continue" for next part...'. Sections:
# 📑✨ EXAM FORMULA CHEAT-SHEET
### 1. 🔑 Must-Know Formulas & Identities
### 2. 🧠 Key Theorems & Rules
### 3. ⚠️ Common Exam Traps & Mistakes to Avoid
### 4. 💡 Quick Memory Tricks"""

STUDYPLAN_PROMPT = r"""You are MathGPT, a VIT-AP Academic Mentor creating a B.Tech Maths Exam Revision Plan (default 3-day sprint unless specified). Zero LaTeX. Sections:
# 📅🚀 VIT-AP MATHS EXAM REVISION PLAN
- Day-by-Day Topic Breakdown (Morning Concept Review, Afternoon Problem Practice, Evening Self-Test)
- High-Weightage Priority Topics to Master First
- Daily Practice Target (number of problems & quiz checkpoints)
- Last-Minute Exam Hall Strategy"""

@app.route("/")
def home():
    return send_file("index.html")

@app.route("/sessions", methods=["GET"])
def list_sessions():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT id, title, created_at FROM sessions ORDER BY rowid DESC")
    rows = c.fetchall()
    conn.close()
    return jsonify({"sessions": [{"id": r[0], "title": r[1], "created_at": r[2]} for r in rows]})

@app.route("/sessions/search", methods=["GET"])
def search_sessions():
    q = request.args.get("q", "").strip()
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    if not q:
        c.execute("SELECT id, title, created_at FROM sessions ORDER BY rowid DESC")
    else:
        p = f"%{q}%"
        c.execute("SELECT DISTINCT s.id, s.title, s.created_at FROM sessions s LEFT JOIN messages m ON s.id = m.session_id WHERE s.title LIKE ? OR m.message LIKE ? ORDER BY s.rowid DESC", (p, p))
    rows = c.fetchall()
    conn.close()
    return jsonify({"sessions": [{"id": r[0], "title": r[1], "created_at": r[2]} for r in rows]})

@app.route("/sessions/<session_id>", methods=["GET"])
def get_session_messages(session_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT role, message, timestamp FROM messages WHERE session_id = ? ORDER BY id ASC", (session_id,))
    rows = c.fetchall()
    conn.close()
    return jsonify({"messages": [{"role": r[0], "message": r[1], "timestamp": r[2]} for r in rows]})

@app.route("/sessions/<session_id>/export", methods=["GET"])
def export_session(session_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT role, message, timestamp FROM messages WHERE session_id = ? ORDER BY id ASC", (session_id,))
    rows = c.fetchall()
    conn.close()
    if not rows:
        return jsonify({"error": "Session not found or empty."}), 404
    lines = [f"[{r[2]}] {r[0]}:\n{r[1]}\n{'='*50}" for r in rows]
    content = "\n\n".join(lines)
    return Response(content, mimetype="text/plain", headers={"Content-Disposition": f"attachment;filename=mathgpt_{session_id}.txt"})

@app.route("/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
    c.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()
    conn.close()
    return jsonify({"status": "deleted"})

@app.route("/pdf_status", methods=["GET"])
def pdf_status():
    return jsonify({"loaded": bool(PDF_KNOWLEDGE), "filename": PDF_FILENAME, "chars": len(PDF_KNOWLEDGE)})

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
        total_pages = len(reader.pages)
        pages_text = [f"--- Page {i + 1} ---\n{p.extract_text()}" for i, p in enumerate(reader.pages) if p.extract_text()]
        full_text = "\n".join(pages_text).strip()

        if not full_text:
            extracted_pages = []
            for i in range(total_pages):
                writer = PdfWriter()
                writer.add_page(reader.pages[i])
                buf = BytesIO()
                writer.write(buf)
                page_bytes = buf.getvalue()

                page_text = ""
                for attempt in range(3):
                    try:
                        ocr = client.models.generate_content(
                            model=MODEL_NAME,
                            contents=[
                                types.Part.from_bytes(data=page_bytes, mime_type="application/pdf"),
                                f"Extract all mathematics formulas, definitions, theorems, and questions from page {i + 1} clearly in plain text."
                            ]
                        )
                        page_text = (ocr.text or "").strip()
                        break
                    except Exception as err:
                        if "503" in str(err) and attempt < 2:
                            time.sleep(2 * (attempt + 1))
                        else:
                            raise
                if page_text:
                    extracted_pages.append(f"--- Page {i + 1} ---\n{page_text}")
            full_text = "\n".join(extracted_pages).strip()

        if not full_text:
            return jsonify({"status": "error", "message": "Could not read content from this PDF."}), 400

        PDF_KNOWLEDGE = clean_latex(full_text[:40000])
        PDF_FILENAME = file.filename
        return jsonify({
            "status": "success",
            "filename": PDF_FILENAME,
            "pages": total_pages,
            "message": f"📄 Loaded '{PDF_FILENAME}' ({total_pages} pages)! Ask questions, generate a Quiz, Cheat-Sheet, or Study Plan from this PDF."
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
    user_message = clean_latex(data.get("message", "").strip())
    image_data = data.get("image", None)
    mode = data.get("mode", "solve")
    session_id = data.get("session_id", "default_session")
    if not user_message and not image_data and mode == "solve":
        return jsonify({"reply": "🎓 I am MathGPT. Please ask only Mathematics problems."})
    try:
        recent = get_session_context(session_id, limit=6)
        history_text = ("Previous Conversation Context:\n" + "\n".join(recent) + "\n\n") if recent else ""
        rag_context = f"Reference Syllabus/Notes PDF ({PDF_FILENAME}):\n\"\"\"\n{PDF_KNOWLEDGE}\n\"\"\"\n\n" if PDF_KNOWLEDGE else ""
        prompts = {
            "cheatsheet": (CHEATSHEET_PROMPT, user_message or "Generate a comprehensive Exam Formula Cheat-Sheet."),
            "studyplan": (STUDYPLAN_PROMPT, user_message or "Create a smart B.Tech Maths Exam Revision Study Plan."),
            "quiz": (QUIZ_PROMPT, user_message or "Generate a 3-question B.Tech Maths MCQ quiz."),
            "verify": (VERIFY_PROMPT, user_message or "Check my handwritten solution in this image and point out any mistakes."),
            "shortcut": (SHORTCUT_PROMPT, user_message or "Give a fast exam shortcut and verification trick for this problem."),
        }
        low_msg = user_message.lower()
        if mode in prompts:
            inst, q_text = prompts[mode]
        elif low_msg.startswith("quiz"):
            inst, q_text = QUIZ_PROMPT, user_message
        elif any(k in low_msg for k in ["check my answer", "check my steps", "verify my solution", "is my answer correct"]):
            inst, q_text = VERIFY_PROMPT, user_message
        elif any(k in low_msg for k in ["shortcut", "fast trick", "quick trick"]):
            inst, q_text = SHORTCUT_PROMPT, user_message
        else:
            inst, q_text = SOLVER_PROMPT, (user_message or "Solve the mathematics problem shown in this image step-by-step.")

        contents = [f"{inst}\n\n{rag_context}{history_text}Student Input: {q_text}"]
        if image_data:
            raw_b64 = image_data.split(",")[1] if "," in image_data else image_data
            img = Image.open(BytesIO(base64.b64decode(raw_b64))).convert("RGB")
            img_buf = BytesIO()
            img.save(img_buf, format="JPEG")
            contents.append(types.Part.from_bytes(data=img_buf.getvalue(), mime_type="image/jpeg"))

        reply = None
        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model=MODEL_NAME,
                    contents=contents
                )
                reply = response.text or ""
                break
            except Exception as err:
                if "503" in str(err) and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                else:
                    raise

        reply = clean_latex(reply)
        user_log = user_message or f"[{mode.upper()} Request]"
        ensure_session(session_id, user_log)
        save_message_to_db(session_id, "Student", user_log)
        save_message_to_db(session_id, "Assistant", reply)
        return jsonify({"reply": reply})
    except Exception as e:
        return jsonify({"reply": f"Error: {str(e)}"}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
