import os, base64, time, re, json
from datetime import datetime
from io import BytesIO
from PIL import Image
from pypdf import PdfReader, PdfWritesr
from flask import Flask, request, jsonify, send_file, Response, stream_with_context
from flask_cors import CORS
from dotenv import load_dotenv
from google import genai
from google.genai import types
from supabase import create_client, Client

load_dotenv()
app = Flask(__name__)
CORS(app)
client = genai.Client(api_key=(os.getenv("GEMINI_API_KEY") or "").strip())

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").strip()
SUPABASE_KEY = (os.getenv("SUPABASE_KEY") or "").strip()
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY) if (SUPABASE_URL and SUPABASE_KEY) else None

BT = "`" * 3

FLASH_MODELS = [
    ("gemini-3.5-flash-lite", "🚀 Flash-Lite"),
    ("gemini-3.8-flash", "⚡ Flash"),
    ("gemini-3.1-flash-lite", "🚀 Flash-Lite (Auto)")
]

LITE_MODELS = [
    ("gemini-3.5-flash-lite", "🚀 Flash-Lite"),
    ("gemini-3.1-flash-lite", "🚀 Flash-Lite")
]

PDF_KNOWLEDGE = ""
PDF_FILENAME = ""

LEVEL_INSTRUCTIONS = {
    "foundation": (
        "LEVEL: FOUNDATION (SUPER SIMPLE). Explain even tough B.Tech/JEE problems like teaching a complete beginner. "
        "Use tiny real-life analogies, show every micro-calculation, and never skip a single arithmetic step."
    ),
    "btech": (
        "LEVEL: B.TECH UNIVERSITY EXAM. Keep PART A super clear with micro-steps and PART B formatted strictly "
        "like a full-marks 10-mark university exam answer sheet."
    ),
    "jee": (
        "LEVEL: JEE MAINS / COMPETITIVE. In PART A show the conceptual trick, and in PART B give the fastest "
        "30-second shortcut, option-elimination tip, and common exam trap to avoid."
    )
}

def generate_with_fallback(contents, model_choice="flash", max_tokens=2800):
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

def stream_with_fallback(contents, model_choice="flash", max_tokens=2800):
    model_list = LITE_MODELS if model_choice == "flash-lite" else FLASH_MODELS
    last_err = None
    cfg = types.GenerateContentConfig(
        max_output_tokens=max_tokens,
        temperature=0.25
    )
    for model_name, label in model_list:
        for attempt in range(2):
            try:
                stream = client.models.generate_content_stream(
                    model=model_name,
                    contents=contents,
                    config=cfg
                )
                yielded = False
                for chunk in stream:
                    text = getattr(chunk, "text", None) or ""
                    if text:
                        yielded = True
                        yield text, label
                if yielded:
                    return
                break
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

def get_current_user_id():
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer ") or not supabase:
        return None
    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return None
    try:
        res = supabase.auth.get_user(token)
        return res.user.id if (res and res.user) else None
    except Exception:
        return None

def ensure_session(session_id, first_message, user_id=None):
    if not supabase or not user_id:
        return
    try:
        res = supabase.table("sessions").select("id").eq("id", session_id).execute()
        if not res.data:
            title = (first_message[:34] + "...") if len(first_message) > 34 else first_message
            supabase.table("sessions").insert({
                "id": session_id,
                "user_id": user_id,
                "title": title.strip() or "New Maths Session"
            }).execute()
    except Exception as e:
        print("ensure_session error:", e)

def save_message_to_db(session_id, role, message, user_id=None):
    if not supabase or not user_id:
        return
    try:
        supabase.table("messages").insert({
            "session_id": session_id,
            "user_id": user_id,
            "role": role,
            "message": message
        }).execute()
    except Exception as e:
        print("save_message_to_db error:", e)

def get_session_context(session_id, limit=3, user_id=None):
    if not supabase or not user_id:
        return []
    try:
        res = (
            supabase.table("messages")
            .select("role, message")
            .eq("session_id", session_id)
            .eq("user_id", user_id)
            .order("id", desc=True)
            .limit(limit)
            .execute()
        )
        rows = res.data or []
        rows.reverse()
        return [f"{r['role']}: {r['message'][:350]}" for r in rows]
    except Exception as e:
        print("get_session_context error:", e)
        return []

def _clean_segment(text, preserve_spaces=False):
    for sp in [r"\,", r"\;", r"\:", r"\!", r"\quad", r"\qquad"]:
        text = text.replace(sp, " ")
    text = re.sub(r"\\text\{([^{}]+)\}", r"\1", text)
    text = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", text)
    text = re.sub(r"\\bar\{([^{}]+)\}", r"\1_bar", text)
    for _ in range(3):
        text = re.sub(r"\\?frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)

    replacements = {
        r"\implies": "→", r"\Rightarrow": "→", r"\rightarrow": "→", r"\to": "→",
        r"\langle": "<", r"\rangle": ">",
        r"\iiint": "∭", r"\iint": "∬", r"\int": "∫",
        r"\nabla": "∇", r"\lambda": "λ", r"\delta": "δ", r"\Delta": "Δ",
        r"\theta": "θ", r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\pi": "π",
        r"\partial": "d", r"\cdot": "×", r"\times": "×", r"\div": "÷", r"\pm": "±",
        r"\leq": "≤", r"\le": "≤", r"\geq": "≥", r"\ge": "≥", r"\neq": "≠", r"\approx": "≈",
        r"\infty": "∞", r"\sqrt": "√", r"\sum": "Σ",
        r"\cdots": "...", r"\ldots": "...", r"\dots": "...",
        r"\cos": "cos", r"\sin": "sin", r"\tan": "tan", r"\sec": "sec", r"\csc": "csc", r"\cot": "cot",
        r"\log": "log", r"\ln": "ln",
        r"\left": "", r"\right": "", "$$": "", "$": "", "~~~": "", "~": " "
    }
    for k, v in replacements.items():
        text = text.replace(k, v)

    word_fixes = {
        r"\bnabla\b": "∇", r"\blambda\b": "λ", r"\bdelta\b": "δ",
        r"\biiint\b": "∭", r"\biint\b": "∬", r"\blangle\b": "<",
        r"\brangle\b": ">", r"\bdots\b": "...", r"\ble\b": "≤", r"\bge\b": "≥",
    }
    for pattern, repl in word_fixes.items():
        text = re.sub(pattern, repl, text)

    text = re.sub(r"bar\{([^{}]+)\}", r"\1_bar", text)
    text = re.sub(r"\^\(([^()]+)\)", r"^\1", text)
    text = re.sub(r"\^\{([^{}]+)\}", r"^\1", text)
    text = re.sub(r"_\{([^{}]+)\}", r"_\1", text)

    ordered_replacements = [
        ("y_c", "CF"), ("Y_c", "CF"), ("y_p", "PI"), ("Y_p", "PI"),
        ("C_1", "C₁"), ("C_2", "C₂"), ("C_3", "C₃"),
        ("PI_1", "PI₁"), ("PI_2", "PI₂"),
        ("^-2x", "⁻²ˣ"), ("^-3x", "⁻³ˣ"), ("^-ax", "⁻ᵃˣ"), ("^-x", "⁻ˣ"),
        ("^2x", "²ˣ"), ("^3x", "³ˣ"), ("^4x", "⁴ˣ"), ("^ax", "ᵃˣ"), ("^mx", "ᵐˣ"),
        ("^-1", "⁻¹"), ("^0", "⁰"), ("^1", "¹"), ("^2", "²"), ("^3", "³"), ("^4", "⁴"),
        ("^5", "⁵"), ("^6", "⁶"), ("^7", "⁷"), ("^8", "⁸"), ("^9", "⁹"), ("^n", "ⁿ"), ("^x", "ˣ"),
        ("_1", "₁"), ("_2", "₂"), ("_3", "₃")
    ]
    for k, v in ordered_replacements:
        text = text.replace(k, v)

    text = re.sub(r"\b5th[- ]?(class|grade|standard)?\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(baby|kid|kids|child|children|school)\b", "", text, flags=re.IGNORECASE)

    text = text.replace("\\", "").replace("^", "")
    if not preserve_spaces:
        text = re.sub(r" {2,}", " ", text)
    return text

def clean_latex(text):
    if not text:
        return text
    parts = re.split(r"(" + BT + r"[\s\S]*?" + BT + r")", text)
    cleaned = []
    for part in parts:
        if part.startswith(BT + "graph"):
            cleaned.append(part)
        elif part.startswith(BT):
            cleaned.append(_clean_segment(part, preserve_spaces=True))
        else:
            cleaned.append(_clean_segment(part, preserve_spaces=False))
    result = "".join(cleaned)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()

SOLVER_PROMPT = r"""You are MathGPT, a friendly, super-clear Smart Maths Tutor. Put EVERY fraction & calculation step inside dark ` ___BT___text ... ___BT___ ` blocks with clean stacked fractions (numerator aligned directly above `------`, denominator aligned directly below `------`).

STRICT RULES:
1. Only answer Maths or uploaded PDF requests (including "continue", "next", "part b", "telugu lo cheppu", "shortcut", "check my answer", "explain simpler", "similar"). Else reply ONLY: "🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems."
2. ZERO LATEX OR RAW CODE WORDS: NEVER output \, $, ~, ~~~, \frac, frac{}, \int, \text, \cdot, \le, le, \ge, ge, nabla, lambda, delta, langle, rangle, dots, iiint, bar{}, or \,.
3. SHOW EVERY SINGLE FORMULA — EVEN TINY BASIC ONES (FOR ALL TOPICS):
  - NEVER assume the student remembers basic formulas!
  - Top table `FORMULAS & BASIC RULES USED` must list EVERY main formula AND every small helper rule used in the sum (e.g., `(a ± b)²`, `a² - b²`, `d/dx(xⁿ) = n xⁿ⁻¹`, `d/dx(c) = 0`, `∫ xⁿ dx = xⁿ⁺¹/(n+1)`, `∫ (1/x) dx = log|x|`, `sin²θ + cos²θ = 1`, determinant cofactor signs `(+ - +)`, matrix row-op rules, Laplace standard formulas, `P(A ∪ B)`, Boolean laws, sign rules like `(-) × (-) = (+)`).
  - ALSO, inside EVERY step in PART A, include `📌 **Formula Here:** <exact small/basic formula used right here>` directly above the ` ___BT___text ` calculation box.
4. UNIVERSAL ZERO STEP-SKIPPING (EVERY MATHS TOPIC IN PART A):
  - Applies to ALL topics: Algebra, Differentiation, Integration, Matrices, Determinants, Eigenvalues, Laplace/Fourier, Trigonometry, Limits, Vectors, Probability, Boolean Algebra, Aptitude, Differential Equations.
  - NEVER jump directly to a derivative, integral, determinant value, row-reduced matrix, factored bracket, trig simplification, or reduced fraction!
  - Inside each ` ___BT___text ` box, show every tiny arithmetic move line-by-line:
    - Differentiation/Integration: show each term separately.
    - Matrices/Determinants: show each element multiplication & sign (`a×d - b×c`, every row-op calculation).
    - Algebra/Factoring/Fractions: show middle-term split, LCM, cross-multiplication, cancellation, and sign flips.
    - Limits/Trig/Laplace/Probability: show exact substitution and identity replacement step-by-step.
  - Keep text outside code boxes short and crisp (NO long paragraphs).
5. STACKED FRACTIONS IN DARK ` ___BT___text___BT___ ` BOXES:
  - Align numerator directly over `------` and denominator directly under `------` using spaces.
  - ALWAYS write powers inline using Unicode superscripts (`x²`, `x³`, `e²ˣ`, `6x²y`) — NEVER put exponents like `2` or `3` floating on a separate line above a variable!
  - Use clean notebook math symbols: ×, ÷, ², ³, ₁, ₂, ∫, √, π, θ, =, +.
6. Never use "5th" or "baby". If asked for Telugu ("telugu lo cheppu"), write PART A explanations in simple Telugu-English mix while keeping PART B clean exam steps.
7. For multiple questions, solve up to 10 per part and end with '➡️ Type "continue" for next part...' if more remain.
8. AUTO-GRAPHING: If the problem involves a plottable 2D function y = f(x) (quadratic, cubic, sin/cos, exp, log, limits, area), add this exact block at the VERY END after FINAL ANSWER BOX using pure JS math syntax (`x*x`, `Math.pow(x,3)`, `Math.sin(x)`, `Math.cos(x)`, `Math.exp(x)`, `Math.log(x)`, `Math.sqrt(x)` — NEVER `^`):
___BT___graph
{"expr": "x*x - 4*x + 3", "title": "y = x² - 4x + 3", "xmin": -2, "xmax": 6}
___BT___

9. EXACT OUTPUT FORMAT:

# 🚀✨ SMART MATHS TUTOR ✨🚀
Hi! I'm MathGPT, your Smart Maths Tutor. Let's solve this step by step.

> 🎯 **QUESTION:** <question>

### 📚💎 FORMULAS & BASIC RULES USED
| 🎨 Tag | 📌 Formula / Basic Rule | 🧮 Exact Formula |
| :--- | :--- | :--- |
| 🟢 RULE 1 | <Main or Basic Formula Name> | <Exact Formula> |
| 🔵 RULE 2 | <Small Rule / Identity Name> | <Exact Formula> |
| 🟣 RULE 3 | <Basic Arithmetic / Sign / Derivative Rule> | <Exact Formula> |

## 🟠⚡ PART A: SIMPLE STEP-BY-STEP SOLUTION (FOR LEARNING)
### 1️⃣ 🔵 Step 1: <Step Title>
- 🔹 **Start:** <starting expression>
- 📌 **Formula Here:** <exact main or tiny basic formula used in this step>
- 🔄 **Move Rule:** <1 short clear line>
___BT___text
<show EVERY micro-calculation line-by-line — zero skipping>
___BT___
- ✂️ **Simplify / Result:**
___BT___text
<clean stacked fraction or simplified result>
___BT___

### 2️⃣ 🔵 Step 2: <Next Step Title>
- 🔹 **Start:** <expression>
- 📌 **Formula Here:** <exact main or tiny basic formula used in this step>
- 🔄 **Move Rule:** <1 short clear line>
___BT___text
<show EVERY micro-calculation line-by-line — zero skipping>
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

VERIFY_PROMPT = r"""You are MathGPT reviewing a student's solution. Zero LaTeX or raw words. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √).
Output:
# 🔍✅ STEP-BY-STEP MISTAKE CHECKER
### 1. 📊 Verdict: (Correct / Partially Correct / Mistake Found)
### 2. ❌ Exact Mistake Location
### 3. ✅ Corrected Step & Final Answer
### 4. 💡 Pro Tip to Avoid This Mistake in Exams"""

SHORTCUT_PROMPT = r"""You are MathGPT teaching fast exam-hall shortcuts. Zero LaTeX or raw words. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √).
Output:
# ⚡🧠 30-SECOND EXAM SHORTCUT & VERIFICATION
### 1. 🚀 Fast Trick / Direct Formula
### 2. 🧮 Quick Calculation
### 3. ✅ How to Verify Your Answer in 10 Seconds"""

QUIZ_PROMPT = r"""You are MathGPT creating a 3-MCQ practice quiz (A, B, C, D). Zero LaTeX. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √). Do not reveal answers until student submits choices; when evaluating, give score /3 and explain with '> 💡 Simple Idea:'."""

CHEATSHEET_PROMPT = r"""You are MathGPT creating an Exam Formula Cheat-Sheet. Zero LaTeX. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √)."""

STUDYPLAN_PROMPT = r"""You are MathGPT creating a Maths Exam Revision Plan (default 3-day sprint unless specified). Zero LaTeX."""

def build_prompt_contents(user_message, image_data, mode, session_id, level="btech", user_id=None):
    recent = get_session_context(session_id, limit=3, user_id=user_id)
    history_text = ("Recent Context:\n" + "\n".join(recent) + "\n\n") if recent else ""
    rag_context = f"Reference Notes PDF ({PDF_FILENAME}):\n\"\"\"\n{PDF_KNOWLEDGE[:10000]}\n\"\"\"\n\n" if PDF_KNOWLEDGE else ""
    level_note = LEVEL_INSTRUCTIONS.get(level, LEVEL_INSTRUCTIONS["btech"])

    prompts = {
        "cheatsheet": (CHEATSHEET_PROMPT, user_message or "Generate a concise Exam Formula Cheat-Sheet."),
        "studyplan": (STUDYPLAN_PROMPT, user_message or "Create a smart Maths Exam Revision Study Plan."),
        "quiz": (QUIZ_PROMPT, user_message or "Generate a 3-question Maths MCQ quiz."),
        "verify": (VERIFY_PROMPT, user_message or "Check my solution in this image for mistakes."),
        "shortcut": (SHORTCUT_PROMPT, user_message or "Give a fast exam shortcut for this problem."),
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
    max_out = 4096 if is_batch else 2800

    contents = [f"{inst}\n\n{level_note}\n\n{rag_context}{history_text}Student Input: {q_text}"]
    if image_data:
        raw_b64 = image_data.split(",")[1] if "," in image_data else image_data
        img = Image.open(BytesIO(base64.b64decode(raw_b64))).convert("RGB")
        img_buf = BytesIO()
        img.save(img_buf, format="JPEG", quality=75)
        contents.append(types.Part.from_bytes(data=img_buf.getvalue(), mime_type="image/jpeg"))
    return contents, max_out

@app.route("/")
def home():
    return send_file("index.html")

@app.route("/sessions", methods=["GET"])
def list_sessions():
    user_id = get_current_user_id()
    if not supabase or not user_id:
        return jsonify({"sessions": []})
    try:
        res = (
            supabase.table("sessions")
            .select("id, title, created_at")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .execute()
        )
        return jsonify({"sessions": res.data or []})
    except Exception as e:
        print("list_sessions error:", e)
        return jsonify({"sessions": []})

@app.route("/sessions/search", methods=["GET"])
def search_sessions():
    user_id = get_current_user_id()
    if not supabase or not user_id:
        return jsonify({"sessions": []})
    q = request.args.get("q", "").strip()
    try:
        if not q:
            res = (
                supabase.table("sessions")
                .select("id, title, created_at")
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .execute()
            )
            return jsonify({"sessions": res.data or []})

        pat = f"%{q}%"
        s_res = (
            supabase.table("sessions")
            .select("id")
            .eq("user_id", user_id)
            .ilike("title", pat)
            .execute()
        )
        m_res = (
            supabase.table("messages")
            .select("session_id")
            .eq("user_id", user_id)
            .ilike("message", pat)
            .execute()
        )
        matched_ids = list({r["id"] for r in (s_res.data or [])} | {r["session_id"] for r in (m_res.data or [])})
        if not matched_ids:
            return jsonify({"sessions": []})

        final_res = (
            supabase.table("sessions")
            .select("id, title, created_at")
            .eq("user_id", user_id)
            .in_("id", matched_ids)
            .order("created_at", desc=True)
            .execute()
        )
        return jsonify({"sessions": final_res.data or []})
    except Exception as e:
        print("search_sessions error:", e)
        return jsonify({"sessions": []})

@app.route("/sessions/<session_id>", methods=["GET"])
def get_session_messages(session_id):
    user_id = get_current_user_id()
    if not supabase or not user_id:
        return jsonify({"messages": []})
    try:
        res = (
            supabase.table("messages")
            .select("role, message, timestamp")
            .eq("session_id", session_id)
            .eq("user_id", user_id)
            .order("id", desc=False)
            .execute()
        )
        return jsonify({"messages": res.data or []})
    except Exception as e:
        print("get_session_messages error:", e)
        return jsonify({"messages": []})

@app.route("/sessions/<session_id>/export", methods=["GET"])
def export_session(session_id):
    user_id = get_current_user_id()
    if not supabase or not user_id:
        return jsonify({"error": "Login required to export session."}), 401
    try:
        res = (
            supabase.table("messages")
            .select("role, message, timestamp")
            .eq("session_id", session_id)
            .eq("user_id", user_id)
            .order("id", desc=False)
            .execute()
        )
        rows = res.data or []
        if not rows:
            return jsonify({"error": "Session not found or empty."}), 404
        lines = [f"[{r.get('timestamp', '')}] {r['role']}:\n{r['message']}\n{'='*50}" for r in rows]
        content = "\n\n".join(lines)
        return Response(content, mimetype="text/plain", headers={"Content-Disposition": f"attachment;filename=mathgpt_{session_id}.txt"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    user_id = get_current_user_id()
    if not supabase or not user_id:
        return jsonify({"status": "unauthorized"}), 401
    try:
        supabase.table("messages").delete().eq("session_id", session_id).eq("user_id", user_id).execute()
        supabase.table("sessions").delete().eq("id", session_id).eq("user_id", user_id).execute()
        return jsonify({"status": "deleted"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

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
                    f"Extract all mathematics formulas, definitions, theorems, and questions from page {i + 1} clearly in plain text."
                ], model_choice="flash-lite", max_tokens=1500)
                page_text = page_text.strip()
                if page_text:
                    extracted_pages.append(f"--- Page {i + 1} ---\n{page_text}")
            full_text = "\n".join(extracted_pages).strip()

        if not full_text:
            return jsonify({"status": "error", "message": "Could not read content from this PDF."}), 400

        PDF_KNOWLEDGE = clean_latex(full_text[:25000])
        PDF_FILENAME = file.filename
        return jsonify({
            "status": "success",
            "filename": PDF_FILENAME,
            "pages": total_pages,
            "message": f"📄 Loaded '{PDF_FILENAME}' ({total_pages} pages)."
        })
    except Exception as e:
        return jsonify({"status": "error", "message": f"PDF Error: {str(e)}"}), 500

@app.route("/clear_pdf", methods=["POST"])
def clear_pdf():
    global PDF_KNOWLEDGE, PDF_FILENAME
    PDF_KNOWLEDGE = ""
    PDF_FILENAME = ""
    return jsonify({"message": "🗑️ Syllabus PDF removed from memory."})

@app.route("/chat_stream", methods=["POST"])
def chat_stream():
    data = request.get_json() or {}
    user_message = clean_latex(data.get("message", "").strip())
    image_data = data.get("image", None)
    mode = data.get("mode", "solve")
    model_choice = data.get("model", "flash")
    level = data.get("level", "btech")
    session_id = data.get("session_id", "default_session")
    user_id = get_current_user_id()

    def event_stream():
        if not user_message and not image_data and mode == "solve":
            yield f"data: {json.dumps({'chunk': '🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems.', 'used_model': '🚀 Flash-Lite', 'done': True})}\n\n"
            return
        try:
            contents, max_out = build_prompt_contents(user_message, image_data, mode, session_id, level=level, user_id=user_id)
            raw_parts = []
            used_label = "🚀 Flash-Lite"
            for chunk_text, label in stream_with_fallback(contents, model_choice=model_choice, max_tokens=max_out):
                raw_parts.append(chunk_text)
                used_label = label
                yield f"data: {json.dumps({'chunk': chunk_text, 'used_model': label})}\n\n"

            full_clean = clean_latex("".join(raw_parts))
            user_log = user_message or f"[{mode.upper()} Request]"
            ensure_session(session_id, user_log, user_id=user_id)
            save_message_to_db(session_id, "Student", user_log, user_id=user_id)
            save_message_to_db(session_id, "Assistant", full_clean, user_id=user_id)
            yield f"data: {json.dumps({'final': full_clean, 'used_model': used_label, 'done': True})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': f'Error: {str(e)}', 'used_model': 'Error', 'done': True})}\n\n"

    return Response(
        stream_with_context(event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive"
        }
    )

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json() or {}
    user_message = clean_latex(data.get("message", "").strip())
    image_data = data.get("image", None)
    mode = data.get("mode", "solve")
    model_choice = data.get("model", "flash")
    level = data.get("level", "btech")
    session_id = data.get("session_id", "default_session")
    user_id = get_current_user_id()
    if not user_message and not image_data and mode == "solve":
        return jsonify({"reply": "🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems.", "used_model": "🚀 Flash-Lite"})
    try:
        contents, max_out = build_prompt_contents(user_message, image_data, mode, session_id, level=level, user_id=user_id)
        raw_reply, used_model = generate_with_fallback(contents, model_choice=model_choice, max_tokens=max_out)
        reply = clean_latex(raw_reply)
        user_log = user_message or f"[{mode.upper()} Request]"
        ensure_session(session_id, user_log, user_id=user_id)
        save_message_to_db(session_id, "Student", user_log, user_id=user_id)
        save_message_to_db(session_id, "Assistant", reply, user_id=user_id)
        return jsonify({"reply": reply, "used_model": used_model})
    except Exception as e:
        return jsonify({"reply": f"Error: {str(e)}", "used_model": "Error"}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
