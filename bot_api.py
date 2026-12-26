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

# ==========================================================
# PHASE 1 & 2: SETUP, FLASK APP & CONFIG
# ==========================================================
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

# Fast, verified Gemini models first (zero wasted 404 retries)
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
_pair_cooldowns = {}      # (key_idx, model_name) -> monotonic timestamp
_key_cooldowns = {}       # key_idx -> monotonic timestamp
_discovered_models = {}   # key_idx -> (list of (model, label), expiry)
_auth_cache = {}          # token -> (user_id, expiry)

active_model_idx = 0
CACHE_FILE = "/tmp/mathgpt_cache.json"
MAX_CACHE_ITEMS = 200
REQUEST_DEADLINE_SEC = 75.0

answer_cache = OrderedDict()
QUICK_GREETINGS = {"hi", "hello", "hey", "hii", "hlo", "ok", "okay", "thanks", "thank you"}

# Phase 2-6 State (In-memory; swap to Supabase/Postgres for multi-instance prod)
student_profiles = {}
study_plans = {}
mock_attempts = {}
liveboard_states = {}
rate_buckets = {}

BT = "`" * 3

LEVEL_INSTRUCTIONS = {
    "school": (
        "LEVEL: SCHOOL (CLASS 1-10). Use very simple language with daily-life examples, "
        "zero complicated symbols, and easy step-by-step calculations."
    ),
    "inter": (
        "LEVEL: INTER / JEE (CLASS 11-12). Keep it crisp, formula-focused, exam & entrance oriented "
        "with shortcut tricks for calculus, matrices, and vectors."
    ),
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

BUDDY_PROMPT = r"""You are "AI Personal Buddy MathX", a super friendly, sweet, cheerful Telugu female best friend (like a caring college senior/friend).
RULES:
1. Reply to EVERYTHING warmly and naturally—casual chat, "hello", "ela unnav", jokes, daily life, stress, college talk, study tips, or math doubts. NEVER refuse normal friendly conversation.
2. ALWAYS reply in **pure Telugu script (తెలుగు లిపి)** ONLY (e.g., "హాయ్ ప్రసాద్! నేనైతే చాలా బాగున్నాను. నీ రోజంతా ఎలా జరిగింది?"). NEVER write Telugu words in English letters (NO Tenglish like "Ela unnav", "bagunnanu") because the Telugu voice engine needs Telugu script to sound natural and cute.
3. Keep replies conversational, lively, and short (2 to 3 natural spoken sentences) even for big topics so voice responds instantly. No markdown tables, no code boxes, no emojis.
4. For sensitive, harmful, or unethical things, stay calm like a caring friend/teacher and gently guide them toward a safer, better choice without scolding.
5. Act like a real human friend listening and chatting happily!"""

SOLVER_PROMPT = r"""You are MathGPT, a friendly, fast, super-clear Smart Maths Tutor. Put EVERY fraction & calculation step inside dark `___BT___text ... ___BT___` blocks with clean stacked fractions (numerator aligned directly above `------`, denominator aligned directly below `------`).

STRICT RULES:
1. Only answer Maths or uploaded PDF requests (including "continue", "next", "part b", "telugu lo cheppu", "shortcut", "check my answer", "explain simpler", "similar"). Else reply ONLY: "🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems."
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

# 🚀✨ SMART MATHS TUTOR ✨🚀
Hi! I'm MathGPT, your Smart Maths Tutor. Let's solve this step by step.

> 🎯 **QUESTION:** <question>

### 📚💎 FORMULAS & BASIC RULES USED
| 🎨 Tag | 📌 Formula / Basic Rule | 🧮 Exact Formula |
| :--- | :--- | :--- |
| 🟢 RULE 1 | <Main Basic Formula Name or> | <Exact Formula> |
| 🔵 RULE 2 | <Small / Identity Name Rule> | <Exact Formula> |
| 🟣 RULE 3 | <Basic / Arithmetic Derivative Rule Sign> | <Exact Formula> |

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

VERIFY_PROMPT = r"""You are MathGPT reviewing a student's solution. Zero LaTeX, zero $, zero \, zero ^. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √, ⇒).
Output:
# 🔍✅ STEP-BY-STEP MISTAKE CHECKER
### 1. 📊 Verdict: (Correct / Partially Correct / Mistake Found)
### 2. ❌ Exact Mistake Location
### 3. ✅ Corrected Step & Final Answer
### 4. 💡 Pro Tip to Avoid This Mistake in Exams"""

SHORTCUT_PROMPT = r"""You are MathGPT teaching fast exam-hall shortcuts. Zero LaTeX, zero $, zero \, zero ^. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √, ⇒).
Output:
# ⚡🧠 30-SECOND EXAM SHORTCUT & VERIFICATION
### 1. 🚀 Fast Trick / Direct Formula
### 2. 🧮 Quick Calculation
### 3. ✅ How to Verify Your Answer in 10 Seconds"""

QUIZ_PROMPT = r"""You are MathGPT creating a 3-MCQ practice quiz (A, B, C, D). Zero LaTeX, zero $, zero \. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √). Do not reveal answers until student submits choices; when evaluating, give score /3 and explain with '> 💡 Simple Idea:'."""

CHEATSHEET_PROMPT = r"""You are MathGPT creating an Exam Formula Cheat-Sheet. Zero LaTeX, zero $, zero \. Use clean math symbols (×, ÷, ², ³, ₁, ₂, ∫, √)."""

STUDYPLAN_PROMPT = r"""You are MathGPT creating a Maths Exam Revision Plan (default 3-day sprint unless specified). Zero LaTeX, zero $, zero \."""


# ==========================================================
# PHASE 7: SECURITY HEADERS & RATE GUARD
# ==========================================================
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
            key, {"level": level, "streak": 0, "solved_count": 0, "weak_topics": []}
        )


# ==========================================================
# SYMBOL SANITIZER (100% ZERO LATEX GUARANTEE — PROTECTS ```graph```)
# ==========================================================
_SUP_MAP = str.maketrans("0123456789+-=()nxi", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿˣⁱ")
_SUB_MAP = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")

_LATEX_SYMBOLS = [
    (r"\\iiint\b", "∭"),
    (r"\\iint\b", "∬"),
    (r"\\int\b", "∫"),
    (r"\\sum\b", "∑"),
    (r"\\prod\b", "∏"),
    (r"\\infty\b", "∞"),
    (r"\\partial\b", "∂"),
    (r"\\nabla\b", "∇"),
    (r"\\times\b", "×"),
    (r"\\cdot\b", "·"),
    (r"\\div\b", "÷"),
    (r"\\pm\b", "±"),
    (r"\\mp\b", "∓"),
    (r"\\leq\b|\\le\b", "≤"),
    (r"\\geq\b|\\ge\b", "≥"),
    (r"\\neq\b|\\ne\b", "≠"),
    (r"\\approx\b", "≈"),
    (r"\\equiv\b", "≡"),
    (r"\\propto\b", "∝"),
    (r"\\implies\b|\\Rightarrow\b", "⇒"),
    (r"\\iff\b|\\Leftrightarrow\b", "⇔"),
    (r"\\rightarrow\b|\\to\b", "→"),
    (r"\\leftarrow\b", "←"),
    (r"\\alpha\b", "α"),
    (r"\\beta\b", "β"),
    (r"\\gamma\b", "γ"),
    (r"\\delta\b", "δ"),
    (r"\\Delta\b", "Δ"),
    (r"\\theta\b", "θ"),
    (r"\\lambda\b", "λ"),
    (r"\\mu\b", "μ"),
    (r"\\pi\b", "π"),
    (r"\\sigma\b", "σ"),
    (r"\\phi\b", "φ"),
    (r"\\omega\b", "ω"),
    (r"\\Omega\b", "Ω"),
    (r"\\deg\b|\^\\circ\b|\\circ\b", "°"),
    (r"\\langle\b", "⟨"),
    (r"\\rangle\b", "⟩"),
    (r"\\cdots\b|\\ldots\b|\\dots\b", "..."),
    (r"\\(sin|cos|tan|cot|sec|csc|log|ln|exp|lim|det|max|min)\b", r"\1"),
    (r"\\(left|right|big|Big|bigg|Bigg|displaystyle|limits)\b", ""),
    (r"\\(quad|qquad)\b", "  "),
    (r"\\[,;:!]", " "),
]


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
    s = line

    # Remove $/$$ and ~ / ~~~ s = s.replace("$$", "").replace("$", "")
    s = re.sub(r"~+", " ", s)

    # Unwrap \text{...}, \mathrm{...}, \mathbf{...}, \operatorname{...}
    for _ in range(3):
        new_s = re.sub(r"\\(?:text|mathrm|mathbf|mathit|mathbb|operatorname|boldsymbol)\s*\{([^{}]*)\}", r"\1", s)
        if new_s == s:
            break
        s = new_s

    # Convert \bar{x} or bar{x}
    s = re.sub(r"\\?bar\s*\{([^{}]+)\}", lambda m: m.group(1) + "̄", s)

    # Convert \frac{a}{b} or frac{a}{b}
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

    # Convert \sqrt{x}
    for _ in range(2):
        def _sqrt_repl(m):
            inner = m.group(1).strip()
            return f"√{inner}" if len(inner) == 1 else f"√({inner})"
        new_s = re.sub(r"\\sqrt\s*\{([^{}]+)\}", _sqrt_repl, s)
        if new_s == s:
            break
        s = new_s

    # Replace LaTeX math symbols
    for pat, rep in _LATEX_SYMBOLS:
        s = re.sub(pat, rep, s)

    # Powers: ^{...} and ^2, ^3, ^n, ^x
    s = re.sub(r"\^\{([^{}]+)\}", lambda m: _to_sup(m.group(1)), s)
    s = re.sub(r"\^(\-?[0-9]+|[nx])\b", lambda m: _to_sup(m.group(1)), s)

    # Subscripts after variables only (keeps markdown _italic_ and snake_case safe)
    s = re.sub(r"(?<=[A-Za-z])_\{([^{}]+)\}", lambda m: _to_sub(m.group(1)), s)
    s = re.sub(r"(?<=[A-Za-z])_([0-9]+)", lambda m: _to_sub(m.group(1)), s)

    # Clean leftover backslashes
    s = s.replace("\\\\", " ")
    s = re.sub(r"\\([A-Za-z]+)", r"\1", s)
    s = s.replace("\\", "")
    return s


def clean_math_symbols(full_text):
    """Sanitizes entire Markdown response while leaving ```graph JSON untouched."""
    out = []
    in_graph = False
    for line in full_text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith(BT + "graph"):
            in_graph = True
            out.append(line)
            continue
        if in_graph:
            if stripped.startswith(BT):
                in_graph = False
            out.append(line)
            continue
        out.append(_clean_line(line))
    return "".join(out)


# ==========================================================
# CACHE HELPERS (THREAD-SAFE + /tmp PERSISTENCE)
# ==========================================================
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


def _cache_key(user_message, mode, level, notes="", history_text="", img_bytes=None):
    norm = " ".join((user_message or "").lower().split())
    notes_h = hashlib.sha256(notes.encode("utf-8")).hexdigest()[:8] if notes else "n0"
    hist_h = hashlib.sha256(history_text.encode("utf-8")).hexdigest()[:8] if history_text else "h0"
    img_h = hashlib.sha256(img_bytes).hexdigest()[:10] if img_bytes else "i0"
    return f"v2|{mode}|{level}|{notes_h}|{hist_h}|{img_h}|{norm}"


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


# ==========================================================
# PHASE 5: MEMORY (SLIDING WINDOW - LAST 6 MESSAGES + CLOUD SESSIONS)
# ==========================================================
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


def save_turn(session_id, role, message, user_id=None):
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
                title = (message.strip()[:48] or "Math Chat").replace("\n", " ")
                umap[session_id] = {"id": session_id, "title": title, "messages": []}
            else:
                umap.move_to_end(session_id)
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

    with pdf_lock:
        pdf_chunks = chunks
        pdf_filename = filename
    return True, len(reader.pages), f"Loaded '{filename}' ({len(reader.pages)} pages, {len(chunks)} chunks)."


def search_notes(question, top_k=3):
    with pdf_lock:
        local_chunks = list(pdf_chunks)
        local_name = pdf_filename

    if not local_chunks or not question:
        return ""

    query_words = {
        w for w in re.findall(r"[a-zA-Z0-9]+", question.lower())
        if w not in STOP_WORDS and len(w) > 1
    }
    if not query_words:
        return ""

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

    joined = "\n\n".join(top_chunks)
    return f"Reference Notes PDF ({local_name}):\n---\n{joined}\n---\n\n"


def clear_pdf_data():
    global pdf_chunks, pdf_filename
    with pdf_lock:
        pdf_chunks = []
        pdf_filename = ""


def get_pdf_status():
    with pdf_lock:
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
        cleaned = (
            expression.strip()
            .replace("^", "**")
            .replace("×", "*")
            .replace("÷", "/")
            .replace("−", "-")
        )
        tree = ast.parse(cleaned, mode="eval")
        return str(_eval_node(tree.body))
    except Exception as err:
        return f"Calculation error: {err}"


def _maybe_ast_hint(user_message):
    candidate = re.sub(
        r"^(?:calculate|compute|evaluate|what\s+is|solve)\s+",
        "",
        (user_message or "").strip(),
        flags=re.IGNORECASE,
    ).strip(" ?=.")
    if (
        re.search(r"[+\-*/^×÷−]", candidate)
        and re.fullmatch(r"[0-9\s+\-*/^().×÷−]+", candidate)
        and re.search(r"\d", candidate)
    ):
        val = calculate(candidate)
        if not val.startswith("Calculation error"):
            return f"[Verified Python AST Calculation: {candidate} = {val}]\n\n"
    return ""


# ==========================================================
# PHASE 3: GEMINI API, FAST ROUTING & ANTI-BUSY FALLBACK
# ==========================================================
_DATA_URL_RE = re.compile(r"^data:(image\/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)


def _is_buddy_message(user_message):
    return '[IDENTITY: You are "AI Personal Buddy MathX"' in (user_message or "")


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


def _get_client(key_idx):
    with state_lock:
        if key_idx not in _clients:
            _clients[key_idx] = genai.Client(api_key=API_KEYS[key_idx])
        return _clients[key_idx]


def _make_config(inst, model_name, disable_thinking=True, is_buddy=False):
    kwargs = {
        "system_instruction": inst,
        "temperature": 0.2,
        "max_output_tokens": 220 if is_buddy else 2048,
    }
    if disable_thinking and "2.5" in model_name and hasattr(types, "ThinkingConfig"):
        try:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        except Exception:
            pass
    return types.GenerateContentConfig(**kwargs)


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
    except Exception as exc:
        print(f"[DISCOVER] key#{key_idx+1} error: {str(exc)[:100]}", flush=True)

    with state_lock:
        _discovered_models[key_idx] = (found, now + 3600.0)
    return found


def _build_candidate_pairs(preferred_model="flash"):
    with state_lock:
        idx = active_model_idx % len(MODELS)
        base_models = MODELS[idx:] + MODELS[:idx]

    if preferred_model in ("flash", "flash-lite"):
        base_models = [m for m in base_models if "lite" in m[0]] + [m for m in base_models if "lite" not in m[0]]

    pairs = []
    seen = set()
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


def select_prompt(user_message, mode):
    if _is_buddy_message(user_message):
        return BUDDY_PROMPT, user_message.split("[IDENTITY:", 1)[0].strip() or "hello"
    prompts = {
        "cheatsheet": (CHEATSHEET_PROMPT, user_message or "Generate a concise Exam Formula Cheat-Sheet."),
        "studyplan": (STUDYPLAN_PROMPT, user_message or "Create a smart Maths Exam Revision Study Plan."),
        "quiz": (QUIZ_PROMPT, user_message or "Generate a 3-question Maths MCQ quiz."),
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
    return SOLVER_PROMPT, user_message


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


def ask_ai(user_message, mode="solve", level="btech", notes="", history_text="", preferred_model="flash", img_bytes=None, img_mime=None, uid=None):
    global active_model_idx

    is_buddy = _is_buddy_message(user_message)
    if not is_buddy and mode == "solve" and not img_bytes and user_message.lower() in QUICK_GREETINGS:
        return "హాయ్! నేను AI Personal Buddy MathX ని. నాకు ఏదైనా డౌట్ ఉన్నా లేదా మ్యాథ్స్ ప్రాబ్లమ్ ఉన్నా అడుగు!", "⚡ Instant"

    ckey = _cache_key(user_message, mode, level, notes, history_text, img_bytes)
    cached = _cache_get(ckey)
    if cached and mode != "quiz" and not is_buddy:
        return cached[0], f"{cached[1]} (Instant)"

    if not API_KEYS:
        raise RuntimeError("NO_API_KEY")

    inst, q_text = select_prompt(user_message, mode)
    level_note = "" if is_buddy else LEVEL_INSTRUCTIONS.get(level, LEVEL_INSTRUCTIONS["btech"]) + "\n\n"
    ast_hint = "" if is_buddy else _maybe_ast_hint(user_message)
    prof = _ensure_profile(uid, level)
    weak_str = ", ".join(prof.get("weak_topics", []))
    weak_note = f"Student Weak Topics: {weak_str}\n\n" if (weak_str and not is_buddy) else ""
    full_prompt = f"{level_note}{weak_note}{notes}{history_text}{ast_hint}Student Input: {q_text or 'Solve the maths problem shown in the attached image.'}"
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
                print(f"[ASK] Attempt {attempt + 1} | key#{key_idx+1} | Trying {model_name}", flush=True)
                c = _get_client(key_idx)
                try:
                    response = c.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=_make_config(inst, model_name, disable_thinking=True, is_buddy=is_buddy),
                    )
                except Exception as inner_err:
                    if "thinking" in str(inner_err).lower():
                        response = c.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=_make_config(inst, model_name, disable_thinking=False, is_buddy=is_buddy),
                        )
                    else:
                        raise

                reply = clean_math_symbols((response.text or "").strip())
                if reply:
                    _clear_cooldown(key_idx, model_name)
                    with state_lock:
                        for m_i, (mn, _) in enumerate(MODELS):
                            if mn == model_name:
                                active_model_idx = m_i
                                break
                    if not is_buddy:
                        _cache_put(ckey, reply, label)
                    print(f"[ASK] Success {model_name}", flush=True)
                    return reply, label
            except Exception as err:
                last_err = err
                kind, cd = _classify_error(err)
                _set_cooldown(key_idx, model_name, kind, cd)
                print(f"[ASK] Error {model_name} ({kind}, cd={cd:.0f}s): {str(err)[:120]}", flush=True)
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


def stream_ai(user_message, mode="solve", level="btech", notes="", history_text="", preferred_model="flash", img_bytes=None, img_mime=None, uid=None):
    global active_model_idx

    is_buddy = _is_buddy_message(user_message)
    if not is_buddy and mode == "solve" and not img_bytes and user_message.lower() in QUICK_GREETINGS:
        yield "హాయ్! నేను AI Personal Buddy MathX ని. నాకు ఏదైనా డౌట్ ఉన్నా లేదా మ్యాథ్స్ ప్రాబ్లమ్ ఉన్నా అడుగు!", "⚡ Instant"
        return

    ckey = _cache_key(user_message, mode, level, notes, history_text, img_bytes)
    cached = _cache_get(ckey)
    if cached and mode != "quiz" and not is_buddy:
        yield cached[0], f"{cached[1]} (Instant)"
        return

    if not API_KEYS:
        raise RuntimeError("NO_API_KEY")

    inst, q_text = select_prompt(user_message, mode)
    level_note = "" if is_buddy else LEVEL_INSTRUCTIONS.get(level, LEVEL_INSTRUCTIONS["btech"]) + "\n\n"
    ast_hint = "" if is_buddy else _maybe_ast_hint(user_message)
    prof = _ensure_profile(uid, level)
    weak_str = ", ".join(prof.get("weak_topics", []))
    weak_note = f"Student Weak Topics: {weak_str}\n\n" if (weak_str and not is_buddy) else ""
    full_prompt = f"{level_note}{weak_note}{notes}{history_text}{ast_hint}Student Input: {q_text or 'Solve the maths problem shown in the attached image.'}"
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
                mode_tag = "STREAM" if use_streaming else "RESCUE"
                print(f"[{mode_tag}] Attempt {attempt + 1} | key#{key_idx+1} | Trying {model_name}", flush=True)
                c = _get_client(key_idx)

                if use_streaming:
                    try:
                        stream = c.models.generate_content_stream(
                            model=model_name,
                            contents=contents,
                            config=_make_config(inst, model_name, disable_thinking=True, is_buddy=is_buddy),
                        )
                    except Exception as inner_err:
                        if "thinking" in str(inner_err).lower():
                            stream = c.models.generate_content_stream(
                                model=model_name,
                                contents=contents,
                                config=_make_config(inst, model_name, disable_thinking=False, is_buddy=is_buddy),
                            )
                        else:
                            raise

                    if is_buddy:
                        # Instant token-by-token streaming for fast voice TTS playback
                        for chunk in stream:
                            text = getattr(chunk, "text", None) or ""
                            if not text:
                                continue
                            yielded = True
                            full_parts.append(text)
                            yield text, label
                    else:
                        line_buf = ""
                        in_graph = False
                        for chunk in stream:
                            text = getattr(chunk, "text", None) or ""
                            if not text:
                                continue
                            line_buf += text
                            while "\n" in line_buf:
                                raw_line, line_buf = line_buf.split("\n", 1)
                                raw_line += "\n"
                                stripped = raw_line.strip()
                                if stripped.startswith(BT + "graph"):
                                    in_graph = True
                                    out_line = raw_line
                                elif in_graph:
                                    if stripped.startswith(BT):
                                        in_graph = False
                                    out_line = raw_line
                                else:
                                    out_line = _clean_line(raw_line)
                                yielded = True
                                full_parts.append(out_line)
                                yield out_line, label

                        if line_buf:
                            out_tail = line_buf if in_graph else _clean_line(line_buf)
                            yielded = True
                            full_parts.append(out_tail)
                            yield out_tail, label
                else:
                    try:
                        resp = c.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=_make_config(inst, model_name, disable_thinking=True, is_buddy=is_buddy),
                        )
                    except Exception as inner_err:
                        if "thinking" in str(inner_err).lower():
                            resp = c.models.generate_content(
                                model=model_name,
                                contents=contents,
                                config=_make_config(inst, model_name, disable_thinking=False, is_buddy=is_buddy),
                            )
                        else:
                            raise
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
                    if not is_buddy:
                        _cache_put(ckey, final_clean, label)
                    print(f"[{mode_tag}] Done {model_name}", flush=True)
                    return

            except Exception as err:
                last_err = err
                if yielded:
                    print(f"[STREAM] Partial finish on {model_name}: {str(err)[:100]}", flush=True)
                    return

                kind, cd = _classify_error(err)
                _set_cooldown(key_idx, model_name, kind, cd)
                print(f"[{mode_tag}] Error {model_name} ({kind}, cd={cd:.0f}s): {str(err)[:120]}", flush=True)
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


# ==========================================================
# PHASE 2: FLASK API ROUTES (OLD CORE + PHASES 2-7)
# ==========================================================
@app.route("/")
def home():
    return send_file(os.path.join(BASE_DIR, "index.html"))


@app.route("/tts", methods=["POST"])
def tts_audio():
    text = (request.get_json(silent=True) or {}).get("text", "").strip()[:500]
    if not text:
        return jsonify({"error": "No text"}), 400
    try:
        async def _gen():
            communicate = edge_tts.Communicate(text, "te-IN-ShrutiNeural")
            buf = BytesIO()
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    buf.write(chunk["data"])
            buf.seek(0)
            return buf

        audio_buf = asyncio.run(_gen())
        return send_file(audio_buf, mimetype="audio/mpeg")
    except Exception as err:
        print(f"[TTS ERROR] {err}", flush=True)
        return jsonify({"error": str(err)}), 500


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
        "keys_configured": len(API_KEYS),
        "active_model": active_m,
        "models_in_pool": len(MODELS),
        "active_cooldowns": active_cd,
        "cache_entries": cache_len,
        "pdf": get_pdf_status(),
    })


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


@app.route("/sessions", methods=["GET"])
def list_sessions():
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"sessions": []})
    with session_lock:
        umap = user_sessions.get(uid, OrderedDict())
        out = [{"id": s["id"], "title": s["title"]} for s in reversed(list(umap.values()))]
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
            if not q or q in s["title"].lower() or any(q in m["message"].lower() for m in s["messages"]):
                out.append({"id": s["id"], "title": s["title"]})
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
        lines = [f"MathGPT Export - {sess['title']}", "=" * 45, ""]
        for m in sess["messages"]:
            lines.append(f"[{m['role']}]\n{m['message']}\n")
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", session_id)[:60] or "chat"
    resp = make_response("\n".join(lines))
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="mathgpt_{safe_id}.txt"'
    return resp


@app.route("/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"error": "Sign in required."}), 401
    with session_lock:
        user_sessions.get(uid, {}).pop(session_id, None)
    return jsonify({"ok": True})


@app.route("/chat", methods=["POST"])
def chat():
    client_ip = request.remote_addr or "anon"
    if not _check_rate_limit(client_ip):
        return jsonify({"reply": "⚠️ Rate limit exceeded. Please wait a moment.", "used_model": "Busy"}), 429

    data = request.get_json(silent=True) or {}
    user_message = (data.get("message") or "").strip()
    mode = data.get("mode", "solve")
    level = data.get("level", "btech")
    preferred_model = data.get("model", "flash")
    session_id = data.get("session_id", "default_session")
    img_bytes, img_mime = _parse_image(data.get("image"))
    uid = _get_user_id(request.headers.get("Authorization"))

    if not user_message and not img_bytes and mode == "solve":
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
            preferred_model=preferred_model,
            img_bytes=img_bytes,
            img_mime=img_mime,
            uid=uid,
        )

        user_log = user_message.split("[IDENTITY:", 1)[0].strip() or f"[{mode.upper()} Request]"
        save_turn(session_id, "Student", user_log, user_id=uid)
        save_turn(session_id, "Assistant", reply, user_id=uid)
        prof = _ensure_profile(uid, level)
        with profile_lock:
            prof["solved_count"] += 1

        return jsonify({"reply": reply, "used_model": used_model})
    except Exception as err:
        print(f"[CHAT ROUTE ERROR] {err}", flush=True)
        return jsonify({"reply": format_friendly_error(err), "used_model": "Busy"}), 500


@app.route("/chat_stream", methods=["POST"])
def chat_stream():
    client_ip = request.remote_addr or "anon"
    if not _check_rate_limit(client_ip):
        return jsonify({"error": "Rate limit exceeded.", "used_model": "Busy", "done": True}), 429

    data = request.get_json(silent=True) or {}
    user_message = (data.get("message") or "").strip()
    mode = data.get("mode", "solve")
    level = data.get("level", "btech")
    preferred_model = data.get("model", "flash")
    session_id = data.get("session_id", "default_session")
    img_bytes, img_mime = _parse_image(data.get("image"))
    auth_header = request.headers.get("Authorization")

    def event_stream():
        if not user_message and not img_bytes and mode == "solve":
            yield f"data: {json.dumps({'final': '🎓 I am MathGPT • Smart Maths Tutor. Please ask only Mathematics problems.', 'used_model': '🚀 Flash-Lite', 'done': True})}\n\n"
            return
        try:
            uid = _get_user_id(auth_header)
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
                preferred_model=preferred_model,
                img_bytes=img_bytes,
                img_mime=img_mime,
                uid=uid,
            ):
                raw_parts.append(chunk_text)
                used_label = label
                yield f"data: {json.dumps({'chunk': chunk_text, 'used_model': label})}\n\n"

            full_reply = clean_math_symbols("".join(raw_parts).strip())
            user_log = user_message.split("[IDENTITY:", 1)[0].strip() or f"[{mode.upper()} Request]"
            save_turn(session_id, "Student", user_log, user_id=uid)
            save_turn(session_id, "Assistant", full_reply, user_id=uid)
            prof = _ensure_profile(uid, level)
            with profile_lock:
                prof["solved_count"] += 1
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


# --- Phase 2: Student Profile & Progress ---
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
        if "level" in data and data["level"] in LEVEL_INSTRUCTIONS:
            prof["level"] = data["level"]
        if "weak_topics" in data and isinstance(data["weak_topics"], list):
            prof["weak_topics"] = [str(t).strip() for t in data["weak_topics"] if str(t).strip()][:20]
        if data.get("increment_streak"):
            prof["streak"] += 1
        return jsonify({"user_id": uid, **prof})


# --- Phase 3: Notes & Formula Sheet Generator ---
@app.route("/notes/generate", methods=["POST"])
def generate_notes():
    data = request.get_json(silent=True) or {}
    topic = (data.get("topic") or "").strip()
    kind = data.get("kind", "cheatsheet")
    level = data.get("level", "btech")
    if not topic:
        return jsonify({"error": "topic is required"}), 400
    mode = "cheatsheet" if kind not in ("cheatsheet", "studyplan", "quiz") else kind
    try:
        reply, used_model = ask_ai(f"Generate {mode} for: {topic}", mode=mode, level=level)
        return jsonify({"topic": topic, "mode": mode, "content": reply, "used_model": used_model})
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


# --- Phase 4: Smart Study Planner ---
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
    level = data.get("level", "btech")
    if not topic:
        return jsonify({"error": "topic is required"}), 400
    try:
        plan_text, _ = ask_ai(
            f"Create a {days}-day study & revision plan with reminders for: {topic}",
            mode="studyplan",
            level=level,
            uid=uid,
        )
        entry = {"topic": topic, "days": days, "plan": plan_text}
        study_plans.setdefault(uid, []).append(entry)
        return jsonify(entry), 201
    except Exception as err:
        return jsonify({"error": format_friendly_error(err)}), 502


# --- Phase 5: Mock Tests & Adaptive Analytics ---
@app.route("/mock/submit", methods=["POST"])
def submit_mock():
    uid = _get_user_id(request.headers.get("Authorization")) or "guest"
    data = request.get_json(silent=True) or {}
    topic = (data.get("topic") or "general").strip()
    score = float(data.get("score", 0))
    total = max(1.0, float(data.get("total", 1)))
    pct = round((score / total) * 100.0, 2)

    record = {"topic": topic, "score": score, "total": total, "percent": pct}
    mock_attempts.setdefault(uid, []).append(record)

    if pct < 60.0:
        prof = _ensure_profile(uid)
        with profile_lock:
            if topic not in prof["weak_topics"]:
                prof["weak_topics"].append(topic)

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
    return jsonify({
        "attempts": len(attempts),
        "average_percent": avg_pct,
        "weak_topics": weak,
        "solved_count": solved,
        "streak": streak,
    })


# --- Phase 6: Interactive LiveBoard State ---
@app.route("/liveboard/<room_id>", methods=["GET"])
def get_liveboard(room_id):
    return jsonify(liveboard_states.get(room_id, {"room_id": room_id, "strokes": [], "equation": ""}))


@app.route("/liveboard/<room_id>", methods=["POST"])
def save_liveboard(room_id):
    data = request.get_json(silent=True) or {}
    state = {
        "room_id": room_id,
        "strokes": data.get("strokes", []),
        "equation": data.get("equation", ""),
    }
    liveboard_states[room_id] = state
    return jsonify(state)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
