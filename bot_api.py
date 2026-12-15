<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta name="theme-color" content="#050811" />
  <title>MathX — AI Math Tutor</title>

  <!-- Premium Google Fonts: Inter + JetBrains Mono -->
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet" />

  <!-- KaTeX for Sharp Textbook Math Equations -->
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" />
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>

  <style>
    :root {
      --bg-obsidian: #04060d;
      --bg-midnight: #0a1022;
      --surface: rgba(15, 23, 42, 0.65);
      --border: rgba(148, 163, 184, 0.14);
      --accent: #38bdf8;
      --accent-indigo: #6366f1;
      --text-main: #f1f5f9;
      --text-muted: #94a3b8;
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
      -webkit-tap-highlight-color: transparent;
    }

    body {
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      background: radial-gradient(circle at 50% 0%, var(--bg-midnight) 0%, var(--bg-obsidian) 70%);
      color: var(--text-main);
      height: 100dvh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      padding-top: env(safe-area-inset-top);
      padding-bottom: env(safe-area-inset-bottom);
    }

    /* Thin Custom Scrollbar */
    ::-webkit-scrollbar { width: 4px; }
    ::-webkit-scrollbar-thumb {
      background: rgba(148, 163, 184, 0.22);
      border-radius: 4px;
    }

    /* Top Minimal Header */
    .topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 14px 20px;
      border-bottom: 1px solid var(--border);
      background: rgba(4, 6, 13, 0.65);
      backdrop-filter: blur(12px);
      z-index: 10;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 700;
      font-size: 1.05rem;
      letter-spacing: -0.02em;
    }

    /* Glowing 3D MathX Ring Logo */
    .logo-ring {
      width: 28px;
      height: 28px;
      border-radius: 50%;
      border: 2px solid var(--accent);
      box-shadow: 0 0 14px rgba(56, 189, 248, 0.55), inset 0 0 8px rgba(99, 102, 241, 0.5);
      display: grid;
      place-items: center;
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.78rem;
      color: var(--accent);
    }

    /* Coach Mode vs Direct Solve Toggle */
    .mode-switch {
      display: flex;
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 3px;
      gap: 2px;
    }

    .mode-btn {
      border: none;
      background: transparent;
      color: var(--text-muted);
      font-size: 0.76rem;
      font-weight: 500;
      padding: 5px 12px;
      border-radius: 999px;
      cursor: pointer;
      transition: all 0.2s ease;
    }

    .mode-btn.active {
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.22), rgba(99, 102, 241, 0.22));
      color: #ffffff;
      border: 1px solid rgba(56, 189, 248, 0.35);
    }

    /* Chat Container */
    .chat-area {
      flex: 1;
      overflow-y: auto;
      padding: 20px 16px 120px;
      max-width: 780px;
      width: 100%;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 18px;
    }

    /* Empty Hero State */
    .hero {
      margin: auto 0;
      text-align: center;
      padding: 20px 10px;
      animation: fadeIn 0.4s ease;
    }

    .hero-orb {
      width: 68px;
      height: 68px;
      margin: 0 auto 18px;
      border-radius: 50%;
      border: 2.5px solid var(--accent);
      box-shadow: 0 0 32px rgba(56, 189, 248, 0.35), inset 0 0 18px rgba(99, 102, 241, 0.45);
      display: grid;
      place-items: center;
      font-family: 'JetBrains Mono', monospace;
      font-size: 1.5rem;
      font-weight: 700;
      color: #e0f2fe;
    }

    .hero h1 {
      font-size: 1.45rem;
      font-weight: 600;
      letter-spacing: -0.02em;
      margin-bottom: 6px;
    }

    .hero p {
      color: var(--text-muted);
      font-size: 0.88rem;
      margin-bottom: 22px;
    }

    .chips {
      display: flex;
      flex-wrap: wrap;
      justify-content: center;
      gap: 8px;
    }

    .chip {
      background: rgba(15, 23, 42, 0.75);
      border: 1px solid var(--border);
      color: var(--text-main);
      padding: 8px 14px;
      border-radius: 999px;
      font-size: 0.8rem;
      cursor: pointer;
      transition: border-color 0.2s, transform 0.15s;
    }

    .chip:hover { border-color: rgba(56, 189, 248, 0.45); }

    /* Message Bubbles */
    .msg {
      display: flex;
      flex-direction: column;
      max-width: 88%;
      animation: fadeIn 0.25s ease;
    }

    .msg.user {
      align-self: flex-end;
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.16), rgba(99, 102, 241, 0.18));
      border: 1px solid rgba(56, 189, 248, 0.28);
      padding: 11px 16px;
      border-radius: 18px 18px 4px 18px;
      font-size: 0.93rem;
      line-height: 1.5;
    }

    .msg.bot {
      align-self: flex-start;
      width: 100%;
      max-width: 100%;
      background: rgba(13, 19, 35, 0.55);
      border: 1px solid var(--border);
      padding: 16px 18px;
      border-radius: 18px;
      font-size: 0.94rem;
      line-height: 1.65;
    }

    .msg.bot code, .katex {
      font-family: 'JetBrains Mono', monospace;
    }

    /* 2. Final Answer Highlight Box */
    .final-answer-card {
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.10), rgba(99, 102, 241, 0.08));
      border-left: 3px solid #38bdf8;
      border-radius: 12px;
      padding: 12px 16px;
      margin-top: 12px;
      font-weight: 500;
    }

    /* 3. Smooth Skeleton Shimmer Loader */
    .shimmer-wrap {
      display: flex;
      flex-direction: column;
      gap: 9px;
      padding: 4px 0;
    }

    .shimmer-line {
      height: 12px;
      border-radius: 6px;
      background: linear-gradient(90deg, rgba(255,255,255,0.04) 25%, rgba(56,189,248,0.16) 50%, rgba(255,255,255,0.04) 75%);
      background-size: 200% 100%;
      animation: shimmer 1.4s infinite linear;
    }

    @keyframes shimmer {
      0% { background-position: 200% 0; }
      100% { background-position: -200% 0; }
    }

    @keyframes fadeIn {
      from { opacity: 0; transform: translateY(6px); }
      to { opacity: 1; transform: translateY(0); }
    }

    /* Bottom Floating Input Wrapper */
    .input-dock {
      position: fixed;
      bottom: 0;
      left: 0;
      right: 0;
      padding: 12px 16px calc(14px + env(safe-area-inset-bottom));
      background: linear-gradient(to top, var(--bg-obsidian) 65%, transparent);
    }

    /* 1. Premium Glass Input Capsule */
    .chat-input-capsule {
      max-width: 780px;
      margin: 0 auto;
      display: flex;
      align-items: flex-end;
      gap: 8px;
      padding: 8px 10px 8px 14px;
      background: rgba(13, 19, 35, 0.78);
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      border: 1px solid rgba(148, 163, 184, 0.16);
      border-radius: 22px;
      transition: border-color 0.25s ease, box-shadow 0.25s ease;
    }

    .chat-input-capsule:focus-within {
      border-color: rgba(56, 189, 248, 0.55);
      box-shadow: 0 0 24px rgba(56, 189, 248, 0.16);
    }

    textarea {
      flex: 1;
      background: transparent;
      border: none;
      outline: none;
      color: var(--text-main);
      font-family: inherit;
      font-size: 0.94rem;
      line-height: 1.45;
      max-height: 130px;
      resize: none;
      padding: 6px 0;
    }

    textarea::placeholder { color: #64748b; }

    .icon-btn {
      width: 36px;
      height: 36px;
      border-radius: 50%;
      border: none;
      background: rgba(255, 255, 255, 0.05);
      color: var(--text-muted);
      display: grid;
      place-items: center;
      cursor: pointer;
      flex-shrink: 0;
      transition: background 0.2s, color 0.2s, transform 0.12s;
    }

    .icon-btn:hover { background: rgba(255, 255, 255, 0.1); color: #fff; }

    .send-btn {
      background: linear-gradient(135deg, #38bdf8, #6366f1);
      color: #030712;
      font-weight: 700;
    }

    /* 4. Button Press Micro-Interaction */
    button:active { transform: scale(0.96); }

    .preview-tag {
      max-width: 780px;
      margin: 0 auto 6px;
      font-size: 0.78rem;
      color: var(--accent);
      display: none;
      align-items: center;
      gap: 8px;
      padding-left: 8px;
    }
  </style>
</head>
<body>

  <!-- Top Bar -->
  <header class="topbar">
    <div class="brand">
      <div class="logo-ring">X</div>
      <span>MathX</span>
    </div>

    <div class="mode-switch" role="group" aria-label="Tutor Mode">
      <button class="mode-btn active" id="btnSolve" onclick="setMode('solve')">Direct Solve</button>
      <button class="mode-btn" id="btnCoach" onclick="setMode('coach')">Coach Mode</button>
    </div>
  </header>

  <!-- Main Chat Feed -->
  <main class="chat-area" id="chatArea">
    <div class="hero" id="heroScreen">
      <div class="hero-orb">∫x</div>
      <h1>What are we solving today?</h1>
      <p>Step-by-step proofs, calculus, matrices &amp; exam prep</p>

      <div class="chips">
        <button class="chip" onclick="quickAsk('Solve dy/dx + 2y = e^(3x) step by step')">∫ Differential Equation</button>
        <button class="chip" onclick="quickAsk('Find eigenvalues of matrix [[2, 1], [1, 2]]')">⊞ Matrix Eigenvalues</button>
        <button class="chip" onclick="quickAsk('Integrate x^2 * sin(x) dx')">∑ Integration by Parts</button>
      </div>
    </div>
  </main>

  <!-- Floating Glass Input Capsule -->
  <div class="input-dock">
    <div class="preview-tag" id="filePreview">
      <span id="fileName"></span>
      <button class="icon-btn" style="width:20px;height:20px;font-size:11px;" onclick="clearFile()">✕</button>
    </div>

    <div class="chat-input-capsule">
      <input type="file" id="fileInput" accept="image/*,.pdf" hidden onchange="handleFile(event)" />
      <button class="icon-btn" title="Upload Photo or PDF" onclick="document.getElementById('fileInput').click()">
        <svg width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
          <path d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48"/>
        </svg>
      </button>

      <textarea id="promptInput" rows="1" placeholder="Ask any math problem or upload photo..." onkeydown="handleKey(event)" oninput="autoGrow(this)"></textarea>

      <button class="icon-btn send-btn" title="Send" onclick="sendMessage()">
        <svg width="17" height="17" fill="none" stroke="currentColor" stroke-width="2.4" viewBox="0 0 24 24">
          <path d="M5 12h14M12 5l7 7-7 7"/>
        </svg>
      </button>
    </div>
  </div>

  <script>
    // Replace with your live Render backend URL
    const API_URL = "https://mathgpt-pro.onrender.com/chat";

    let currentMode = "solve";
    let attachedFile = null;

    function setMode(mode) {
      currentMode = mode;
      document.getElementById("btnSolve").classList.toggle("active", mode === "solve");
      document.getElementById("btnCoach").classList.toggle("active", mode === "coach");
      if (navigator.vibrate) navigator.vibrate(10);
    }

    function autoGrow(el) {
      el.style.height = "auto";
      el.style.height = el.scrollHeight + "px";
    }

    function handleKey(e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    }

    function quickAsk(text) {
      document.getElementById("promptInput").value = text;
      sendMessage();
    }

    function handleFile(e) {
      const file = e.target.files[0];
      if (!file) return;
      attachedFile = file;
      document.getElementById("fileName").textContent = "📎 " + file.name;
      document.getElementById("filePreview").style.display = "flex";
    }

    function clearFile() {
      attachedFile = null;
      document.getElementById("fileInput").value = "";
      document.getElementById("filePreview").style.display = "none";
    }

    function renderMath(el) {
      if (window.renderMathInElement) {
        renderMathInElement(el, {
          delimiters: [
            { left: "$$", right: "$$", display: true },
            { left: "$", right: "$", display: false }
          ],
          throwOnError: false
        });
      }
    }

    function formatBotReply(text) {
      // Highlight "Final Answer:" line inside the glowing card
      return text
        .replace(/\n/g, "<br>")
        .replace(/(Final Answer[:\-].*?)(<br>|$)/gi, '<div class="final-answer-card">$1</div>');
    }

    async function sendMessage() {
      const input = document.getElementById("promptInput");
      const query = input.value.trim();
      if (!query && !attachedFile) return;

      if (navigator.vibrate) navigator.vibrate(10);

      const hero = document.getElementById("heroScreen");
      if (hero) hero.remove();

      const chatArea = document.getElementById("chatArea");

      // User Message Bubble
      const userDiv = document.createElement("div");
      userDiv.className = "msg user";
      userDiv.textContent = query || `Uploaded: ${attachedFile.name}`;
      chatArea.appendChild(userDiv);

      input.value = "";
      input.style.height = "auto";

      // Bot Skeleton Shimmer Bubble
      const botDiv = document.createElement("div");
      botDiv.className = "msg bot";
      botDiv.innerHTML = `
        <div class="shimmer-wrap">
          <div class="shimmer-line" style="width: 85%"></div>
          <div class="shimmer-line" style="width: 65%"></div>
          <div class="shimmer-line" style="width: 45%"></div>
        </div>
      `;
      chatArea.appendChild(botDiv);
      chatArea.scrollTop = chatArea.scrollHeight;

      try {
        const formData = new FormData();
        formData.append("message", query);
        formData.append("mode", currentMode);
        if (attachedFile) formData.append("file", attachedFile);
        clearFile();

        const res = await fetch(API_URL, { method: "POST", body: formData });
        const data = await res.json();

        botDiv.innerHTML = formatBotReply(data.reply || data.response || "No response received.");
        renderMath(botDiv);
      } catch (err) {
        botDiv.innerHTML = `<span style="color:#f87171;">Server waking up or network error. Please try again in a few seconds.</span>`;
      }

      chatArea.scrollTop = chatArea.scrollHeight;
    }
  </script>
</body>
</html>
