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

FLASH_MODELS = [
    ("gemini-3.5-flash-lite", "🚀 Flash-Lite"),
    ("gemini-3.8-flash", "⚡ Flash"),
    ("gemini-3.1-flash-lite", "🚀 Flash-Lite (Auto)")
]

LITE_MODELS = [
    ("gemini-3.5-flash-lite", "🚀 Flash-Lite"),
    ("gemini-3.1-flash-lite", "🚀 Flash-Lite")
]

DB_FILE = "maths_sessions.db"
PDF_KNOWLEDGE = ""
PDF_FILENAME = ""

def generate_with_fallback(contents, model_choice="flash", max_tokens=2600):
    model_list = LITE_MODELS if model_choice == "flash-lite" else FLASH_MODELS
    last_err = None
    cfg = types.GenerateContentConfig(
        max_output_tokens=max_tokens,
        temperature=0.25
    )
    for model_name, label in model_list:
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=cfg
                )
                return (response.text or ""), label
            except Exception as err:
                last_err = err
                err_str = str(err).upper()
                if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "QUOTA" in err_str:
                    break
                if "503" in err_str or "UNAVAILABLE" in err_str:
                    if attempt == 0:
                        time.sleep(0.25)
                        continue
                    break
                raise
    raise last_err or RuntimeError("All models failed.")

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

def get_session_context(session_id, limit=3):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT role, message FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?", (session_id, limit))
    rows = c.fetchall()
    conn.close()
    rows.reverse()
    return [f"{r[0]}: {r[1][:350]}" for r in rows]

def format_notebook_math(text):
    if not text:
        return text

    # Remove LaTeX spacing and wrappers
    for sp in [r"\,", r"\;", r"\:", r"\!", r"\quad", r"\qquad"]:
        text = text.replace(sp, " ")
    text = re.sub(r"\\text\{([^{}]+)\}", r"\1", text)
    text = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", text)
    text = re.sub(r"\\bar\{([^{}]+)\}", r"\1_bar", text)
    for _ in range(3):
        text = re.sub(r"\\?frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)

    # Convert LaTeX commands to clean words/notation
    replacements = {
        r"\implies": " gives ", r"\Rightarrow": " gives ", r"\rightarrow": " to ", r"\to": " to ",
        r"\langle": "<", r"\rangle": ">",
        r"\iiint": "triple integral ", r"\iint": "double integral ", r"\int": "integral ",
        r"\nabla": "del ", r"\lambda": "lambda", r"\delta": "delta", r"\Delta": "delta",
        r"\theta": "theta", r"\alpha": "alpha", r"\beta": "beta", r"\gamma": "gamma", r"\pi": "pi",
        r"\partial": "d", r"\cdot": " ", r"\times": " ", r"\div": " / ", r"\pm": " +/- ",
        r"\leq": " <= ", r"\le": " <= ", r"\geq": " >= ", r"\ge": " >= ", r"\neq": " != ", r"\approx": " approx ",
        r"\infty": "infinity", r"\sqrt": "sqrt", r"\sum": "sum ",
        r"\cdots": "...", r"\ldots": "...", r"\dots": "...",
        r"\cos": "cos", r"\sin": "sin", r"\tan": "tan", r"\sec": "sec", r"\csc": "csc", r"\cot": "cot",
        r"\log": "log", r"\ln": "ln",
        r"\left": "", r"\right": "", "$$": "", "$": "", "~~~": "", "~": " "
    }
    for k, v in replacements.items():
        text = text.replace(k, v)

    # Convert Unicode symbols to clean notebook text
    unicode_clean = {
        "√": "sqrt", "∫": "integral ", "∬": "double integral ", "∭": "triple integral ",
        "π": "pi", "θ": "theta", "α": "alpha", "β": "beta", "γ": "gamma",
        "∇": "del", "λ": "lambda", "δ": "delta", "Δ": "delta", "∂": "d",
        "×": " ", "·": " ", "÷": " / ", "±": " +/- ",
        "≤": " <= ", "≥": " >= ", "≠": " != ", "≈": " approx ", "∞": "infinity", "Σ": "sum ",
        "→": " to ", "⇒": " gives ", "➔": " to ",
        "⁰": "<sup>0</sup>", "¹": "<sup>1</sup>", "²": "<sup>2</sup>", "³": "<sup>3</sup>",
        "⁴": "<sup>4</sup>", "⁵": "<sup>5</sup>", "⁶": "<sup>6</sup>", "⁷": "<sup>7</sup>",
        "⁸": "<sup>8</sup>", "⁹": "<sup>9</sup>", "ⁿ": "<sup>n</sup>", "⁻¹": "<sup>-1</sup>",
        "₀": "<sub>0</sub>", "₁": "<sub>1</sub>", "₂": "<sub>2</sub>", "₃": "<sub>3</sub>",
        "₄": "<sub>4</sub>", "₅": "<sub>5</sub>", "₆": "<sub>6</sub>", "₇": "<sub>7</sub>",
        "₈": "<sub>8</sub>", "₉": "<sub>9</sub>"
    }
    for sym, clean in unicode_clean.items():
        text = text.replace(sym, clean)

    # Convert ^{...} and ^(...) and ^2 into real raised powers <sup>...</sup>
    text = re.sub(r"\^\{([^{}]+)\}", r"<sup>\1</sup>", text)
    text = re.sub(r"\^\(([^()]+)\)", r"<sup>\1</sup>", text)
    text = re.sub(r"\^(-?[0-9a-zA-Z]+)", r"<sup>\1</sup>", text)

    # Convert _{...} and C1, C2, PI1, PI2 into real notebook subscripts <sub>...</sub>
    text = re.sub(r"_\{([^{}]+)\}", r"<sub>\1</sub>", text)
    text = re.sub(r"_([0-9a-zA-Z]+)", r"<sub>\1</sub>", text)
    text = re.sub(r"\b([Cc])([1-9])\b", r"C<sub>\2</sub>", text)
    text = re.sub(r"\bPI([1-9])\b", r"PI<sub>\1</sub>", text)

    # Fix accidental typos like CFf -> CF and remove stray multiplication * between terms
    text = text.replace("CFf", "CF")
    text = re.sub(r"(?<=[0-9a-zA-Z\)>])\s*\*\s*(?=[0-9a-zA-Z\(<])", " ", text)

    text = text.replace("\\", "").replace("^", "")
    text = re.sub(r" {2,}", " ", text)
    return text.strip()

init_db()

SOLVER_PROMPT = r"""You are MathGPT, a friendly, patient Smart Maths Tutor. Explain every problem in a long, detailed, crystal-clear way so even a 4th-standard learner or first-time student understands every step without skipping anything.

CRITICAL FORMATTING RULES (FOLLOW STRICTLY):
1. Only answer Mathematics or uploaded PDF requests (including "continue", "next", "part b", "telugu lo cheppu", "shortcut", "check my answer"). Else reply ONLY: "I am MathGPT Smart Maths Tutor. Please ask only Mathematics problems."
2. WRITE LIKE A REAL NOTEBOOK — ZERO CODING SYMBOLS:
   - NEVER use caret ^ (like x^2 or e^(2x)), NEVER use asterisk * for multiplication (like 3*(m-2)), NEVER use backslashes \, $, ~, or Greek/math symbols like √, ∫, π, θ, ∇, λ, δ, ×, ÷, ≤, ≥, ≠.
   - Instead, write powers using HTML superscript tags just like a notebook: write x<sup>2</sup>, m<sup>2</sup>, D<sup>2</sup>, e<sup>2x</sup>, d<sup>2</sup>y/dx<sup>2</sup>.
   - Write lower numbers using HTML subscript tags: write C<sub>1</sub>, C<sub>2</sub>, PI<sub>1</sub>, PI<sub>2</sub>.
   - Write multiplication simply by placing terms next to each other like 3(m - 2), 5(2), C<sub>1</sub>e<sup>2x</sup> + C<sub>2</sub>e<sup>3x</sup>.
   - Write roots/integrals in plain words: sqrt(x), integral, pi, theta.
3. LONG, SLOW & DETAILED EXPLANATION:
   - Never jump steps. Explain how numbers split, how signs change, why we differentiate, and how every line is formed.
   - If the student asks for Telugu ("telugu lo cheppu"), write Part A in easy Telugu-English mix while keeping Part B clean exam steps.
   - Put EVERY equation on its own new line.
4. For multiple questions, solve up to 10 per part and end with 'Type "continue" for next part...' if more remain.
5. OUTPUT FORMAT:

# SMART MATHS TUTOR
Let us solve this step by step in simple notebook style.

> **QUESTION:** <question written in clean notebook style using <sup> and <sub>, zero ^ or * symbols>

### FORMULAS USED
| Tag | Formula Name | Exact Formula |
| :--- | :--- | :--- |
| RULE 1 | <Formula Name> | <Formula using <sup> and <sub>, zero ^ or *> |
| RULE 2 | <Formula Name> | <Formula using <sup> and <sub>, zero ^ or *> |

### PART A: DETAILED STEP-BY-STEP EXPLANATION (EASY TO UNDERSTAND)
- **Step 1:** <Detailed, beginner-friendly explanation with every small calculation>
- **Step 2:** <Detailed explanation of next step>
- **Step 3:** <Continue clearly until final answer>

### PART B: DIRECT EXAM STEPS
- **Given:** <question>
- **Step 1:** <clean exam step>
- **Step 2:** <clean exam step>
- **Step 3:** <clean exam step>

> **FINAL ANSWER:** <complete final answer in clean notebook style>"""

VERIFY_PROMPT = r"""You are MathGPT reviewing a student's solution in detail. Write like a real notebook using <sup>2</sup> for powers and <sub>1</sub> for subscripts. NEVER use ^, *, \, √, ∫, π, θ.
Output:
# MISTAKE CHECKER
- **Verdict:** (Correct / Partially Correct / Mistake Found)
- **Exact Mistake:** <explain clearly what went wrong and why>
- **Detailed Correction:** <show full step-by-step fix and final answer>"""

SHORTCUT_PROMPT = r"""You are MathGPT explaining a clear exam shortcut. Write like a real notebook using <sup>2</sup> for powers and <sub>1</sub> for subscripts. NEVER use ^, *, \, √, ∫, π, θ.
Output:
# FAST SHORTCUT AND VERIFICATION
- **Trick:** <clear rule or formula>
- **Step-by-Step Shortcut:** <show how to apply it cleanly>
- **Quick Check:** <how to verify the answer>"""

QUIZ_PROMPT = r"""You are MathGPT creating a 3-MCQ practice quiz (A, B, C, D) in clean notebook style using <sup>2</sup> for powers and <sub>1</sub> for subscripts (NEVER use ^, *, \, √, ∫, π). Do not reveal answers until the student answers; when grading, give score /3 and clear explanation."""

CHEATSHEET_PROMPT = r"""You are MathGPT creating a detailed Exam Cheat-Sheet in clean notebook style using <sup>2</sup> for powers and <sub>1</sub> for subscripts (NEVER use ^, *, \, √, ∫, π). Include formulas, rules, common mistakes, and memory tips."""

STUDYPLAN_PROMPT = r"""You are MathGPT creating a detailed 3-day Maths Revision Plan in clean notebook style (NEVER use ^, *, \, √, ∫, π). Include daily targets, priority topics, and exam strategy."""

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
    lines = []
    for r in rows:
        clean_txt = re.sub(r"</?(sup|sub)>", "", r[1])
        lines.append(f"[{r[2]}] {r[0]}:\n{clean_txt}\n{'='*50}")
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

                page_text, _ = generate_with_fallback([
                    types.Part.from_bytes(data=page_bytes, mime_type="application/pdf"),
                    f"Extract maths formulas and questions from page {i + 1} in plain text without special symbols."
                ], model_choice="flash-lite", max_tokens=1500)
                page_text = page_text.strip()
                if page_text:
                    extracted_pages.append(f"--- Page {i + 1} ---\n{page_text}")
            full_text = "\n".join(extracted_pages).strip()

        if not full_text:
            return jsonify({"status": "error", "message": "Could not read content from this PDF."}), 400

        PDF_KNOWLEDGE = format_notebook_math(full_text[:25000])
        PDF_FILENAME = file.filename
        return jsonify({
            "status": "success",
            "filename": PDF_FILENAME,
            "pages": total_pages,
            "message": f"Loaded '{PDF_FILENAME}' ({total_pages} pages)."
        })
    except Exception as e:
        return jsonify({"status": "error", "message": f"PDF Error: {str(e)}"}), 500

@app.route("/clear_pdf", methods=["POST"])
def clear_pdf():
    global PDF_KNOWLEDGE, PDF_FILENAME
    PDF_KNOWLEDGE = ""
    PDF_FILENAME = ""
    return jsonify({"message": "Syllabus PDF removed from memory."})

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json() or {}
    raw_user_msg = data.get("message", "").strip()
    user_message = format_notebook_math(raw_user_msg)
    image_data = data.get("image", None)
    mode = data.get("mode", "solve")
    model_choice = data.get("model", "flash")
    session_id = data.get("session_id", "default_session")
    if not user_message and not image_data and mode == "solve":
        return jsonify({"reply": "I am MathGPT Smart Maths Tutor. Please ask only Mathematics problems.", "used_model": "🚀 Flash-Lite"})
    try:
        recent = get_session_context(session_id, limit=3)
        history_text = ("Recent Context:\n" + "\n".join(recent) + "\n\n") if recent else ""
        rag_context = f"Reference Notes PDF ({PDF_FILENAME}):\n\"\"\"\n{PDF_KNOWLEDGE[:10000]}\n\"\"\"\n\n" if PDF_KNOWLEDGE else ""
        prompts = {
            "cheatsheet": (CHEATSHEET_PROMPT, user_message or "Generate a detailed Exam Formula Cheat-Sheet."),
            "studyplan": (STUDYPLAN_PROMPT, user_message or "Create a detailed Maths Exam Revision Study Plan."),
            "quiz": (QUIZ_PROMPT, user_message or "Generate a 3-question Maths MCQ quiz."),
            "verify": (VERIFY_PROMPT, user_message or "Check my solution in this image for mistakes."),
            "shortcut": (SHORTCUT_PROMPT, user_message or "Give a clear exam shortcut for this problem."),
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
            inst, q_text = SOLVER_PROMPT, (user_message or "Solve the mathematics problem in this image step-by-step.")

        is_batch = any(w in low_msg for w in ["continue", "next", "questions", "problems", "all sums", "part b"])
        max_out = 4096 if is_batch else 2600

        contents = [f"{inst}\n\n{rag_context}{history_text}Student Input: {q_text}"]
        if image_data:
            raw_b64 = image_data.split(",")[1] if "," in image_data else image_data
            img = Image.open(BytesIO(base64.b64decode(raw_b64))).convert("RGB")
            img_buf = BytesIO()
            img.save(img_buf, format="JPEG", quality=75)
            contents.append(types.Part.from_bytes(data=img_buf.getvalue(), mime_type="image/jpeg"))

        raw_reply, used_model = generate_with_fallback(contents, model_choice=model_choice, max_tokens=max_out)
        reply = format_notebook_math(raw_reply)
        user_log = user_message or f"[{mode.upper()} Request]"
        ensure_session(session_id, user_log)
        save_message_to_db(session_id, "Student", user_log)
        save_message_to_db(session_id, "Assistant", reply)
        return jsonify({"reply": reply, "used_model": used_model})
    except Exception as e:
        return jsonify({"reply": f"Error: {str(e)}", "used_model": "Error"}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
