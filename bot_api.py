import os
import re
import ast
import json
import time
import operator
from io import BytesIO
from pypdf import PdfReader
from flask import Flask, request, jsonify, send_file, Response, stream_with_context
from flask_cors import CORS
from dotenv import load_dotenv
from google import genai
from google.genai import types

# ==========================================================
# PHASE 1 & 2: SETUP, FLASK APP & CONFIG
# ==========================================================
load_dotenv()
app = Flask(__name__)
CORS(app)

client = genai.Client(api_key=(os.getenv("GEMINI_API_KEY") or "").strip())

MODELS = [
    ("gemini-3.5-flash-lite", "🚀 Flash-Lite"),
    ("gemini-3.1-flash-lite", "🚀 Flash-Lite (Auto)"),
    ("gemini-3.8-flash", "⚡ Flash"),
]

active_model_idx = 0
answer_cache = {}
QUICK_GREETINGS = {"hi", "hello", "hey", "hii", "hlo", "ok", "okay", "thanks", "thank you"}

BT = "`" * 3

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
    ),
}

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

# ==========================================================
# PHASE 5: MEMORY (SLIDING WINDOW - LAST 6 MESSAGES)
# ==========================================================
sessions = {}


def save_turn(session_id, role, message):
    if session_id not in sessions:
        sessions[session_id] = []
    sessions[session_id].append({"role": role, "message": message[:350]})
    if len(sessions[session_id]) > 6:
        sessions[session_id].pop(0)


def get_history(session_id):
    return sessions.get(session_id, [])


def format_history(session_id):
    turns = get_history(session_id)
    if not turns:
        return ""
    lines = [f"{item['role']}: {item['message']}" for item in turns]
    return "Recent Context:\n" + "\n".join(lines) + "\n\n"


# ==========================================================
# PHASE 4: RAG (PDF CHUNKING & KEYWORD SEARCH)
# ==========================================================
pdf_chunks = []
pdf_filename = ""
STOP_WORDS = {"the", "is", "in", "of", "and", "to", "a", "for", "with", "solve", "find", "what", "by"}


def load_pdf_chunks(pdf_bytes, filename, chunk_size=800, overlap=100):
    global pdf_chunks, pdf_filename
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

    pdf_chunks = chunks
    pdf_filename = filename
    return True, len(reader.pages), f"Loaded '{filename}' ({len(reader.pages)} pages, {len(chunks)} chunks)."


def search_notes(question, top_k=3):
    if not pdf_chunks or not question:
        return ""

    query_words = {
        w for w in re.findall(r"[a-zA-Z0-9]+", question.lower())
        if w not in STOP_WORDS and len(w) > 1
    }
    if not query_words:
        return ""

    scored = []
    for chunk in pdf_chunks:
        chunk_words = set(re.findall(r"[a-zA-Z0-9]+", chunk.lower()))
        score = len(query_words & chunk_words)
        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda item: item[0], reverse=True)
    top_chunks = [chunk for _, chunk in scored[:top_k]]
    if not top_chunks:
        return ""

    joined = "\n\n".join(top_chunks)
    return f"Reference Notes PDF ({pdf_filename}):\n---\n{joined}\n---\n\n"


def clear_pdf_data():
    global pdf_chunks, pdf_filename
    pdf_chunks = []
    pdf_filename = ""


def get_pdf_status():
    return {
        "loaded": bool(pdf_chunks),
        "filename": pdf_filename,
        "chunks": len(pdf_chunks),
        "chars": sum(len(chunk) for chunk in pdf_chunks),
    }


# ==========================================================
# PHASE 5: SAFE PYTHON CALCULATOR TOOL (AST)
# ==========================================================
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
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
    """Safe arithmetic evaluator using Python AST (no eval)."""
    try:
        tree = ast.parse(expression, mode="eval")
        return str(_eval_node(tree.body))
    except Exception as err:
        return f"Calculation error: {err}"


# ==========================================================
# PHASE 3: GEMINI API, PROMPT ROUTING & AUTO-FALLBACK
# ==========================================================
def select_prompt(user_message, mode):
    prompts = {
        "cheatsheet": (CHEATSHEET_PROMPT, user_message or "Generate a concise Exam Formula Cheat-Sheet."),
        "studyplan": (STUDYPLAN_PROMPT, user_message or "Create a smart Maths Exam Revision Study Plan."),
        "quiz": (QUIZ_PROMPT, user_message or "Generate a 3-question Maths MCQ quiz."),
        "verify": (VERIFY_PROMPT, user_message or "Check my solution for mistakes."),
        "shortcut": (SHORTCUT_PROMPT, user_message or "Give a fast exam shortcut for this problem."),
    }
    low_msg = user_message.lower()
    if mode in prompts:
        return prompts[mode]
    if low_msg.startswith("quiz"):
        return QUIZ_PROMPT, user_message
    if any(k in low_msg for k in ["check my answer", "check my steps", "verify my solution", "is my answer correct"]):
        return VERIFY_PROMPT, user_message
    if any(k in low_msg for k in ["shortcut", "fast trick", "quick trick"]):
        return SHORTCUT_PROMPT, user_message
    return SOLVER_PROMPT, user_message


def format_friendly_error(err):
    err_str = str(err).upper()
    if "503" in err_str or "UNAVAILABLE" in err_str:
        return "⏳ Gemini servers are briefly busy right now. Please send your question again in 5 seconds."
    if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "QUOTA" in err_str:
        return "⚠️ Free API limit reached. Please wait 30 seconds and try again."
    if "API_KEY" in err_str or "401" in err_str or "403" in err_str:
        return "🔑 Gemini API key error. Please check GEMINI_API_KEY in Render Environment settings."
    return f"Error: {err}"


def _is_retryable(err):
    err_str = str(err).upper()
    return any(
        k in err_str
        for k in ["429", "RESOURCE_EXHAUSTED", "QUOTA", "503", "UNAVAILABLE", "404", "NOT_FOUND"]
    )


def ask_ai(user_message, mode="solve", level="btech", notes="", history_text=""):
    global active_model_idx

    if mode == "solve" and user_message.lower() in QUICK_GREETINGS:
        return "🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems.", "⚡ Instant"

    cache_key = (user_message.lower(), mode, level)
    if not notes and not history_text and cache_key in answer_cache:
        cached_reply, cached_label = answer_cache[cache_key]
        return cached_reply, f"{cached_label} (Instant)"

    inst, q_text = select_prompt(user_message, mode)
    level_note = LEVEL_INSTRUCTIONS.get(level, LEVEL_INSTRUCTIONS["btech"])
    full_prompt = f"{level_note}\n\n{notes}{history_text}Student Input: {q_text}"

    config = types.GenerateContentConfig(
        system_instruction=inst,
        temperature=0.2,
        max_output_tokens=4096,
    )

    order = MODELS[active_model_idx:] + MODELS[:active_model_idx]
    last_err = None

    for attempt in range(2):
        for model_name, label in order:
            try:
                print(f"[ASK] Attempt {attempt + 1} | Trying {model_name}", flush=True)
                response = client.models.generate_content(
                    model=model_name,
                    contents=full_prompt,
                    config=config,
                )
                reply = (response.text or "").strip()
                if reply:
                    active_model_idx = MODELS.index((model_name, label))
                    if not notes and not history_text:
                        answer_cache[cache_key] = (reply, label)
                        if len(answer_cache) > 50:
                            answer_cache.pop(next(iter(answer_cache)))
                    print(f"[ASK] Success {model_name}", flush=True)
                    return reply, label
            except Exception as err:
                last_err = err
                print(f"[ASK] Error {model_name}: {str(err)[:120]}", flush=True)
                if _is_retryable(err):
                    continue
                raise
        if attempt == 0:
            time.sleep(1.5)

    raise last_err or RuntimeError("All models failed.")


def stream_ai(user_message, mode="solve", level="btech", notes="", history_text=""):
    global active_model_idx

    if mode == "solve" and user_message.lower() in QUICK_GREETINGS:
        yield "🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems.", "⚡ Instant"
        return

    cache_key = (user_message.lower(), mode, level)
    if not notes and not history_text and cache_key in answer_cache:
        cached_reply, cached_label = answer_cache[cache_key]
        yield cached_reply, f"{cached_label} (Instant)"
        return

    inst, q_text = select_prompt(user_message, mode)
    level_note = LEVEL_INSTRUCTIONS.get(level, LEVEL_INSTRUCTIONS["btech"])
    full_prompt = f"{level_note}\n\n{notes}{history_text}Student Input: {q_text}"

    config = types.GenerateContentConfig(
        system_instruction=inst,
        temperature=0.2,
        max_output_tokens=4096,
    )

    order = MODELS[active_model_idx:] + MODELS[:active_model_idx]
    last_err = None

    for attempt in range(2):
        for model_name, label in order:
            yielded = False
            try:
                print(f"[STREAM] Attempt {attempt + 1} | Trying {model_name}", flush=True)
                stream = client.models.generate_content_stream(
                    model=model_name,
                    contents=full_prompt,
                    config=config,
                )
                full_parts = []
                for chunk in stream:
                    text = getattr(chunk, "text", None) or ""
                    if text:
                        yielded = True
                        full_parts.append(text)
                        yield text, label
                if yielded:
                    active_model_idx = MODELS.index((model_name, label))
                    if not notes and not history_text:
                        answer_cache[cache_key] = ("".join(full_parts).strip(), label)
                        if len(answer_cache) > 50:
                            answer_cache.pop(next(iter(answer_cache)))
                    print(f"[STREAM] Done {model_name}", flush=True)
                    return
            except Exception as err:
                last_err = err
                print(f"[STREAM] Error {model_name}: {str(err)[:120]}", flush=True)
                if yielded:
                    raise
                if _is_retryable(err):
                    continue
                raise
        if attempt == 0:
            time.sleep(1.5)

    raise last_err or RuntimeError("All models failed.")


# ==========================================================
# PHASE 2: FLASK API ROUTES
# ==========================================================
@app.route("/")
def home():
    return send_file("index.html")


@app.route("/pdf_status", methods=["GET"])
def pdf_status():
    return jsonify(get_pdf_status())


@app.route("/upload_pdf", methods=["POST"])
def upload_pdf():
    if "file" not in request.files:
        return jsonify({"status": "error", "message": "No PDF file found."}), 400
    file = request.files["file"]
    if not file.filename.lower().endswith(".pdf"):
        return jsonify({"status": "error", "message": "Please upload a valid .pdf file."}), 400
    try:
        ok, total_pages, msg = load_pdf_chunks(file.read(), file.filename)
        if not ok:
            return jsonify({"status": "error", "message": msg}), 400
        return jsonify({
            "status": "success",
            "filename": file.filename,
            "pages": total_pages,
            "message": msg,
        })
    except Exception as err:
        return jsonify({"status": "error", "message": f"PDF Error: {err}"}), 500


@app.route("/clear_pdf", methods=["POST"])
def clear_pdf():
    clear_pdf_data()
    return jsonify({"message": "Syllabus PDF removed from memory."})


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    user_message = data.get("message", "").strip()
    mode = data.get("mode", "solve")
    level = data.get("level", "btech")
    session_id = data.get("session_id", "default_session")

    if not user_message and mode == "solve":
        return jsonify({
            "reply": "🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems.",
            "used_model": "🚀 Flash-Lite",
        })

    try:
        notes = search_notes(user_message)
        history_text = format_history(session_id)
        reply, used_model = ask_ai(
            user_message,
            mode=mode,
            level=level,
            notes=notes,
            history_text=history_text,
        )

        user_log = user_message or f"[{mode.upper()} Request]"
        save_turn(session_id, "Student", user_log)
        save_turn(session_id, "Assistant", reply)

        return jsonify({"reply": reply, "used_model": used_model})
    except Exception as err:
        print(f"[CHAT ROUTE ERROR] {err}", flush=True)
        return jsonify({"reply": format_friendly_error(err), "used_model": "Busy"}), 500


@app.route("/chat_stream", methods=["POST"])
def chat_stream():
    data = request.get_json(silent=True) or {}
    user_message = data.get("message", "").strip()
    mode = data.get("mode", "solve")
    level = data.get("level", "btech")
    session_id = data.get("session_id", "default_session")

    def event_stream():
        if not user_message and mode == "solve":
            yield f"data: {json.dumps({'chunk': '🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems.', 'used_model': '🚀 Flash-Lite', 'done': True})}\n\n"
            return
        try:
            notes = search_notes(user_message)
            history_text = format_history(session_id)
            raw_parts = []
            used_label = "🚀 Flash-Lite"

            for chunk_text, label in stream_ai(
                user_message,
                mode=mode,
                level=level,
                notes=notes,
                history_text=history_text,
            ):
                raw_parts.append(chunk_text)
                used_label = label
                yield f"data: {json.dumps({'chunk': chunk_text, 'used_model': label})}\n\n"

            full_reply = "".join(raw_parts).strip()
            user_log = user_message or f"[{mode.upper()} Request]"
            save_turn(session_id, "Student", user_log)
            save_turn(session_id, "Assistant", full_reply)
            yield f"data: {json.dumps({'final': full_reply, 'used_model': used_label, 'done': True})}\n\n"
        except Exception as err:
            print(f"[STREAM ROUTE ERROR] {err}", flush=True)
            yield f"data: {json.dumps({'error': format_friendly_error(err), 'used_model': 'Busy', 'done': True})}\n\n"

    return Response(
        stream_with_context(event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
