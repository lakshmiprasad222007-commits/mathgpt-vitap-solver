import ast
import base64
import hashlib
import io
import json
import math
import operator
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from datetime import datetime, timezone

from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    jsonify,
    make_response,
    request,
    send_from_directory,
    stream_with_context,
)
from flask_cors import CORS
from google import genai
from google.genai import types
from pypdf import PdfReader

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=BASE_DIR)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB upload cap
CORS(app, resources={r"/*": {"origins": "*"}})

# ==============================================================================
# Configuration (override safely via Render Environment Variables)
# ==============================================================================
SUPABASE_URL = os.getenv(
    "SUPABASE_URL", "https://fjtiiwcdtekwtoiculuj.supabase.co"
).rstrip("/")
SUPABASE_KEY = os.getenv(
    "SUPABASE_KEY", "sb_publishable_vswDHswEkdEcKWOX6MnuQw__TDYkXcZ"
)

CACHE_FILE = os.getenv("MATHX_CACHE_FILE", "/tmp/mathgpt_cache.json")
MAX_CACHE_ITEMS = 250
MAX_USERS = 200
MAX_SESSIONS_PER_USER = 40
MAX_MESSAGES_PER_SESSION = 40
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 120
MAX_IMAGE_BYTES = 5 * 1024 * 1024
REQUEST_DEADLINE_SEC = 75.0  # safely below Gunicorn --timeout 120

DEFAULT_FLASH_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
]
DEFAULT_LITE_MODELS = [
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]


def _log(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[MathX {ts}] {msg}", flush=True)


def _load_api_keys() -> list[str]:
    keys: list[str] = []
    raw_multi = os.getenv("GEMINI_API_KEYS", "")
    if raw_multi:
        for item in raw_multi.split(","):
            k = item.strip()
            if k and k not in keys:
                keys.append(k)
    for var_name in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY_2",
        "GEMINI_API_KEY_3",
        "GEMINI_API_KEY_4",
    ):
        val = os.getenv(var_name, "").strip()
        if val and val not in keys:
            keys.append(val)
    return keys


def _load_configured_models() -> list[str]:
    raw = os.getenv("GEMINI_MODELS", "").strip()
    if not raw:
        return []
    out: list[str] = []
    for m in raw.split(","):
        m = m.strip()
        if m and m not in out:
            out.append(m)
    return out


API_KEYS = _load_api_keys()
ENV_MODELS = _load_configured_models()

# ==============================================================================
# Thread-safe Runtime State (safe under Gunicorn --threads 4)
# ==============================================================================
client_lock = threading.Lock()
_clients: dict[int, genai.Client] = {}

cooldown_lock = threading.Lock()
_pair_cooldowns: dict[tuple[int, str], float] = {}
_key_cooldowns: dict[int, float] = {}
_discovered_models: dict[int, tuple[list[str], float]] = {}

cache_lock = threading.Lock()
_answer_cache: "OrderedDict[str, dict]" = OrderedDict()

session_lock = threading.Lock()
_sessions: dict[str, "OrderedDict[str, dict]"] = {}

pdf_lock = threading.Lock()
_pdf_state: dict = {"loaded": False, "filename": "", "chunks": [], "sig": "nopdf"}

auth_lock = threading.Lock()
_auth_cache: dict[str, tuple[str | None, float]] = {}


def _get_client(key_idx: int) -> genai.Client:
    with client_lock:
        if key_idx not in _clients:
            _clients[key_idx] = genai.Client(api_key=API_KEYS[key_idx])
        return _clients[key_idx]


def _load_cache_from_disk() -> None:
    try:
        if not os.path.exists(CACHE_FILE):
            return
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            with cache_lock:
                for k, v in list(data.items())[-MAX_CACHE_ITEMS:]:
                    if isinstance(v, dict) and isinstance(v.get("text"), str):
                        _answer_cache[k] = v
            _log(f"Loaded {len(_answer_cache)} cached answers from disk.")
    except Exception as exc:
        _log(f"Cache disk load skipped: {exc}")


def _save_cache_to_disk() -> None:
    try:
        with cache_lock:
            snapshot = dict(_answer_cache)
        tmp_path = CACHE_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False)
        os.replace(tmp_path, CACHE_FILE)
    except Exception as exc:
        _log(f"Cache disk save skipped: {exc}")


_load_cache_from_disk()

# ==============================================================================
# Safe Python AST Calculator (no eval/exec)
# ==============================================================================
_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_SAFE_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _safe_factorial(n):
    if not isinstance(n, (int, float)) or n != int(n) or n < 0 or n > 170:
        raise ValueError("factorial out of range")
    return math.factorial(int(n))


def _safe_sqrt(x):
    if x < 0:
        raise ValueError("negative sqrt")
    return math.sqrt(x)


def _safe_log(x, base=math.e):
    if x <= 0 or base <= 0 or base == 1:
        raise ValueError("invalid log")
    return math.log(x, base)


_SAFE_FUNCS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "sqrt": _safe_sqrt,
    "log": _safe_log,
    "ln": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "abs": abs,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
    "factorial": _safe_factorial,
    "gcd": lambda a, b: math.gcd(int(a), int(b)),
}


def _eval_ast_node(node):
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        raise ValueError("disallowed constant")
    if isinstance(node, ast.Name):
        if node.id in _SAFE_CONSTS:
            return _SAFE_CONSTS[node.id]
        raise ValueError(f"disallowed name: {node.id}")
    if isinstance(node, ast.UnaryOp):
        op_fn = _SAFE_UNARYOPS.get(type(node.op))
        if not op_fn:
            raise ValueError("disallowed unary op")
        return op_fn(_eval_ast_node(node.operand))
    if isinstance(node, ast.BinOp):
        op_fn = _SAFE_BINOPS.get(type(node.op))
        if not op_fn:
            raise ValueError("disallowed binary op")
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > 1000 or abs(left) > 1e9:
                raise ValueError("power too large")
        res = op_fn(left, right)
        if isinstance(res, complex) or (
            isinstance(res, float) and not math.isfinite(res)
        ):
            raise ValueError("non-finite result")
        return res
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise ValueError("disallowed call")
        fn = _SAFE_FUNCS.get(node.func.id)
        if not fn or len(node.args) > 2:
            raise ValueError("disallowed function")
        args = [_eval_ast_node(a) for a in node.args]
        res = fn(*args)
        if isinstance(res, float) and not math.isfinite(res):
            raise ValueError("non-finite result")
        return res
    raise ValueError("disallowed expression")


def calculate_safe(expr: str) -> str | None:
    cleaned = expr.strip()
    if not cleaned or len(cleaned) > 160:
        return None
    cleaned = (
        cleaned.replace("^", "**")
        .replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
        .replace("π", "pi")
        .replace("√", "sqrt")
    )
    try:
        tree = ast.parse(cleaned, mode="eval")
        val = _eval_ast_node(tree)
        if isinstance(val, float):
            if val.is_integer():
                return str(int(val))
            return f"{val:.8g}"
        return str(val)
    except Exception:
        return None


def _maybe_precalculate(message: str) -> str:
    msg = message.strip()
    candidate = re.sub(
        r"^(?:calculate|compute|evaluate|what\s+is|find\s+value\s+of|solve)\s+",
        "",
        msg,
        flags=re.IGNORECASE,
    ).strip(" ?=.")
    # Only try pure numeric/function expressions (no free variables like x, y)
    if re.fullmatch(r"[0-9a-zA-Z\s+\-*/^().,×÷−π√]+", candidate) and re.search(
        r"\d", candidate
    ):
        val = calculate_safe(candidate)
        if val is not None:
            return f"\n[VERIFIED PYTHON AST CALCULATION]: {candidate} = {val}\n"
    return ""


# ==============================================================================
# Syllabus PDF RAG Chunking & Keyword Retrieval
# ==============================================================================
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "into", "your", "about", "what", "which", "when",
    "where", "how", "why", "can", "will", "give", "find", "solve", "step",
    "steps", "please", "telugu", "cheppu", "explain", "show", "pdf", "notes",
    "question", "problem", "using", "only", "make", "need",
}


def _chunk_text(text: str, size: int = 700, overlap: int = 120) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return []
    chunks: list[str] = []
    start = 0
    step = max(size - overlap, 200)
    while start < len(clean):
        end = start + size
        chunk = clean[start:end].strip()
        if len(chunk) >= 40:
            chunks.append(chunk)
        if end >= len(clean):
            break
        start += step
    return chunks


def load_pdf_chunks(filename: str, raw_bytes: bytes) -> tuple[bool, str]:
    if len(raw_bytes) > MAX_PDF_BYTES:
        return False, "PDF is too large (max 10 MB allowed)."
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        if reader.is_encrypted:
            try:
                res = reader.decrypt("")
                if res == 0:
                    return False, "This PDF is password-protected."
            except Exception:
                return False, "This PDF is password-protected."

        pages_to_read = min(len(reader.pages), MAX_PDF_PAGES)
        all_chunks: list[dict] = []
        for idx in range(pages_to_read):
            try:
                page_text = reader.pages[idx].extract_text() or ""
            except Exception:
                continue
            for c in _chunk_text(page_text):
                tokens = set(re.findall(r"[a-z0-9]{2,}", c.lower())) - _STOPWORDS
                all_chunks.append({"page": idx + 1, "text": c, "tokens": tokens})

        if not all_chunks:
            return (
                False,
                "No readable text found in this PDF (it may be a scanned image PDF).",
            )

        sig = hashlib.sha256(raw_bytes[:65536] + str(len(raw_bytes)).encode()).hexdigest()[:12]
        safe_name = os.path.basename(filename or "syllabus.pdf")[:80]
        with pdf_lock:
            _pdf_state["loaded"] = True
            _pdf_state["filename"] = safe_name
            _pdf_state["chunks"] = all_chunks
            _pdf_state["sig"] = sig

        _log(f"PDF loaded: {safe_name} ({pages_to_read} pages, {len(all_chunks)} chunks)")
        return (
            True,
            f"Loaded {safe_name} ({pages_to_read} pages, {len(all_chunks)} searchable chunks).",
        )
    except Exception as exc:
        _log(f"PDF parse error: {exc}")
        return False, f"Could not read PDF: {exc}"


def search_notes(query: str, top_k: int = 3) -> str:
    with pdf_lock:
        if not _pdf_state["loaded"] or not _pdf_state["chunks"]:
            return ""
        chunks = list(_pdf_state["chunks"])
        fname = _pdf_state["filename"]

    q_tokens = [t for t in re.findall(r"[a-z0-9]{2,}", query.lower()) if t not in _STOPWORDS]
    if not q_tokens:
        selected = chunks[:2]
    else:
        q_set = set(q_tokens)
        scored: list[tuple[int, dict]] = []
        for ch in chunks:
            overlap = len(q_set & ch["tokens"])
            if overlap > 0:
                text_lower = ch["text"].lower()
                freq_boost = sum(min(text_lower.count(t), 3) for t in q_set)
                scored.append((overlap * 10 + freq_boost, ch))
        scored.sort(key=lambda x: x[0], reverse=True)
        selected = [item[1] for item in scored[:top_k]]

    if not selected:
        return ""

    parts = [f"[SYLLABUS PDF CONTEXT from {fname}]"]
    total_chars = 0
    for ch in selected:
        snippet = ch["text"][:750]
        if total_chars + len(snippet) > 2200:
            break
        parts.append(f"(Page {ch['page']}): {snippet}")
        total_chars += len(snippet)
    return "\n".join(parts)


# ==============================================================================
# Domain Guardrail (saves API quota by blocking non-math chatter locally)
# ==============================================================================
_GREETING_RE = re.compile(
    r"^\s*(hi|hii+|hello|hey|namaste|good\s+(morning|afternoon|evening)|thanks|thank\s+you|ok|okay|bye)\s*[!.?]*\s*$",
    re.IGNORECASE,
)

_MATH_KEYWORD_RE = re.compile(
    r"\b("
    r"math|maths|mathematics|solve|solution|calculate|compute|evaluate|simplify|factor|factorize|factorise|"
    r"expand|prove|proof|verify|check|mistake|error|wrong|shortcut|trick|formula|formulas|cheatsheet|"
    r"theorem|lemma|corollary|definition|derive|derivation|equation|equations|inequality|expression|"
    r"algebra|linear|quadratic|cubic|polynomial|roots?|zeros?|discriminant|remainder|binomial|"
    r"matrix|matrices|eigen|eigenvalue|eigenvalues|eigenvector|eigenvectors|determinant|det|transpose|"
    r"inverse|adjoint|rank|cayley|hamilton|gauss|jordan|cramer|echelon|orthogonal|symmetric|hermitian|"
    r"calculus|limit|limits|continuity|differentiable|derivative|differentiate|diff|integral|integrate|"
    r"integration|antiderivative|definite|indefinite|partial|jacobian|taylor|maclaurin|rolle|lagrange|"
    r"l'hopital|lhopital|extrema|maxima|minima|tangent|normal|curvature|radius|asymptote|area|volume|"
    r"ode|pde|differential|bernoulli|exact|linear|homogeneous|particular|wronskian|euler|runge|kutta|"
    r"laplace|fourier|z-transform|convolution|heaviside|unit|step|gamma|beta|bessel|legendre|"
    r"vector|vectors|scalar|dot|cross|gradient|divergence|curl|stokes|green|divergence|flux|line|"
    r"probability|prob|bayes|conditional|random|variable|pdf|pmf|cdf|binomial|poisson|normal|gaussian|"
    r"mean|median|variance|deviation|std|correlation|regression|hypothesis|chi|anova|distribution|"
    r"statistics|permutation|permutations|combination|combinations|factorial|npr|ncr|"
    r"trigonometry|trig|sin|cos|tan|cot|sec|cosec|csc|arcsin|arccos|arctan|theta|alpha|beta|gamma|"
    r"geometry|triangle|circle|parabola|ellipse|hyperbola|conic|line|slope|intercept|distance|midpoint|"
    r"angle|perimeter|surface|cylinder|cone|sphere|polygon|coordinate|locus|chord|arc|"
    r"complex|imaginary|modulus|argument|conjugate|de\s*moivre|polar|argand|"
    r"series|sequence|ap|gp|hp|arithmetic|geometric|harmonic|progression|converge|diverge|ratio|summation|sigma|"
    r"number|prime|composite|gcd|hcf|lcm|modulo|mod|congruence|divisible|fraction|decimal|percentage|percent|ratio|"
    r"proportion|interest|compound|profit|loss|speed|time|work|pipe|cistern|mixture|alligation|"
    r"set|sets|subset|union|intersection|relation|function|domain|range|bijective|injective|surjective|group|ring|graph|plot|"
    r"logarithm|log|ln|exponent|exponential|power|surd|radical|sqrt|"
    r"quiz|mcq|mcqs|study\s*plan|exam|revision|btech|jee|syllabus|chapter|topic|numerical|numericals|problems?|"
    r"previous|simpler|explain|part\s*b|part\s*a|similar|another|next|more|again|telugu|lekkalu|ganitham"
    r")\b",
    re.IGNORECASE,
)

_MATH_SYMBOL_RE = re.compile(
    r"([=+\-*/^√∫∑∏∂∞≈≠≤≥±×÷πθλ²³⁴⁵⁶⁷⁸⁹⁰ˣʸⁿ]|d[a-z]/d[a-z]|\[\[|\d+\s*[a-zA-Z]\b|[a-zA-Z]\s*\^\s*\d|\bf\s*\([a-z]\)|\by\s*\(\d+\))"
)


def _is_math_or_allowed(message: str, mode: str, has_image: bool, pdf_loaded: bool) -> bool:
    if has_image:
        return True
    if not message:
        return mode in ("quiz", "cheatsheet", "studyplan")
    if mode in ("verify", "quiz", "cheatsheet", "studyplan") and len(message) <= 120:
        return True
    if _MATH_SYMBOL_RE.search(message):
        return True
    if _MATH_KEYWORD_RE.search(message):
        return True
    if pdf_loaded and re.search(r"\b(pdf|unit|module|notes|page|slide)\b", message, re.IGNORECASE):
        return True
    return False


# ==============================================================================
# System Prompts (matches index.html Markdown + FINAL ANSWER + Plotly graph)
# ==============================================================================
def _build_system_prompt(mode: str, level: str, want_telugu: bool) -> str:
    level_guide = {
        "foundation": "Explain slowly from basics using very simple numbers and clear intuition.",
        "btech": "Target B.Tech Engineering Mathematics (VIT-AP/JNTU semester exam standard). Be crisp, rigorous, and exam-sheet ready.",
        "jee": "Target JEE Main/Advanced level with sharp logic, trick checks, and fast alternatives.",
    }.get(level, "Target B.Tech Engineering Mathematics standard.")

    lang_rule = (
        "Explain concepts and micro-steps in warm, simple Romanized Telugu (Tenglish) mixed naturally with English math terms, keeping equations and Part B exam sheet in clean standard English."
        if want_telugu
        else "Write explanations in clear, simple English."
    )

    formatting = (
        "CRITICAL FORMATTING RULES:\n"
        "- Do NOT use LaTeX delimiters (no $,$$, \\frac, \\int, \\begin, \\left, \\right, \\implies). "
        "The frontend does NOT render LaTeX; use clean Unicode math symbols instead: "
        "x², x³, e^(2x), √x, ∫, ∑, ⇒, →, ±, ×, ÷, ≠, ≤, ≥, π, θ, λ, ·.\n"
        "- Use clean Markdown headings, tables, and fenced code blocks.\n"
        "- Whenever the user asks to plot/graph a 2D function y = f(x), include a fenced code block "
        "with language tag `graph` containing ONLY valid JSON using JavaScript Math.* syntax, e.g.:\n"
        "```graph\n"
        '{"expr":"Math.pow(x,2) - 4*x + 3","xmin":-2,"xmax":6,"title":"y = x² - 4x + 3"}\n'
        "```\n"
        "- Strictly answer ONLY Mathematics and math-exam preparation questions. Politely decline unrelated non-math queries."
    )

    if mode == "shortcut":
        structure = (
            "Respond with:\n"
            "## ⚡ 30-Second Exam Shortcut\n"
            "- Give the fastest trick/pattern to solve or eliminate options.\n"
            "## Quick Check\n"
            "- Apply the shortcut directly in 2-4 compact lines.\n"
            "> **FINAL ANSWER:** <exact final answer>"
        )
    elif mode == "verify":
        structure = (
            "The student wants their work checked. Respond with:\n"
            "## Step Audit\n"
            "- Check each line for sign, formula, or arithmetic mistakes.\n"
            "## Exact Mistake & Fix\n"
            "- Point out the first wrong step (or confirm all steps are correct).\n"
            "## Corrected Exam Sheet\n"
            "```text\n<clean corrected steps>\n```\n"
            "> **FINAL ANSWER:** <exact verified answer>"
        )
    elif mode == "quiz":
        structure = (
            "Generate 3 exam-oriented MCQs on the requested topic with options (A)-(D), "
            "followed by a separate `## Answer Key & Short Hints` section at the bottom."
        )
    elif mode == "cheatsheet":
        structure = (
            "Create a high-yield revision sheet using compact Markdown tables: "
            "Key Formulas, Standard Results, Common Exam Traps, and 2 Quick Worked Examples."
        )
    elif mode == "studyplan":
        structure = (
            "Create a practical **3-Day Study Plan** broken into Day 1, Day 2, and Day 3 "
            "with focused time blocks, priority topics, practice targets, and quick revision checkpoints."
        )
    else:
        structure = (
            "For every math problem, follow this EXACT 4-part layout:\n"
            "## Formula Table\n"
            "| Step | Formula Used |\n"
            "| :--- | :--- |\n"
            "| ... | ... |\n\n"
            "## PART A — Step-by-Step Understanding\n"
            "- Break down every step clearly so a student understands *why* it works.\n\n"
            "## PART B — Pure Exam Sheet\n"
            "```text\n"
            "Given: ...\n"
            "<concise, direct steps ready to write in an answer booklet>\n"
            "```\n\n"
            "> **FINAL ANSWER:** <exact final result>\n\n"
            "(If a graph is requested, include the ```graph JSON block right before FINAL ANSWER.)"
        )

    return (
        "You are MathGPT (MathX), a precise, student-friendly Mathematics tutor.\n"
        f"{level_guide}\n{lang_rule}\n\n"
        f"{structure}\n\n"
        f"{formatting}"
    )


# ==============================================================================
# Image Parser
# ==============================================================================
_DATA_URL_RE = re.compile(r"^data:(image\/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)
_ALLOWED_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def _parse_image_data_url(data_url: str | None) -> tuple[bytes | None, str | None, str | None]:
    if not data_url:
        return None, None, None
    m = _DATA_URL_RE.match(data_url.strip())
    if not m:
        return None, None, "Invalid image format. Please upload PNG, JPG, or WEBP."
    mime = m.group(1).lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime not in _ALLOWED_MIMES:
        return None, None, f"Unsupported image type: {mime}"
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except Exception:
        return None, None, "Could not decode uploaded image."
    if len(raw) > MAX_IMAGE_BYTES:
        return None, None, "Image is too large (max 5 MB)."
    return raw, mime, None


# ==============================================================================
# Model Routing, Discovery, Error Classification & Resilient Fallback
# ==============================================================================
def _classify_error(exc: Exception) -> tuple[str, float, str]:
    msg = str(exc) or exc.__class__.__name__
    low = msg.lower()
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    code_str = str(code) if code is not None else ""

    if not code_str:
        m = re.search(r"\b(400|401|403|404|429|500|502|503|504)\b", msg)
        if m:
            code_str = m.group(1)

    if code_str in ("401", "403") or "api_key_invalid" in low or "api key not valid" in low or "permission_denied" in low:
        return "auth_error", 600.0, code_str or "403"

    if code_str == "404" or "not found" in low or "not supported for generatecontent" in low:
        return "not_found", 3600.0, "404"

    if code_str == "429" or "resource_exhausted" in low or "rate limit" in low or "quota" in low:
        if "perday" in low or "per day" in low or "daily" in low or "limit: 0" in low:
            return "daily_quota", 1800.0, "429"
        return "rate_limit", 35.0, "429"

    if code_str in ("500", "502", "503", "504") or any(
        k in low for k in ("unavailable", "overloaded", "deadline_exceeded", "timed out", "timeout", "connection", "reset by peer", "high demand")
    ):
        return "transient", 15.0, code_str or "503"

    if code_str == "400" or "invalid_argument" in low:
        return "bad_request", 0.0, "400"

    return "unknown", 10.0, code_str or "err"


def _discover_models(key_idx: int) -> list[str]:
    now = time.monotonic()
    with cooldown_lock:
        cached = _discovered_models.get(key_idx)
        if cached and cached[1] > now:
            return list(cached[0])

    found_flash: list[str] = []
    found_other: list[str] = []
    try:
        client = _get_client(key_idx)
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "").strip()
            if not name or not name.startswith("gemini-"):
                continue
            low = name.lower()
            if any(bad in low for bad in ("embedding", "imagen", "veo", "tts", "audio", "live", "aqa", "robotics", "thinking-exp")):
                continue
            actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None)
            if actions and not any("generatecontent" in str(a).lower() for a in actions):
                continue
            if "flash" in low:
                found_flash.append(name)
            else:
                found_other.append(name)
    except Exception as exc:
        _log(f"Model discovery failed on key #{key_idx + 1}: {exc}")

    # Prefer newest/lite flash first, avoid duplicate names
    found_flash.sort(reverse=True)
    discovered: list[str] = []
    for m in found_flash + found_other[:2]:
        if m not in discovered:
            discovered.append(m)

    with cooldown_lock:
        _discovered_models[key_idx] = (discovered, now + 3600.0)
    if discovered:
        _log(f"Discovered models on key #{key_idx + 1}: {', '.join(discovered[:6])}")
    return discovered


def _get_candidate_models(preferred: str, key_idx: int) -> list[str]:
    base = list(ENV_MODELS) if ENV_MODELS else []
    defaults = DEFAULT_LITE_MODELS if preferred == "flash-lite" else DEFAULT_FLASH_MODELS
    out: list[str] = []
    for m in base + defaults:
        if m not in out:
            out.append(m)
    with cooldown_lock:
        cached = _discovered_models.get(key_idx)
        if cached:
            for m in cached[0]:
                if m not in out:
                    out.append(m)
    return out


def _record_cooldown(key_idx: int, model: str, kind: str, seconds: float) -> None:
    if seconds <= 0:
        return
    until = time.monotonic() + seconds
    with cooldown_lock:
        if kind == "auth_error":
            _key_cooldowns[key_idx] = until
        else:
            _pair_cooldowns[(key_idx, model)] = until


def _clear_cooldown(key_idx: int, model: str) -> None:
    with cooldown_lock:
        _pair_cooldowns.pop((key_idx, model), None)


def _is_available(key_idx: int, model: str, now: float) -> float:
    with cooldown_lock:
        k_until = _key_cooldowns.get(key_idx, 0.0)
        p_until = _pair_cooldowns.get((key_idx, model), 0.0)
    return max(k_until, p_until) - now


def _build_contents(prompt_text: str, img_bytes: bytes | None, img_mime: str | None):
    if img_bytes and img_mime:
        return [types.Part.from_bytes(data=img_bytes, mime_type=img_mime), prompt_text]
    return prompt_text


def _stream_with_fallback(
    preferred_model: str,
    system_instruction: str,
    prompt_text: str,
    img_bytes: bytes | None,
    img_mime: str | None,
):
    """Yields SSE dict events: used_model, chunk, final, or error."""
    if not API_KEYS:
        _log("CRITICAL: GEMINI_API_KEY is not set.")
        yield {
            "used_model": "Config Error",
            "error": "Server API key is missing. Add GEMINI_API_KEY in Render Environment Variables and redeploy.",
        }
        return

    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        temperature=0.2,
        max_output_tokens=4096,
    )
    contents = _build_contents(prompt_text, img_bytes, img_mime)
    deadline = time.monotonic() + REQUEST_DEADLINE_SEC
    last_kind = "unknown"
    last_code = ""
    tried_discovery: set[int] = set()

    # Build ordered (key_idx, model) list
    def build_pairs() -> list[tuple[int, str]]:
        pairs: list[tuple[int, str]] = []
        max_len = max(len(_get_candidate_models(preferred_model, i)) for i in range(len(API_KEYS)))
        for m_pos in range(max_len):
            for k_idx in range(len(API_KEYS)):
                models = _get_candidate_models(preferred_model, k_idx)
                if m_pos < len(models):
                    pair = (k_idx, models[m_pos])
                    if pair not in pairs:
                        pairs.append(pair)
        return pairs

    # Pass 1: streaming across healthy candidates (immediately skips cooled-down pairs)
    pairs = build_pairs()
    attempted_any = False
    for pass_num in (1, 2):
        now = time.monotonic()
        if now >= deadline:
            break

        # On pass 1 prefer immediately available pairs; on pass 2 also try non-streaming fallback
        use_streaming = pass_num == 1
        current_pairs = build_pairs() if pass_num == 2 else pairs
        idx = 0

        # Sort pass 2 so soonest-available pairs go first (excluding auth-dead and 404-dead)
        if pass_num == 2:
            if attempted_any:
                remaining = deadline - time.monotonic()
                if remaining > 6:
                    sleep_s = min(1.5 + random.uniform(0.1, 0.7), remaining - 4)
                    time.sleep(max(0.2, sleep_s))
            scored = []
            now2 = time.monotonic()
            for p in current_pairs:
                wait_left = _is_available(p[0], p[1], now2)
                if wait_left > 120:
                    continue
                scored.append((max(0.0, wait_left), p))
            scored.sort(key=lambda x: x[0])
            current_pairs = [item[1] for item in scored[:6]]

        while idx < len(current_pairs):
            key_idx, model = current_pairs[idx]
            idx += 1
            now = time.monotonic()
            if now >= deadline:
                break

            wait_left = _is_available(key_idx, model, now)
            if pass_num == 1 and wait_left > 0:
                continue
            if pass_num == 2 and wait_left > 120:
                continue
            if pass_num == 2 and wait_left > 0:
                remaining = deadline - now
                if wait_left <= 4.0 and remaining > wait_left + 8.0:
                    time.sleep(wait_left + 0.1)
                else:
                    continue

            attempted_any = True
            t0 = time.monotonic()
            _log(f"ATTEMPT p={pass_num} key=#{key_idx+1} model={model} stream={use_streaming}")
            try:
                client = _get_client(key_idx)
                if use_streaming:
                    acc_parts: list[str] = []
                    stream = client.models.generate_content_stream(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                    announced = False
                    for chunk in stream:
                        text = getattr(chunk, "text", None) or ""
                        if not text:
                            continue
                        if not announced:
                            announced = True
                            yield {"used_model": model}
                        acc_parts.append(text)
                        yield {"chunk": text}

                    full_text = "".join(acc_parts).strip()
                    if not full_text:
                        raise RuntimeError("Empty response from model")

                    _clear_cooldown(key_idx, model)
                    _log(f"OK p={pass_num} key=#{key_idx+1} model={model} chars={len(full_text)} dt={time.monotonic()-t0:.2f}s")
                    yield {"used_model": model, "final": full_text}
                    return
                else:
                    resp = client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                    full_text = (getattr(resp, "text", None) or "").strip()
                    if not full_text:
                        raise RuntimeError("Empty response from model")

                    _clear_cooldown(key_idx, model)
                    _log(f"OK p={pass_num} key=#{key_idx+1} model={model} chars={len(full_text)} dt={time.monotonic()-t0:.2f}s")
                    yield {"used_model": model, "final": full_text}
                    return

            except Exception as exc:
                # If partial text was ALREADY sent during streaming, finish gracefully without duplicating output
                if use_streaming and "acc_parts" in locals() and acc_parts:
                    partial = "".join(acc_parts).strip()
                    _log(f"MID-STREAM CUT key=#{key_idx+1} model={model}: {exc}")
                    yield {
                        "used_model": model,
                        "final": partial + "\n\n*(Stream interrupted briefly — send again if the last steps got cut off.)*",
                    }
                    return

                kind, cd_sec, status = _classify_error(exc)
                last_kind, last_code = kind, status
                _record_cooldown(key_idx, model, kind, cd_sec)
                short_err = str(exc).replace("\n", " ")[:180]
                _log(f"FAIL p={pass_num} key=#{key_idx+1} model={model} status={status} kind={kind} cd={cd_sec:.0f}s err={short_err}")

                # Auto-discover valid models once per key if a default model returned 404
                if kind == "not_found" and key_idx not in tried_discovery:
                    tried_discovery.add(key_idx)
                    discovered = _discover_models(key_idx)
                    for dm in discovered:
                        new_pair = (key_idx, dm)
                        if new_pair not in current_pairs:
                            current_pairs.append(new_pair)

    # All live attempts failed — explain clearly with real status
    if last_kind == "auth_error":
        msg = "API key rejected by Gemini (401/403). Check GEMINI_API_KEY in Render Environment Variables."
    elif last_kind == "daily_quota":
        msg = "Today's free-tier Gemini API quota is exhausted (429). Wait for quota reset or add a backup GEMINI_API_KEY_2 in Render."
    elif last_kind == "rate_limit":
        msg = "Rate limit hit (429). Please wait 20–30 seconds and send again."
    elif last_kind == "transient":
        msg = "Gemini servers are temporarily overloaded (503). Please try again in 10 seconds."
    else:
        msg = f"Could not reach Gemini right now ({last_code or 'busy'}). Please retry in a few seconds."

    yield {"used_model": "Busy", "error": msg}


# ==============================================================================
# Supabase Auth Verification (cached briefly for low latency)
# ==============================================================================
def _get_user_id(auth_header: str | None) -> str | None:
    if not auth_header or not auth_header.startswith("Bearer "):
        return None
    token = auth_header[7:].strip()
    if not token or not SUPABASE_URL or not SUPABASE_KEY:
        return None

    now = time.monotonic()
    with auth_lock:
        cached = _auth_cache.get(token)
        if cached and cached[1] > now:
            return cached[0]

    uid: str | None = None
    ttl = 30.0
    try:
        req = urllib.request.Request(
            f"{SUPABASE_URL}/auth/v1/user",
            headers={
                "Authorization": f"Bearer {token}",
                "apikey": SUPABASE_KEY,
                "Accept": "application/json",
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                uid = payload.get("id")
                ttl = 300.0
    except urllib.error.HTTPError:
        uid = None
    except Exception as exc:
        _log(f"Supabase auth check skipped: {exc}")
        uid = None

    with auth_lock:
        if len(_auth_cache) > 500:
            _auth_cache.clear()
        _auth_cache[token] = (uid, now + ttl)
    return uid


# ==============================================================================
# In-Memory Session Helpers (per authenticated user)
# ==============================================================================
def _save_turn(user_id: str | None, session_id: str, user_msg: str, ai_msg: str) -> None:
    if not user_id or not session_id:
        return
    now_str = datetime.now(timezone.utc).isoformat()
    title = (user_msg.strip()[:48] or "Math Chat").replace("\n", " ")

    with session_lock:
        if user_id not in _sessions:
            if len(_sessions) >= MAX_USERS:
                oldest_uid = next(iter(_sessions))
                _sessions.pop(oldest_uid, None)
            _sessions[user_id] = OrderedDict()

        user_map = _sessions[user_id]
        sess = user_map.get(session_id)
        if not sess:
            sess = {"id": session_id, "title": title, "updated_at": now_str, "messages": []}
            user_map[session_id] = sess
        else:
            sess["updated_at"] = now_str
            user_map.move_to_end(session_id)

        sess["messages"].append({"role": "Student", "message": user_msg})
        sess["messages"].append({"role": "MathGPT", "message": ai_msg})
        if len(sess["messages"]) > MAX_MESSAGES_PER_SESSION:
            sess["messages"] = sess["messages"][-MAX_MESSAGES_PER_SESSION:]

        while len(user_map) > MAX_SESSIONS_PER_USER:
            user_map.popitem(last=False)


# ==============================================================================
# Cache Helpers
# ==============================================================================
def _make_cache_key(
    message: str,
    mode: str,
    level: str,
    want_telugu: bool,
    pdf_sig: str,
    img_bytes: bytes | None,
) -> str:
    norm_msg = " ".join(message.lower().split())
    img_hash = hashlib.sha256(img_bytes).hexdigest()[:16] if img_bytes else "noimg"
    raw = f"{mode}|{level}|{int(want_telugu)}|{pdf_sig}|{img_hash}|{norm_msg}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cache_get(key: str) -> dict | None:
    with cache_lock:
        item = _answer_cache.get(key)
        if item:
            _answer_cache.move_to_end(key)
            return dict(item)
    return None


def _cache_put(key: str, text: str, used_model: str) -> None:
    with cache_lock:
        _answer_cache[key] = {"text": text, "used_model": used_model, "ts": time.time()}
        _answer_cache.move_to_end(key)
        while len(_answer_cache) > MAX_CACHE_ITEMS:
            _answer_cache.popitem(last=False)
    _save_cache_to_disk()


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ==============================================================================
# Routes
# ==============================================================================
@app.route("/")
def serve_home():
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/health")
def health():
    now = time.monotonic()
    with cooldown_lock:
        active_cd = sum(1 for v in _pair_cooldowns.values() if v > now)
        dead_keys = sum(1 for v in _key_cooldowns.values() if v > now)
    with cache_lock:
        cache_count = len(_answer_cache)
    with pdf_lock:
        pdf_loaded = _pdf_state["loaded"]
        pdf_name = _pdf_state["filename"]
    return jsonify(
        {
            "status": "ok",
            "keys_configured": len(API_KEYS),
            "healthy_keys": max(0, len(API_KEYS) - dead_keys),
            "active_model_cooldowns": active_cd,
            "cache_entries": cache_count,
            "pdf_loaded": pdf_loaded,
            "pdf_filename": pdf_name,
        }
    )


@app.route("/pdf_status", methods=["GET"])
def pdf_status():
    with pdf_lock:
        return jsonify(
            {
                "loaded": _pdf_state["loaded"],
                "filename": _pdf_state["filename"],
                "chunks": len(_pdf_state["chunks"]),
            }
        )


@app.route("/upload_pdf", methods=["POST"])
def upload_pdf():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "message": "Please select a PDF file."}), 400
    if not f.filename.lower().endswith(".pdf"):
        return jsonify({"ok": False, "message": "Only .pdf files are supported."}), 400
    raw = f.read()
    ok, msg = load_pdf_chunks(f.filename, raw)
    return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


@app.route("/clear_pdf", methods=["POST"])
def clear_pdf():
    with pdf_lock:
        _pdf_state["loaded"] = False
        _pdf_state["filename"] = ""
        _pdf_state["chunks"] = []
        _pdf_state["sig"] = "nopdf"
    return jsonify({"ok": True, "message": "Syllabus PDF cleared."})


@app.route("/sessions", methods=["GET"])
def list_sessions():
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"sessions": []})
    with session_lock:
        user_map = _sessions.get(uid, OrderedDict())
        out = [
            {"id": s["id"], "title": s["title"], "updated_at": s["updated_at"]}
            for s in reversed(list(user_map.values()))
        ]
    return jsonify({"sessions": out})


@app.route("/sessions/search", methods=["GET"])
def search_sessions():
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"sessions": []})
    q = (request.args.get("q") or "").strip().lower()
    with session_lock:
        user_map = _sessions.get(uid, OrderedDict())
        out = []
        for s in reversed(list(user_map.values())):
            if not q or q in s["title"].lower() or any(
                q in m["message"].lower() for m in s["messages"]
            ):
                out.append({"id": s["id"], "title": s["title"], "updated_at": s["updated_at"]})
    return jsonify({"sessions": out})


@app.route("/sessions/<session_id>", methods=["GET"])
def get_session(session_id: str):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"messages": []})
    with session_lock:
        sess = _sessions.get(uid, {}).get(session_id)
        msgs = list(sess["messages"]) if sess else []
    return jsonify({"messages": msgs})


@app.route("/sessions/<session_id>/export", methods=["GET"])
def export_session(session_id: str):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"error": "Sign in required."}), 401
    with session_lock:
        sess = _sessions.get(uid, {}).get(session_id)
        if not sess or not sess["messages"]:
            return jsonify({"error": "Session empty or not found."}), 404
        lines = [f"MathGPT Export — {sess['title']}", "=" * 48, ""]
        for m in sess["messages"]:
            lines.append(f"[{m['role']}]\n{m['message']}\n")
    resp = make_response("\n".join(lines))
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="mathgpt_{session_id}.txt"'
    return resp


@app.route("/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id: str):
    uid = _get_user_id(request.headers.get("Authorization"))
    if not uid:
        return jsonify({"error": "Sign in required."}), 401
    with session_lock:
        _sessions.get(uid, {}).pop(session_id, None)
    return jsonify({"ok": True})


@app.route("/chat_stream", methods=["POST"])
def chat_stream():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    image_data = data.get("image")
    mode = (data.get("mode") or "solve").strip().lower()
    if mode not in ("solve", "verify", "shortcut", "quiz", "cheatsheet", "studyplan"):
        mode = "solve"
    preferred_model = (data.get("model") or "flash").strip().lower()
    level = (data.get("level") or "btech").strip().lower()
    if level not in ("foundation", "btech", "jee"):
        level = "btech"
    session_id = (data.get("session_id") or f"sess_{int(time.time())}").strip()[:80]
    auth_header = request.headers.get("Authorization")

    img_bytes, img_mime, img_err = _parse_image_data_url(image_data)
    if img_err:
        return Response(
            _sse({"used_model": "Input Error", "error": img_err}),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    want_telugu = bool(
        re.search(r"telugu|\u0c00-\u0c7f", message, re.IGNORECASE)
        or re.search(r"[\u0c00-\u0c7f]", message)
    )

    with pdf_lock:
        pdf_loaded = _pdf_state["loaded"]
        pdf_sig = _pdf_state["sig"]

    def generate():
        # 1. Local greetings (zero API quota burned)
        if not img_bytes and _GREETING_RE.match(message):
            reply = (
                "Hello! I'm **MathX** — send me any B.Tech, JEE, or foundation maths problem, "
                "upload a question photo, or attach your syllabus PDF to get started."
            )
            yield _sse({"used_model": "MathX Local"})
            yield _sse({"used_model": "MathX Local", "final": reply})
            return

        # 2. Empty prompt guard
        if not message and not img_bytes:
            yield _sse({"used_model": "MathX Local", "error": "Please enter a maths question or upload a problem image."})
            return

        # 3. Strict math-domain guardrail (saves Gemini quota)
        if not _is_math_or_allowed(message, mode, bool(img_bytes), pdf_loaded):
            reply = (
                "I'm **MathX**, focused strictly on **Mathematics & exam preparation**.\n\n"
                "Please ask a maths problem, formula, graph, quiz, or upload a problem photo."
            )
            yield _sse({"used_model": "MathX Guardrail"})
            yield _sse({"used_model": "MathX Guardrail", "final": reply})
            return

        # 4. Cache lookup (instant response + zero quota burned)
        cache_key = _make_cache_key(message, mode, level, want_telugu, pdf_sig, img_bytes)
        cached = _cache_get(cache_key)
        uid = _get_user_id(auth_header)

        if cached and mode != "quiz":
            _log(f"CACHE HIT mode={mode} model={cached['used_model']}")
            badge = f"{cached['used_model']} (cached)"
            _save_turn(uid, session_id, message or f"[{mode.upper()} Image]", cached["text"])
            yield _sse({"used_model": badge})
            yield _sse({"used_model": badge, "final": cached["text"]})
            return

        # 5. Build prompt with RAG context + safe AST pre-calculation (1 API call total)
        pdf_context = search_notes(message) if (pdf_loaded and message) else ""
        ast_context = _maybe_precalculate(message) if message else ""
        prompt_parts = []
        if pdf_context:
            prompt_parts.append(pdf_context)
        if ast_context:
            prompt_parts.append(ast_context)
        user_q = message if message else f"Solve the mathematics problem shown in the attached image using mode: {mode}."
        prompt_parts.append(f"Student Question: {user_q}")
        full_prompt = "\n\n".join(prompt_parts)
        system_instruction = _build_system_prompt(mode, level, want_telugu)

        # 6. Call Gemini with multi-key, multi-model fallback, cooldown, and streaming->unary backup
        final_text = None
        used_model = preferred_model
        had_error = False

        for event in _stream_with_fallback(
            preferred_model=preferred_model,
            system_instruction=system_instruction,
            prompt_text=full_prompt,
            img_bytes=img_bytes,
            img_mime=img_mime,
        ):
            if "used_model" in event:
                used_model = event["used_model"]
            if "final" in event:
                final_text = event["final"]
            if "error" in event:
                had_error = True
                # If live call failed on quiz mode but we had an older cached response, serve it instead of Busy!
                if cached:
                    _log("FALLBACK TO STALE CACHE after live failure")
                    badge = f"{cached['used_model']} (cached)"
                    _save_turn(uid, session_id, message or f"[{mode.upper()} Image]", cached["text"])
                    yield _sse({"used_model": badge})
                    yield _sse({"used_model": badge, "final": cached["text"]})
                    return
                yield _sse(event)
                return
            yield _sse(event)

        if final_text and not had_error:
            if "Stream interrupted briefly" not in final_text:
                _cache_put(cache_key, final_text, used_model)
            _save_turn(uid, session_id, message or f"[{mode.upper()} Image]", final_text)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    _log(f"Starting MathX locally on :{port} | API keys={len(API_KEYS)}")
    app.run(host="0.0.0.0", port=port, threaded=True)
