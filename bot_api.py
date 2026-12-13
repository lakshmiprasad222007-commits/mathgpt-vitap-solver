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

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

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
        "y_c": "CF", "Y_c": "CF", "y_p": "PI", "Y_p": "PI",
        "C_1": "C₁", "C_2": "C₂", "C_3": "C₃",
        "^-1": "⁻¹", "^0": "⁰", "^2": "²", "^3": "³", "^4": "⁴",
        "^5": "⁵", "^6": "⁶", "^7": "⁷", "^8": "⁸", "^9": "⁹", "^n": "ⁿ"
    }.items():
        text = text.replace(k, v)

    text = re.sub(r"\b5th[- ]?(class|grade|standard)?\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(1st|2nd|3rd|4th|6th|7th|8th|9th|10th)[- ]?(class|grade|standard)\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(school|kid|kids|child|children)\b", "", text, flags=re.IGNORECASE)

    text = text.replace("\\", "")
    text = re.sub(r" {2,}", " ", text)
    return text.strip()

def _build_svg_diagram(q_low):
    if "triple integral" in q_low or "cone" in q_low:
        title = "Visual Diagram: Triple Integral Region (Cone & Plane)"
        lines_svg = """
          <polygon points="330,45 190,185 470,185" fill="#e0aa6b" fill-opacity="0.35" stroke="#6b3e12" stroke-width="2.5"/>
          <line x1="150" y1="45" x2="510" y2="45" stroke="#b87a3d" stroke-width="2.2" stroke-dasharray="6,4"/>
          <text x="518" y="49" fill="#1c130c" font-size="12" font-weight="bold">z = 2</text>
          <text x="478" y="189" fill="#1c130c" font-size="12">Cone</text>
        """
    elif "lagrange" in q_low or "extreme" in q_low:
        title = "Visual Diagram: Function Curve & Constraint"
        lines_svg = """
          <path d="M 160,185 Q 330,35 500,185" fill="none" stroke="#6b3e12" stroke-width="2.6"/>
          <line x1="160" y1="165" x2="500" y2="65" stroke="#b87a3d" stroke-width="2.2" stroke-dasharray="6,4"/>
          <circle cx="330" cy="115" r="5" fill="#991b1b"/>
          <text x="342" y="112" fill="#991b1b" font-size="12" font-weight="bold">Extreme Point</text>
        """
    else:
        title = "Visual Diagram: Solution Trajectory & Base Curve"
        lines_svg = """
          <path d="M 150,175 C 240,155 340,110 510,45" fill="none" stroke="#6b3e12" stroke-width="2.6"/>
          <path d="M 150,190 C 260,175 360,145 510,95" fill="none" stroke="#b87a3d" stroke-width="2.2" stroke-dasharray="6,4"/>
          <text x="380" y="55" fill="#6b3e12" font-size="12" font-weight="bold">y(x) Curve</text>
          <text x="380" y="112" fill="#8c4d14" font-size="12">Base Curve</text>
        """
    return (
        f'<svg viewBox="0 0 660 230" width="100%" style="max-width:660px;background:#fbf7f2;border:1px solid #d9a46c;border-radius:10px;display:block;margin:8px 0;">'
        f'<text x="330" y="22" text-anchor="middle" fill="#1c130c" font-size="13" font-weight="bold">{title}</text>'
        f'<line x1="90" y1="200" x2="610" y2="200" stroke="#8c7a6b" stroke-width="1.2"/>'
        f'<line x1="90" y1="30" x2="90" y2="205" stroke="#8c7a6b" stroke-width="1.2"/>'
        f'{lines_svg}'
        f'</svg>'
    )

def build_diagram_data_uri(question_text, reply_text):
    q_low = (question_text or "").lower()
    if not HAS_MATPLOTLIB:
        return _build_svg_diagram(q_low)

    fig, ax = plt.subplots(figsize=(7.6, 3.6), dpi=150)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#fbf7f2")

    bronze_dark = "#6b3e12"
    bronze_mid = "#b87a3d"
    bronze_light = "#e0aa6b"
    ink_dark = "#1c130c"

    try:
        if "triple integral" in q_low or "cone" in q_low:
            z = np.linspace(0, 2, 100)
            r_cone = z
            ax.plot(r_cone, z, color=bronze_dark, lw=2.4, label="Cone boundary r = z")
            ax.plot(-r_cone, z, color=bronze_dark, lw=2.4)
            ax.axhline(2.0, color=bronze_mid, lw=2.2, ls="--", label="Top plane z = 2")
            ax.fill_betweenx(z, -r_cone, r_cone, color=bronze_light, alpha=0.35, label="Integration Region")
            ax.set_title("Visual Diagram: Triple Integral Region (Cone & Plane)", color=ink_dark, fontsize=11, fontweight="bold")
            ax.set_xlabel("Radial / X-axis", color=ink_dark, fontsize=9)
            ax.set_ylabel("Z-axis", color=ink_dark, fontsize=9)
            ax.set_xlim(-2.6, 2.6)
            ax.set_ylim(-0.2, 2.5)
        elif "lagrange" in q_low or "extreme" in q_low:
            t = np.linspace(-1.5, 2.2, 200)
            f_curve = t ** 2 + 0.4
            constraint = 1.5 - 0.5 * t
            ax.plot(t, f_curve, color=bronze_dark, lw=2.4, label="Objective Function f(x)")
            ax.plot(t, constraint, color=bronze_mid, lw=2.2, ls="--", label="Constraint Line")
            ax.scatter([0.6], [0.76], color="#991b1b", s=55, zorder=5, label="Extreme Point")
            ax.set_title("Visual Diagram: Function Curve & Constraint", color=ink_dark, fontsize=11, fontweight="bold")
            ax.set_xlabel("x", color=ink_dark, fontsize=9)
            ax.set_ylabel("Value", color=ink_dark, fontsize=9)
        elif "integral" in q_low or "area" in q_low:
            x = np.linspace(0, 2.5, 200)
            y1 = np.clip(x, 0, 2.5)
            y2 = np.zeros_like(x)
            ax.plot(x, y1, color=bronze_dark, lw=2.4, label="Upper / Boundary Curve")
            ax.plot(x, y2, color=bronze_mid, lw=2.0, label="Base Axis y = 0")
            ax.fill_between(x, y2, y1, color=bronze_light, alpha=0.38, label="Bounded Region")
            ax.set_title("Visual Diagram: Bounded Integration Region", color=ink_dark, fontsize=11, fontweight="bold")
            ax.set_xlabel("x", color=ink_dark, fontsize=9)
            ax.set_ylabel("y", color=ink_dark, fontsize=9)
        else:
            x = np.linspace(-1.2, 1.4, 250)
            cf = 0.8 * np.exp(0.7 * x) - 0.5 * np.exp(-0.6 * x)
            pi = 0.35 * np.exp(1.1 * x)
            sol = cf + pi
            ax.plot(x, cf, color=bronze_mid, lw=2.0, ls="--", label="Base Curve")
            ax.plot(x, pi, color="#9a4e16", lw=2.0, ls=":", label="Particular Term")
            ax.plot(x, sol, color=bronze_dark, lw=2.6, label="y(x) Solution")
            ax.set_title("Visual Diagram: Solution Curves", color=ink_dark, fontsize=11, fontweight="bold")
            ax.set_xlabel("x", color=ink_dark, fontsize=9)
            ax.set_ylabel("y(x)", color=ink_dark, fontsize=9)

        ax.axhline(0, color="#8c7a6b", lw=0.9)
        ax.axvline(0, color="#8c7a6b", lw=0.9)
        ax.grid(True, linestyle=":", alpha=0.4, color="#b89f82")
        ax.tick_params(colors=ink_dark, labelsize=8.5)
        for spine in ax.spines.values():
            spine.set_color(bronze_mid)
            spine.set_linewidth(1.1)
        ax.legend(loc="best", fontsize=8, frameon=True, facecolor="#ffffff", edgecolor=bronze_mid)

        buf = BytesIO()
        plt.tight_layout()
        plt.savefig(buf, format="png", dpi=150)
        plt.close(fig)
        b64_img = base64.b64encode(buf.getvalue()).decode("utf-8")
        return f'<img src="data:image/png;base64,{b64_img}" alt="Visual Diagram" style="max-width:100%;height:auto;border:1px solid #d9a46c;border-radius:10px;display:block;margin:8px 0;" />'
    except Exception:
        plt.close(fig)
        return _build_svg_diagram(q_low)

init_db()

SOLVER_PROMPT = r"""You are MathGPT, the easiest, clearest AI Mathematics Tutor for B.Tech students. Prioritize uploaded PDF methods/formulas if provided.
Rules:
1. Only answer Maths or uploaded PDF requests (including "continue", "next", "part b", "telugu lo cheppu", "shortcut", "check my answer"). Else reply ONLY: "🎓 I am MathGPT. Please ask only Mathematics problems."
1A. For "give questions only" / PDF question extraction without answers, output ONLY clean numbered questions in plain normal math.
2. STRICTLY ZERO LATEX OR RAW CODE WORDS: NEVER output \, $, ~, ~~~, \frac, frac{}, \int, \text, \cdot, \le, le, \ge, ge, nabla, lambda, delta, langle, rangle, dots, iiint, bar{}, or \,. Always write clean readable math: x², x³, dy/dx, <=, >=, !=, √(2), (1)/(2), ∫, π, θ, e^(2x), cos(2x), C₁, C₂.
3. VIT-AP exam methods only: Linear DE -> divide by coeff of dy/dx to get dy/dx + P·y = Q, IF = e^(∫ P dx), y × IF = ∫ (Q × IF) dx + C. Second-order cos(ax)/sin(ax) -> D² = -a², multiply top & bottom by conjugate.
4. STRUCTURE & STYLE RULES:
   - FORMULAS USED IN THIS SUM: Include a neat Markdown table showing Tag, Formula Name, and Exact Formula for the sum.
   - PART A: BABY-STEP SOLUTION (FOR LEARNING): Explain in ultra-simple, crystal-clear everyday action steps with tiny numbers so anyone grasps every move immediately. STRICTLY NO THEORY WORDS in Part A — do NOT write "auxiliary equation", "complementary function", "particular integral", "failure rule", "5th", "4th", "2nd", "class", "grade", "school", "kid", or "child". Talk only about simple everyday actions and numbers!
   - PART B: PURE EXAM SOLUTION (NO THEORY — DIRECT EXAM STEPS): Show ONLY clean exam problem-solving steps in plain math without extra theory talk.
   - FINAL ANSWER IN SPECIAL BOX: Put the final answer inside a dedicated special box blockquote at the end.
   - If the student asks for Telugu ("telugu lo cheppu" / "explain in telugu"), write Part A in easy Telugu-English mix while keeping Part B clean exam steps.
   - Put EVERY equation on its own new line.
5. BATCH / MULTIPLE QUESTIONS RULE (MINIMUM 10 QUESTIONS PER PART):
   - When asked to solve multiple questions, solve 10 questions per part and end with '➡️ Type "continue" for next part...' if more remain.
6. OUTPUT FORMAT:

# 🚀✨ VIT-AP MATHS SOLVER ✨🚀
Hi! I'm your AI Mathematics Assistant. Let's solve this step by step.

> 🎯 **QUESTION:** <question>

### 📚💎 FORMULAS USED IN THIS SUM
| 🎨 Tag | 📌 Formula Name | 🧮 Exact Formula |
| :--- | :--- | :--- |
| 🟢 RULE 1 | <Formula 1 Name> | <Exact Formula 1> |
| 🔵 RULE 2 | <Formula 2 Name> | <Exact Formula 2> |

### 🎨📊 VISUAL DIAGRAM
<short 1-line diagram caption; diagram image will appear right below>

### ⚡ PART A: BABY-STEP SOLUTION (FOR LEARNING)
- **Step 1:**
  <super-easy action step 1 without theory jargon>
  <equation line>
- **Step 2:**
  <super-easy action step 2 without theory jargon>
  <equation line>

### 📝🔥 PART B: PURE EXAM SOLUTION (NO THEORY — DIRECT EXAM STEPS)
- **Step 1:**
  <clean exam step 1 equation>
- **Step 2:**
  <clean exam step 2 equation>

### 📦 FINAL ANSWER BOX
> ✅ **FINAL ANSWER:** <exact final answer>"""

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
        is_solver = False
        if mode in prompts:
            inst, q_text = prompts[mode]
        elif low_msg.startswith("quiz"):
            inst, q_text = QUIZ_PROMPT, user_message
        elif any(k in low_msg for k in ["check my answer", "check my steps", "verify my solution", "is my answer correct"]):
            inst, q_text = VERIFY_PROMPT, user_message
        elif any(k in low_msg for k in ["shortcut", "fast trick", "quick trick"]):
            inst, q_text = SHORTCUT_PROMPT, user_message
        else:
            is_solver = True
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
        if is_solver:
            img_tag = build_diagram_data_uri(q_text, reply)
            if img_tag:
                updated, count = re.subn(
                    r"(###\s*[^\n]*VISUAL DIAGRAM[^\n]*\n)",
                    r"\1\n" + img_tag + "\n\n",
                    reply,
                    count=1,
                    flags=re.IGNORECASE
                )
                reply = updated if count > 0 else f"{reply}\n\n{img_tag}"

        user_log = user_message or f"[{mode.upper()} Request]"
        ensure_session(session_id, user_log)
        save_message_to_db(session_id, "Student", user_log)
        save_message_to_db(session_id, "Assistant", reply)
        return jsonify({"reply": reply})
    except Exception as e:
        return jsonify({"reply": f"Error: {str(e)}"}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
