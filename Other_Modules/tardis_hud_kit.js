/**
 * TARDIS Frontier UI & Telemetry HUD Kit (Zero-CDN, 100% Offline Sovereign)
 * =========================================================================
 * Shared classic script exposing `window.TardisHUD`:
 *   - TardisHUD.auth         : Unified token resolution, headers(), fetch(), copyText()
 *   - TardisHUD.markdown     : Strict two-pass XSS-safe Markdown + <think> + <verify> + syntax highlighting
 *   - TardisHUD.telemetryBar : Live glassmorphism HUD polling /api/telemetry/unified (pauses when hidden)
 *   - TardisHUD.modeSelector : 4-mode inference segmented switcher persisted in localStorage
 *   - TardisHUD.sse          : ReadableStream SSE chat client with rAF delta batching + TTFT / tok/s metrics
 *   - TardisHUD.commandPalette: Reusable Ctrl+K quick jump overlay
 */
(function (global) {
  'use strict';

  if (global.TardisHUD && global.TardisHUD.__version === '2.0-frontier') {
    return;
  }

  // ---------------------------------------------------------------------------
  // 0. Scoped CSS Injection (idempotent, zero CDN)
  // ---------------------------------------------------------------------------
  function injectStyles() {
    if (typeof document === 'undefined') return;
    if (document.getElementById('tardis-hud-kit-css')) return;
    const style = document.createElement('style');
    style.id = 'tardis-hud-kit-css';
    style.textContent = `
      /* === TARDIS HUD TELEMETRY BAR === */
      .tardis-telebar {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 6px;
        padding: 6px 12px;
        background: linear-gradient(180deg, rgba(8, 14, 24, 0.92), rgba(5, 10, 18, 0.88));
        border-bottom: 1px solid rgba(0, 212, 200, 0.22);
        backdrop-filter: blur(14px);
        -webkit-backdrop-filter: blur(14px);
        font-family: ui-monospace, "JetBrains Mono", SFMono-Regular, Menlo, Consolas, monospace;
        font-size: 11px;
        color: #dbeafe;
        line-height: 1.3;
        z-index: 60;
      }
      .tardis-telebar.compact {
        padding: 4px 10px;
        gap: 5px;
        font-size: 10.5px;
      }
      .tardis-telebar-pill {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 3px 9px;
        border-radius: 999px;
        background: rgba(15, 23, 42, 0.78);
        border: 1px solid rgba(148, 163, 184, 0.2);
        color: #cbd5e1;
        white-space: nowrap;
        transition: border-color 0.2s ease, background 0.2s ease;
      }
      .tardis-telebar-pill b {
        color: #f8fafc;
        font-weight: 600;
      }
      .tardis-telebar-pill.is-ok {
        border-color: rgba(16, 185, 129, 0.42);
        background: rgba(16, 185, 129, 0.09);
        color: #a7f3d0;
      }
      .tardis-telebar-pill.is-ok b { color: #6ee7b7; }
      .tardis-telebar-pill.is-warn {
        border-color: rgba(245, 158, 11, 0.48);
        background: rgba(245, 158, 11, 0.11);
        color: #fde68a;
      }
      .tardis-telebar-pill.is-warn b { color: #fbbf24; }
      .tardis-telebar-pill.is-bad {
        border-color: rgba(239, 68, 68, 0.52);
        background: rgba(239, 68, 68, 0.12);
        color: #fecaca;
      }
      .tardis-telebar-pill.is-bad b { color: #f87171; }
      .tardis-telebar-pill.is-cyan {
        border-color: rgba(0, 212, 200, 0.4);
        background: rgba(0, 212, 200, 0.09);
        color: #99f6e4;
      }
      .tardis-telebar-pill.is-cyan b { color: #2dd4bf; }
      .tardis-telebar-pill.is-violet {
        border-color: rgba(168, 85, 247, 0.42);
        background: rgba(168, 85, 247, 0.1);
        color: #e9d5ff;
      }
      .tardis-telebar-pill.is-violet b { color: #c084fc; }
      .tardis-tele-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: currentColor;
        box-shadow: 0 0 8px currentColor;
        flex-shrink: 0;
      }

      /* === TARDIS MODE SELECTOR === */
      .tardis-mode-seg {
        display: inline-flex;
        align-items: center;
        gap: 3px;
        padding: 3px;
        border-radius: 10px;
        background: rgba(6, 11, 20, 0.85);
        border: 1px solid rgba(148, 163, 184, 0.2);
        font-family: ui-monospace, "JetBrains Mono", SFMono-Regular, Menlo, monospace;
        flex-wrap: wrap;
      }
      .tardis-mode-btn {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        padding: 4px 9px;
        border: 1px solid transparent;
        border-radius: 7px;
        background: transparent;
        color: #94a3b8;
        font-family: inherit;
        font-size: 11px;
        font-weight: 600;
        cursor: pointer;
        transition: all 0.16s ease;
        white-space: nowrap;
      }
      .tardis-mode-seg.compact .tardis-mode-btn {
        padding: 3px 7px;
        font-size: 10px;
      }
      .tardis-mode-btn:hover {
        color: #f8fafc;
        background: rgba(255, 255, 255, 0.06);
      }
      .tardis-mode-btn.active {
        color: #03150e;
        background: linear-gradient(135deg, #00d4c8, #10b981);
        border-color: rgba(52, 211, 153, 0.65);
        box-shadow: 0 0 12px rgba(0, 212, 200, 0.35);
      }
      .tardis-mode-btn[data-mode="singularity_deep"].active {
        color: #f8fafc;
        background: linear-gradient(135deg, #7c3aed, #2563eb);
        border-color: rgba(167, 139, 250, 0.65);
        box-shadow: 0 0 12px rgba(139, 92, 246, 0.42);
      }
      .tardis-mode-btn[data-mode="multi_agent_critique"].active {
        color: #160c02;
        background: linear-gradient(135deg, #fbbf24, #f59e0b);
        border-color: rgba(251, 191, 36, 0.7);
        box-shadow: 0 0 12px rgba(245, 158, 11, 0.4);
      }

      /* === MARKDOWN: THINK & VERIFY ACCORDIONS === */
      .tardis-think-box {
        margin: 8px 0 10px;
        border-radius: 10px;
        border: 1px solid rgba(168, 85, 247, 0.36);
        background: linear-gradient(180deg, rgba(24, 16, 46, 0.72), rgba(11, 13, 28, 0.78));
        overflow: hidden;
      }
      .tardis-think-box > summary {
        list-style: none;
        cursor: pointer;
        padding: 7px 12px;
        display: flex;
        align-items: center;
        gap: 8px;
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 11.5px;
        font-weight: 600;
        color: #d8b4fe;
        user-select: none;
        background: rgba(168, 85, 247, 0.1);
      }
      .tardis-think-box > summary::-webkit-details-marker { display: none; }
      .tardis-think-box > summary::after {
        content: "▸";
        margin-left: auto;
        color: #a78bfa;
        transition: transform 0.18s ease;
      }
      .tardis-think-box[open] > summary::after { transform: rotate(90deg); }
      .tardis-think-meta {
        font-size: 10px;
        padding: 1px 6px;
        border-radius: 999px;
        background: rgba(168, 85, 247, 0.22);
        color: #e9d5ff;
      }
      .tardis-think-meta.pulsing {
        animation: tardisPulse 1.1s infinite ease-in-out;
      }
      @keyframes tardisPulse {
        0%, 100% { opacity: 1; }
        50% { opacity: 0.4; }
      }
      .tardis-think-body {
        padding: 10px 13px;
        font-size: 12.5px;
        line-height: 1.55;
        color: #cbd5e1;
        border-top: 1px solid rgba(168, 85, 247, 0.18);
      }

      .tardis-verify-box {
        margin: 8px 0 10px;
        border-radius: 10px;
        border: 1px solid rgba(16, 185, 129, 0.42);
        background: rgba(6, 26, 22, 0.72);
        overflow: hidden;
      }
      .tardis-verify-box.is-warn {
        border-color: rgba(245, 158, 11, 0.48);
        background: rgba(34, 22, 6, 0.72);
      }
      .tardis-verify-box.is-fail {
        border-color: rgba(239, 68, 68, 0.5);
        background: rgba(38, 10, 16, 0.74);
      }
      .tardis-verify-box > summary {
        list-style: none;
        cursor: pointer;
        padding: 7px 12px;
        display: flex;
        align-items: center;
        gap: 8px;
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 11.5px;
        font-weight: 600;
        color: #a7f3d0;
        user-select: none;
      }
      .tardis-verify-box.is-warn > summary { color: #fde68a; }
      .tardis-verify-box.is-fail > summary { color: #fecaca; }
      .tardis-verify-box > summary::-webkit-details-marker { display: none; }
      .tardis-verify-box > summary::after {
        content: "▸";
        margin-left: auto;
        transition: transform 0.18s ease;
      }
      .tardis-verify-box[open] > summary::after { transform: rotate(90deg); }
      .tardis-verify-body {
        padding: 10px 13px;
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 12px;
        line-height: 1.5;
        color: #e2e8f0;
        border-top: 1px solid rgba(255, 255, 255, 0.08);
        white-space: pre-wrap;
        overflow-x: auto;
      }

      /* === MARKDOWN: CODE BLOCKS, TABLES, TYPOGRAPHY === */
      .tardis-code-wrap {
        margin: 10px 0;
        border-radius: 10px;
        overflow: hidden;
        border: 1px solid rgba(148, 163, 184, 0.22);
        background: #060a12;
      }
      .tardis-code-bar {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 5px 11px;
        background: rgba(15, 23, 42, 0.92);
        border-bottom: 1px solid rgba(148, 163, 184, 0.16);
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 11px;
        color: #94a3b8;
      }
      .tardis-code-lang {
        text-transform: lowercase;
        color: #2dd4bf;
        font-weight: 600;
      }
      .tardis-copy-btn {
        background: rgba(255, 255, 255, 0.05);
        border: 1px solid rgba(148, 163, 184, 0.26);
        color: #cbd5e1;
        border-radius: 6px;
        padding: 2px 8px;
        font-size: 10.5px;
        font-family: inherit;
        cursor: pointer;
        transition: all 0.14s ease;
      }
      .tardis-copy-btn:hover {
        border-color: #00d4c8;
        color: #ffffff;
        background: rgba(0, 212, 200, 0.16);
      }
      .tardis-code-pre {
        margin: 0 !important;
        padding: 12px 14px !important;
        overflow-x: auto;
        background: transparent !important;
        border: none !important;
        font-family: ui-monospace, "JetBrains Mono", SFMono-Regular, Menlo, Consolas, monospace !important;
        font-size: 12.5px;
        line-height: 1.55;
        color: #e2e8f0;
        white-space: pre !important;
      }
      .tardis-code-pre code {
        background: transparent !important;
        padding: 0 !important;
        color: inherit;
        font-family: inherit;
      }
      .tardis-inline-code {
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 0.88em;
        background: rgba(148, 163, 184, 0.16);
        color: #5eead4;
        padding: 1px 5px;
        border-radius: 5px;
      }
      .tk-kw { color: #c084fc; font-weight: 600; }
      .tk-str { color: #86efac; }
      .tk-cm { color: #64748b; font-style: italic; }
      .tk-num { color: #fbbf24; }
      .tk-dec { color: #38bdf8; }
      .tk-const { color: #f472b6; }

      .tardis-md-h1, .tardis-md-h2, .tardis-md-h3, .tardis-md-h4 {
        margin: 12px 0 6px;
        font-weight: 700;
        color: #f8fafc;
        line-height: 1.3;
      }
      .tardis-md-h1 { font-size: 1.2em; border-bottom: 1px solid rgba(148, 163, 184, 0.2); padding-bottom: 4px; }
      .tardis-md-h2 { font-size: 1.1em; color: #e2e8f0; }
      .tardis-md-h3 { font-size: 1.02em; color: #5eead4; }
      .tardis-md-h4 { font-size: 0.96em; color: #cbd5e1; }
      .tardis-md-p { margin: 0 0 9px; line-height: 1.6; }
      .tardis-md-p:last-child { margin-bottom: 0; }
      .tardis-md-list { margin: 6px 0 10px 20px; padding: 0; }
      .tardis-md-list li { margin-bottom: 4px; line-height: 1.55; }
      .tardis-md-quote {
        margin: 8px 0;
        padding: 6px 12px;
        border-left: 3px solid #00d4c8;
        background: rgba(0, 212, 200, 0.07);
        border-radius: 0 8px 8px 0;
        color: #cbd5e1;
      }
      .tardis-md-hr {
        border: none;
        border-top: 1px solid rgba(148, 163, 184, 0.2);
        margin: 12px 0;
      }
      .tardis-md-link {
        color: #38bdf8;
        text-decoration: underline;
        text-underline-offset: 2px;
      }
      .tardis-md-link:hover { color: #7dd3fc; }
      .tardis-table-wrap {
        margin: 10px 0;
        overflow-x: auto;
        border-radius: 8px;
        border: 1px solid rgba(148, 163, 184, 0.2);
      }
      .tardis-table {
        width: 100%;
        border-collapse: collapse;
        font-size: 12.5px;
      }
      .tardis-table th, .tardis-table td {
        padding: 7px 10px;
        border-bottom: 1px solid rgba(148, 163, 184, 0.14);
        text-align: left;
      }
      .tardis-table th {
        background: rgba(15, 23, 42, 0.85);
        color: #5eead4;
        font-weight: 600;
      }
      .tardis-table tr:nth-child(even) td {
        background: rgba(255, 255, 255, 0.02);
      }

      /* === STAGE PILL & PERF BADGE === */
      .tardis-stage-bar {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        margin-bottom: 6px;
        padding: 3px 9px;
        border-radius: 999px;
        background: rgba(0, 212, 200, 0.1);
        border: 1px solid rgba(0, 212, 200, 0.32);
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 10.5px;
        color: #5eead4;
      }
      .tardis-perf-badge {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 2px 8px;
        border-radius: 999px;
        background: rgba(16, 185, 129, 0.1);
        border: 1px solid rgba(16, 185, 129, 0.3);
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 10px;
        color: #a7f3d0;
      }

      /* === CTRL+K COMMAND PALETTE === */
      .tardis-cmdk-backdrop {
        position: fixed;
        inset: 0;
        background: rgba(2, 6, 14, 0.72);
        backdrop-filter: blur(8px);
        -webkit-backdrop-filter: blur(8px);
        display: none;
        align-items: flex-start;
        justify-content: center;
        padding-top: 12vh;
        z-index: 99999;
      }
      .tardis-cmdk-backdrop.open { display: flex; }
      .tardis-cmdk-modal {
        width: min(580px, 92vw);
        background: rgba(10, 17, 30, 0.97);
        border: 1px solid rgba(0, 212, 200, 0.45);
        border-radius: 14px;
        box-shadow: 0 24px 60px rgba(0, 0, 0, 0.8), 0 0 28px rgba(0, 212, 200, 0.2);
        overflow: hidden;
        font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
      }
      .tardis-cmdk-input {
        width: 100%;
        padding: 14px 16px;
        background: rgba(4, 8, 16, 0.9);
        border: none;
        border-bottom: 1px solid rgba(148, 163, 184, 0.18);
        color: #f8fafc;
        font-size: 14px;
        outline: none;
      }
      .tardis-cmdk-list {
        max-height: 360px;
        overflow-y: auto;
        padding: 6px;
      }
      .tardis-cmdk-item {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        padding: 9px 12px;
        border-radius: 8px;
        cursor: pointer;
        color: #e2e8f0;
        font-size: 13px;
        border: 1px solid transparent;
      }
      .tardis-cmdk-item:hover,
      .tardis-cmdk-item.active {
        background: rgba(0, 212, 200, 0.14);
        border-color: rgba(0, 212, 200, 0.35);
        color: #ffffff;
      }
      .tardis-cmdk-sub {
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 11px;
        color: #7c8ea3;
      }
      .tardis-cmdk-foot {
        padding: 7px 14px;
        border-top: 1px solid rgba(148, 163, 184, 0.14);
        display: flex;
        justify-content: space-between;
        font-family: ui-monospace, "JetBrains Mono", Menlo, monospace;
        font-size: 10.5px;
        color: #64748b;
      }
    `;
    document.head.appendChild(style);
  }

  // ---------------------------------------------------------------------------
  // 1. Auth & Clipboard Utilities
  // ---------------------------------------------------------------------------
  function readCookie(name) {
    if (typeof document === 'undefined' || !document.cookie) return '';
    const parts = document.cookie.split(';');
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i].trim();
      if (part.startsWith(name + '=')) {
        try {
          return decodeURIComponent(part.slice(name.length + 1));
        } catch (e) {
          return part.slice(name.length + 1);
        }
      }
    }
    return '';
  }

  const auth = {
    getToken() {
      try {
        if (typeof window !== 'undefined' && window.location && window.location.search) {
          const sp = new URLSearchParams(window.location.search);
          const qTok = (sp.get('key') || sp.get('token') || '').trim();
          if (qTok && qTok !== '<GIA_TOKEN>') {
            try { localStorage.setItem('gia_auth_token', qTok); } catch (e) {}
            return qTok;
          }
        }
      } catch (e) {}

      try {
        if (typeof window !== 'undefined' && typeof window.getGlobalAuthToken === 'function') {
          const gt = String(window.getGlobalAuthToken() || '').trim();
          if (gt && gt !== '<GIA_TOKEN>') return gt;
        }
      } catch (e) {}

      try {
        if (typeof window !== 'undefined' && window.GIA_AUTH_TOKEN) {
          const wt = String(window.GIA_AUTH_TOKEN).trim();
          if (wt && wt !== '<GIA_TOKEN>') return wt;
        }
      } catch (e) {}

      try {
        const ls = (
          localStorage.getItem('gia_auth_token') ||
          localStorage.getItem('gia_permanent_token') ||
          sessionStorage.getItem('gia_auth_token') ||
          ''
        ).trim();
        if (ls && ls !== '<GIA_TOKEN>') return ls;
      } catch (e) {}

      const ck = (readCookie('gia_token') || readCookie('gia_auth_token') || '').trim();
      if (ck && ck !== '<GIA_TOKEN>') return ck;
      return '';
    },

    setToken(tok) {
      const clean = String(tok || '').trim();
      try {
        if (clean) {
          localStorage.setItem('gia_auth_token', clean);
          sessionStorage.setItem('gia_auth_token', clean);
          document.cookie = 'gia_token='REDACTED'; path=/; max-age=31536000; SameSite=Lax';
        } else {
          localStorage.removeItem('gia_auth_token');
          sessionStorage.removeItem('gia_auth_token');
        }
      } catch (e) {}
      return clean;
    },

    headers(extra) {
      const out = Object.assign({}, extra || {});
      const tok = auth.getToken();
      if (tok) {
        if (!out['X-GIA-Token'] && !out['x-gia-token']) out['X-GIA-Token'] = tok;
        if (!out['Authorization'] && !out['authorization']) out['Authorization'] = 'Bearer ' + tok;
      }
      return out;
    },

    fetch(url, opts) {
      const options = Object.assign({}, opts || {});
      const isExternal = /^https?:\/\//i.test(String(url)) &&
        typeof window !== 'undefined' &&
        window.location &&
        window.location.origin &&
        window.location.origin.startsWith('http') &&
        !String(url).startsWith(window.location.origin);

      if (!isExternal) {
        options.headers = auth.headers(options.headers);
      }
      return global.fetch(url, options);
    },

    copyText(text) {
      const str = String(text == null ? '' : text);
      if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        return navigator.clipboard.writeText(str).catch(() => fallbackCopy(str));
      }
      return fallbackCopy(str);
    },
  };

  function fallbackCopy(str) {
    return new Promise((resolve, reject) => {
      try {
        const ta = document.createElement('textarea');
        ta.value = str;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-9999px';
        ta.style.left = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        ta.setSelectionRange(0, str.length);
        const ok = document.execCommand('copy');
        document.body.removeChild(ta);
        if (ok) resolve();
        else reject(new Error('execCommand copy failed'));
      } catch (err) {
        reject(err);
      }
    });
  }

  // ---------------------------------------------------------------------------
  // 2. Strict Two-Pass XSS-Safe Markdown Engine + Think/Verify/Syntax Highlight
  // ---------------------------------------------------------------------------
  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function highlightCode(rawCode, lang) {
    const escaped = escapeHtml(rawCode);
    const l = String(lang || '').toLowerCase();
    if (!escaped || l === 'text' || l === 'txt' || l === 'plain') {
      return escaped;
    }

    // Single-pass tokenizer over HTML-escaped text so emitted <span> tags are never re-parsed.
    const tokenRe = new RegExp(
      [
        '(\\/\\/[^\\n]*)',                                                 // 1: // comment
        '(\\/\\*[\\s\\S]*?\\*\\/)',                                        // 2: /* block comment */
        '((?:^|[ \\t])#[^\\n]*)',                                          // 3: # comment (py/sh/yaml)
        '(&quot;(?:\\\\.|(?!&quot;)[^\\n\\\\])*&quot;|&#39;(?:\\\\.|(?!&#39;)[^\\n\\\\])*&#39;|`(?:\\\\.|[^`\\\\])*`)', // 4: strings
        '(@[A-Za-z_][A-Za-z0-9_]*)',                                       // 5: decorators
        '\\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|yield|lambda|pass|raise|in|not|and|or|is|function|const|let|var|new|typeof|instanceof|export|default|switch|case|break|continue|throw|catch|struct|enum|impl|fn|pub|mut|match|int|float|double|void|char|bool|auto|template|namespace|public|private|protected|virtual|override|SELECT|FROM|WHERE|INSERT|INTO|UPDATE|DELETE|CREATE|TABLE|JOIN|LEFT|RIGHT|INNER|GROUP|ORDER|BY|LIMIT|VALUES|SET)\\b', // 6: keywords
        '\\b(True|False|None|true|false|null|undefined|NaN|Infinity|self|this|nullptr)\\b', // 7: constants
        '\\b(\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?|0x[0-9a-fA-F]+)\\b'        // 8: numbers
      ].join('|'),
      'gm'
    );

    const allowHashComments = /^(py|python|sh|bash|zsh|shell|yaml|yml|toml|ini|dockerfile|makefile|r|rb|ruby|perl|conf|cfg|)$/.test(l);

    return escaped.replace(tokenRe, (m, c1, c2, c3, str, dec, kw, cnst, num) => {
      if (c1 || c2) return '<span class="tk-cm">' + m + '</span>';
      if (c3) {
        if (!allowHashComments) return m;
        const lead = c3.match(/^[ \t]*/)[0];
        return lead + '<span class="tk-cm">' + c3.slice(lead.length) + '</span>';
      }
      if (str) return '<span class="tk-str">' + str + '</span>';
      if (dec) return '<span class="tk-dec">' + dec + '</span>';
      if (kw) return '<span class="tk-kw">' + kw + '</span>';
      if (cnst) return '<span class="tk-const">' + cnst + '</span>';
      if (num) return '<span class="tk-num">' + num + '</span>';
      return m;
    });
  }

  function sanitizeUrl(url) {
    const u = String(url || '').trim();
    if (!u) return '';
    if (/^(https?:\/\/|\/|\.\/|\.\.\/|#)/i.test(u)) {
      return u;
    }
    return '';
  }

  function renderInline(rawLine) {
    const inlineCodes = [];
    // Extract inline code BEFORE escaping/formatting so inner * or _ are untouched
    let work = String(rawLine).replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = inlineCodes.length;
      inlineCodes.push('<code class="tardis-inline-code">' + escapeHtml(code) + '</code>');
      return '\x00IC' + idx + '\x00';
    });

    work = escapeHtml(work);

    // Markdown links: [label](url)
    work = work.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => {
      const rawHref = href
        .replace(/&amp;/g, '&')
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'");
      const safe = sanitizeUrl(rawHref);
      if (!safe) return label;
      const isExt = /^https?:\/\//i.test(safe);
      return '<a class="tardis-md-link" href="' + escapeHtml(safe) + '"' +
        (isExt ? ' target="_blank" rel="noopener noreferrer"' : '') + '>' + label + '</a>';
    });

    // Bold (**text** or __text__)
    work = work.replace(/\*\*([^*]+?)\*\*/g, '<strong>$1</strong>');
    work = work.replace(/(^|[\s(])__([^_]+?)__(?=[\s).,!?:;]|$)/g, '$1<strong>$2</strong>');

    // Strikethrough (~~text~~)
    work = work.replace(/~~([^~]+?)~~/g, '<del>$1</del>');

    // Italic (*text*) - avoid touching snake_case identifiers
    work = work.replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, '$1<em>$2</em>');

    // Restore inline codes
    work = work.replace(/\x00IC(\d+)\x00/g, (_, idx) => inlineCodes[Number(idx)] || '');
    return work;
  }

  function buildCodeBlockHtml(lang, code) {
    const cleanLang = (lang || 'text').trim() || 'text';
    const cleanCode = String(code || '').replace(/^\n/, '').replace(/\n$/, '');
    const highlighted = highlightCode(cleanCode, cleanLang);
    return (
      '<div class="tardis-code-wrap">' +
      '<div class="tardis-code-bar">' +
      '<span class="tardis-code-lang">' + escapeHtml(cleanLang) + '</span>' +
      '<button type="button" class="tardis-copy-btn" onclick="window.TardisHUD && window.TardisHUD._copyCodeBtn(this)">Copiar</button>' +
      '</div>' +
      '<pre class="tardis-code-pre"><code>' + highlighted + '</code></pre>' +
      '</div>'
    );
  }

  function parseAttributes(attrStr) {
    const out = {};
    if (!attrStr) return out;
    const re = /([a-zA-Z0-9_-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))/g;
    let m;
    while ((m = re.exec(attrStr)) !== null) {
      out[m[1].toLowerCase()] = m[2] != null ? m[2] : (m[3] != null ? m[3] : m[4]);
    }
    return out;
  }

  function buildVerifyHtml(attrStr, body, isOpenStreaming) {
    const attrs = parseAttributes(attrStr);
    const statusRaw = String(attrs.status || attrs.result || '').toLowerCase();
    const bodyLower = String(body || '').toLowerCase();
    let cls = 'is-pass';
    let icon = '✅';
    let label = 'Verificación Ejecutable Sandbox';

    if (isOpenStreaming) {
      cls = 'is-warn';
      icon = '⏳';
      label = 'Ejecutando Verificación Sandbox…';
    } else if (
      statusRaw === 'fail' || statusRaw === 'failed' || statusRaw === 'error' ||
      (/\b(error|failed|exception|traceback|assertionerror)\b/.test(bodyLower) && !/\b0 failed\b/.test(bodyLower))
    ) {
      cls = 'is-fail';
      icon = '⚠️';
      label = 'Verificación Ejecutable Sandbox · Revisar';
    } else if (statusRaw === 'warn' || statusRaw === 'warning' || statusRaw === 'partial') {
      cls = 'is-warn';
      icon = '⚠️';
      label = 'Verificación Ejecutable Sandbox · Advertencia';
    }

    const extraTag = attrs.tool || attrs.kind || attrs.lang || '';
    const suffix = extraTag ? ' · ' + escapeHtml(extraTag) : '';
    return (
      '<details class="tardis-verify-box ' + cls + '"' + (isOpenStreaming ? ' open' : '') + '>' +
      '<summary><span>' + icon + '</span><span>' + label + suffix + '</span></summary>' +
      '<div class="tardis-verify-body">' + escapeHtml(String(body || '').trim()) + '</div>' +
      '</details>'
    );
  }

  function buildThinkHtml(body, isOpenStreaming) {
    const trimmed = String(body || '').trim();
    const words = trimmed ? trimmed.split(/\s+/).length : 0;
    const meta = isOpenStreaming
      ? '<span class="tardis-think-meta pulsing">pensando…</span>'
      : '<span class="tardis-think-meta">' + words + ' pal.</span>';
    const inner = renderMarkdown(trimmed, { _inThink: true });
    return (
      '<details class="tardis-think-box"' + (isOpenStreaming ? ' open' : '') + '>' +
      '<summary><span>🧠</span><span>Razonamiento Profundo · Singularity Trace</span>' + meta + '</summary>' +
      '<div class="tardis-think-body">' + inner + '</div>' +
      '</details>'
    );
  }

  function isTableSeparator(line) {
    return /^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(line);
  }

  function splitTableRow(line) {
    let s = line.trim();
    if (s.startsWith('|')) s = s.slice(1);
    if (s.endsWith('|')) s = s.slice(0, -1);
    return s.split('|').map((c) => c.trim());
  }

  function renderMarkdown(rawText, opts) {
    injectStyles();
    if (rawText == null || rawText === '') return '';
    const options = opts || {};
    let src = String(rawText).replace(/\r\n?/g, '\n');

    const blocks = [];
    function stash(html) {
      const idx = blocks.length;
      blocks.push(html);
      return '\n@@THUD_BLK_' + idx + '@@\n';
    }

    // PASS 1A: Extract <think>...</think> (and <thought>/<reasoning>) including unclosed streaming tags
    if (!options._inThink) {
      src = src.replace(/<(think|thought|reasoning)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_, _tag, inner) => {
        return stash(buildThinkHtml(inner, false));
      });
      // Unclosed streaming <think> at end of message
      src = src.replace(/<(think|thought|reasoning)\b[^>]*>([\s\S]*)$/i, (_, _tag, inner) => {
        return stash(buildThinkHtml(inner, true));
      });

      // PASS 1B: Extract <verify ...>...</verify> (including unclosed streaming)
      src = src.replace(/<verify\b([^>]*)>([\s\S]*?)<\/verify>/gi, (_, attrs, inner) => {
        return stash(buildVerifyHtml(attrs, inner, false));
      });
      src = src.replace(/<verify\b([^>]*)>([\s\S]*)$/i, (_, attrs, inner) => {
        return stash(buildVerifyHtml(attrs, inner, true));
      });
    }

    // PASS 1C: Extract fenced code blocks BEFORE any inline formatting
    src = src.replace(/```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*?)```/g, (_, lang, code) => {
      return stash(buildCodeBlockHtml(lang, code));
    });
    // Also handle single-line fenced ```lang code``` or unclosed streaming ```lang\n...
    src = src.replace(/```([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*)$/g, (_, lang, code) => {
      return stash(buildCodeBlockHtml(lang, code));
    });

    // PASS 2: Line-oriented block parser (headings, tables, lists, quotes, paragraphs)
    const lines = src.split('\n');
    const htmlOut = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i++;
        continue;
      }

      // Stashed block placeholder
      const phMatch = trimmed.match(/^@@THUD_BLK_(\d+)@@$/);
      if (phMatch) {
        htmlOut.push(blocks[Number(phMatch[1])] || '');
        i++;
        continue;
      }

      // Headings
      const hMatch = line.match(/^\s*(#{1,4})\s+(.+?)\s*#*$/);
      if (hMatch) {
        const lvl = hMatch[1].length;
        htmlOut.push('<h' + lvl + ' class="tardis-md-h' + lvl + '">' + renderInline(hMatch[2]) + '</h' + lvl + '>');
        i++;
        continue;
      }

      // Horizontal rule
      if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
        htmlOut.push('<hr class="tardis-md-hr">');
        i++;
        continue;
      }

      // GFM Table
      if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        const headerCells = splitTableRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes('|') && !/^@@THUD_BLK_\d+@@$/.test(lines[i].trim())) {
          bodyRows.push(splitTableRow(lines[i]));
          i++;
        }
        let tbl = '<div class="tardis-table-wrap"><table class="tardis-table"><thead><tr>';
        for (let c = 0; c < headerCells.length; c++) {
          tbl += '<th>' + renderInline(headerCells[c]) + '</th>';
        }
        tbl += '</tr></thead><tbody>';
        for (let r = 0; r < bodyRows.length; r++) {
          tbl += '<tr>';
          for (let c = 0; c < headerCells.length; c++) {
            tbl += '<td>' + renderInline(bodyRows[r][c] || '') + '</td>';
          }
          tbl += '</tr>';
        }
        tbl += '</tbody></table></div>';
        htmlOut.push(tbl);
        continue;
      }

      // Blockquote
      if (/^\s*>\s?/.test(line)) {
        const qLines = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          qLines.push(renderInline(lines[i].replace(/^\s*>\s?/, '')));
          i++;
        }
        htmlOut.push('<blockquote class="tardis-md-quote">' + qLines.join('<br>') + '</blockquote>');
        continue;
      }

      // Unordered list
      if (/^\s*[-*•]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
          items.push('<li>' + renderInline(lines[i].replace(/^\s*[-*•]\s+/, '')) + '</li>');
          i++;
        }
        htmlOut.push('<ul class="tardis-md-list">' + items.join('') + '</ul>');
        continue;
      }

      // Ordered list
      if (/^\s*\d+[.)]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
          items.push('<li>' + renderInline(lines[i].replace(/^\s*\d+[.)]\s+/, '')) + '</li>');
          i++;
        }
        htmlOut.push('<ol class="tardis-md-list">' + items.join('') + '</ol>');
        continue;
      }

      // Paragraph accumulation until blank line or next block construct
      const paraLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^@@THUD_BLK_\d+@@$/.test(lines[i].trim()) &&
        !/^\s*(#{1,4})\s+/.test(lines[i]) &&
        !/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(lines[i]) &&
        !/^\s*>\s?/.test(lines[i]) &&
        !/^\s*[-*•]\s+/.test(lines[i]) &&
        !/^\s*\d+[.)]\s+/.test(lines[i]) &&
        !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
      ) {
        paraLines.push(renderInline(lines[i]));
        i++;
      }
      if (paraLines.length) {
        htmlOut.push('<p class="tardis-md-p">' + paraLines.join('<br>') + '</p>');
      }
    }

    // Restore any inline block tokens that might have appeared inside a line
    let finalHtml = htmlOut.join('');
    finalHtml = finalHtml.replace(/@@THUD_BLK_(\d+)@@/g, (_, idx) => blocks[Number(idx)] || '');
    return finalHtml;
  }

  function stripTracesForSpeech(rawText) {
    return String(rawText || '')
      .replace(/<(think|thought|reasoning)\b[^>]*>[\s\S]*?<\/\1>/gi, '')
      .replace(/<(think|thought|reasoning)\b[^>]*>[\s\S]*$/i, '')
      .replace(/<verify\b[^>]*>[\s\S]*?<\/verify>/gi, '')
      .replace(/```[\s\S]*?```/g, ' Código adjunto. ')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
      .replace(/[*_#~>]/g, '')
      .replace(/\s+/g, ' ')
      .trim();
  }

  const markdown = {
    escapeHtml,
    highlightCode,
    render: renderMarkdown,
    stripTracesForSpeech,
  };

  function _copyCodeBtn(btn) {
    if (!btn) return;
    const wrap = btn.closest('.tardis-code-wrap');
    const pre = wrap ? wrap.querySelector('pre') : null;
    if (!pre) return;
    auth.copyText(pre.textContent || '').then(() => {
      const prev = btn.textContent;
      btn.textContent = 'Copiado ✓';
      setTimeout(() => { btn.textContent = prev || 'Copiar'; }, 1400);
    }).catch(() => {
      btn.textContent = 'Error';
      setTimeout(() => { btn.textContent = 'Copiar'; }, 1400);
    });
  }

  // ---------------------------------------------------------------------------
  // 3. Unified Live Telemetry Bar (pauses on document.hidden)
  // ---------------------------------------------------------------------------
  function resolveContainer(containerEl) {
    if (!containerEl) return null;
    if (typeof containerEl === 'string') return document.querySelector(containerEl);
    return containerEl;
  }

  const telemetryBar = {
    mount(containerEl, opts) {
      injectStyles();
      const el = resolveContainer(containerEl);
      if (!el) return null;
      const options = Object.assign({ pollMs: 4000, compact: false, baseUrl: '', onData: null }, opts || {});

      const root = document.createElement('div');
      root.className = 'tardis-telebar' + (options.compact ? ' compact' : '');
      root.innerHTML =
        '<span class="tardis-telebar-pill is-cyan" data-k="model"><span class="tardis-tele-dot"></span><b>mundo-sin-censura:latest</b> · conectando…</span>' +
        '<span class="tardis-telebar-pill" data-k="gpu">🎮 GPU -- / -- MiB · --°C</span>' +
        '<span class="tardis-telebar-pill" data-k="perf">⚡ TTFT --ms · -- tok/s</span>' +
        '<span class="tardis-telebar-pill" data-k="gov">🛡️ GOV -- · CPU --°C · PSI --%</span>' +
        '<span class="tardis-telebar-pill is-violet" data-k="cog">🧬 Cache --% · CaS -- · SFI --</span>';

      el.innerHTML = '';
      el.appendChild(root);

      const pModel = root.querySelector('[data-k="model"]');
      const pGpu = root.querySelector('[data-k="gpu"]');
      const pPerf = root.querySelector('[data-k="perf"]');
      const pGov = root.querySelector('[data-k="gov"]');
      const pCog = root.querySelector('[data-k="cog"]');

      let lastData = null;
      let timer = null;
      let destroyed = false;
      let inFlight = false;

      function applyData(d) {
        lastData = d;
        const inf = d.inference || {};
        const gov = d.governor || {};
        const sc = d.semantic_cache || {};
        const cas = d.cas || {};
        const lab = d.frontier_lab || {};
        const ev = d.eval_harness || {};

        // 1. Model & Lane
        const modelName = inf.model || d.default_model || 'mundo-sin-censura:latest';
        const lane = inf.lane || 'temporal_brain';
        const online = inf.online !== false;
        const slotsTxt = inf.total_slots != null
          ? ' · ' + (inf.busy_slots || 0) + '/' + inf.total_slots + ' slots'
          : '';
        pModel.className = 'tardis-telebar-pill ' + (online ? 'is-ok' : 'is-bad');
        pModel.innerHTML = '<span class="tardis-tele-dot"></span><b>' + escapeHtml(modelName) + '</b> · ' + escapeHtml(lane) + escapeHtml(slotsTxt);
        pModel.title = 'Modelo por defecto: ' + modelName + ' | n_ctx: ' + (inf.n_ctx || '--');

        // 2. GPU VRAM & Temp
        const vUsed = Number(gov.vram_used_mb);
        const vTot = Number(gov.vram_total_mb) || 4096;
        const gTemp = Number(gov.gpu_temp_c);
        const vPct = Number.isFinite(vUsed) && vTot > 0 ? (vUsed / vTot) * 100 : 0;
        let gpuCls = 'is-ok';
        if ((Number.isFinite(gTemp) && gTemp >= 82) || vPct >= 95) gpuCls = 'is-bad';
        else if ((Number.isFinite(gTemp) && gTemp >= 70) || vPct >= 85) gpuCls = 'is-warn';
        pGpu.className = 'tardis-telebar-pill ' + gpuCls;
        const vStr = Number.isFinite(vUsed) ? Math.round(vUsed) + '/' + Math.round(vTot) + ' MiB' : '--/' + Math.round(vTot) + ' MiB';
        const gtStr = Number.isFinite(gTemp) ? Math.round(gTemp) + '°C' : '--°C';
        const guStr = gov.gpu_util_pct != null ? ' · ' + Math.round(Number(gov.gpu_util_pct)) + '%' : '';
        pGpu.innerHTML = '🎮 RTX 3050 <b>' + escapeHtml(vStr) + '</b> · ' + escapeHtml(gtStr) + escapeHtml(guStr);

        // 3. Live Perf (TTFT + tok/s)
        const ttft = inf.last_ttft_ms;
        const tps = inf.last_tok_s;
        const ttftStr = ttft != null && Number.isFinite(Number(ttft)) ? Math.round(Number(ttft)) + 'ms' : '--ms';
        const tpsStr = tps != null && Number.isFinite(Number(tps)) ? Number(tps).toFixed(1) + ' tok/s' : '-- tok/s';
        pPerf.className = 'tardis-telebar-pill is-cyan';
        pPerf.innerHTML = '⚡ TTFT <b>' + escapeHtml(ttftStr) + '</b> · <b>' + escapeHtml(tpsStr) + '</b>';

        // 4. Governor (LEVEL, CPU°C, PSI%, Load)
        const lvl = String(gov.level || 'NORMAL').toUpperCase();
        let govCls = 'is-ok';
        if (/CRIT|SHED|EMERG|RED|THROTTLE/.test(lvl)) govCls = 'is-bad';
        else if (/ELEV|WARN|HIGH|AMBER|PRESSURE/.test(lvl)) govCls = 'is-warn';
        const cTemp = gov.cpu_temp_c != null ? Math.round(Number(gov.cpu_temp_c)) + '°C' : '--°C';
        const psi = gov.cpu_psi_10 != null ? Number(gov.cpu_psi_10).toFixed(1) + '%' : '--%';
        const load1 = gov.load1 != null ? Number(gov.load1).toFixed(2) : '--';
        const fan = gov.fan_cpu_rpm != null ? ' | Fan ' + Math.round(Number(gov.fan_cpu_rpm)) + ' RPM' : '';
        pGov.className = 'tardis-telebar-pill ' + govCls;
        pGov.innerHTML = '🛡️ <b>' + escapeHtml(lvl) + '</b> · CPU ' + escapeHtml(cTemp) + ' · PSI ' + escapeHtml(psi) + ' · L ' + escapeHtml(load1);
        pGov.title = 'RAM: ' + (gov.ram_used_gb != null ? Number(gov.ram_used_gb).toFixed(1) : '--') + '/' + (gov.ram_total_gb != null ? Number(gov.ram_total_gb).toFixed(0) : '32') + ' GB' + fan;

        // 5. Cognition (Cache Hit%, CaS, SFI)
        const hitRate = sc.hit_rate != null ? (Number(sc.hit_rate) <= 1 ? Math.round(Number(sc.hit_rate) * 100) : Math.round(Number(sc.hit_rate))) + '%' : '--%';
        const casTxt = cas.online === false ? 'OFF' : (cas.avg_compression_ratio != null ? (Number(cas.avg_compression_ratio) * 100).toFixed(0) + '%' : 'ON');
        const sfiTxt = lab.sfi != null ? Number(lab.sfi).toFixed(2) : '--';
        pCog.className = 'tardis-telebar-pill is-violet';
        pCog.innerHTML = '🧬 Cache <b>' + escapeHtml(hitRate) + '</b> · CaS <b>' + escapeHtml(casTxt) + '</b> · SFI <b>' + escapeHtml(sfiTxt) + '</b>';
        const evTxt = ev.overall_score != null ? 'Eval: ' + Number(ev.overall_score).toFixed(1) + (ev.passed ? ' PASS' : ' FAIL') : 'Eval: --';
        pCog.title = 'Semantic Cache entries: ' + (sc.active_entries ?? '--') + ' | CaS builds: ' + (cas.builds ?? '--') + ' | Lab cycles: ' + (lab.cycles ?? '--') + ' | ' + evTxt;

        if (typeof options.onData === 'function') {
          try { options.onData(d); } catch (e) {}
        }
      }

      async function refresh() {
        if (destroyed || inFlight) return;
        if (typeof document !== 'undefined' && document.hidden) return;
        inFlight = true;
        try {
          const url = (options.baseUrl || '').replace(/\/$/, '') + '/api/telemetry/unified';
          const res = await auth.fetch(url, { cache: 'no-store' });
          if (res.ok) {
            const ct = (res.headers.get('content-type') || '').toLowerCase();
            if (ct.includes('application/json')) {
              const data = await res.json();
              if (data && typeof data === 'object') applyData(data);
            }
          }
        } catch (e) {
          pModel.className = 'tardis-telebar-pill is-warn';
        } finally {
          inFlight = false;
        }
      }

      function onVisibility() {
        if (!document.hidden && !destroyed) refresh();
      }

      document.addEventListener('visibilitychange', onVisibility);
      refresh();
      timer = setInterval(refresh, Math.max(1500, options.pollMs));

      return {
        refresh,
        getLastData: () => lastData,
        destroy() {
          destroyed = true;
          clearInterval(timer);
          document.removeEventListener('visibilitychange', onVisibility);
          if (root.parentNode) root.parentNode.removeChild(root);
        },
      };
    },
  };

  // ---------------------------------------------------------------------------
  // 4. 4-Mode Inference Switcher
  // ---------------------------------------------------------------------------
  const INFERENCE_MODES = [
    { id: 'fast', label: 'Turbo', icon: '⚡', desc: 'Respuesta directa de mínima latencia' },
    { id: 'precision', label: 'Precision', icon: '🎯', desc: 'Alta precisión técnica y control estricto' },
    { id: 'singularity_deep', label: 'Deep Think', icon: '🧠', desc: 'Razonamiento profundo (<think>) y verificación' },
    { id: 'multi_agent_critique', label: 'Critique', icon: '🏛️', desc: 'Crítica multi-agente y refinamiento verificado' },
  ];
  const MODE_IDS = INFERENCE_MODES.map((m) => m.id);
  const MODE_KEY = 'tardis_inference_mode';

  const modeSelector = {
    MODES: INFERENCE_MODES,

    getMode() {
      try {
        const saved = localStorage.getItem(MODE_KEY);
        if (saved && MODE_IDS.includes(saved)) return saved;
      } catch (e) {}
      return 'fast';
    },

    setMode(mode) {
      const m = MODE_IDS.includes(mode) ? mode : 'fast';
      try { localStorage.setItem(MODE_KEY, m); } catch (e) {}
      try {
        window.dispatchEvent(new CustomEvent('tardis:mode-change', { detail: { mode: m } }));
      } catch (e) {}
      return m;
    },

    mount(containerEl, opts) {
      injectStyles();
      const el = resolveContainer(containerEl);
      if (!el) return null;
      const options = opts || {};
      let current = options.initial && MODE_IDS.includes(options.initial)
        ? modeSelector.setMode(options.initial)
        : modeSelector.getMode();

      const seg = document.createElement('div');
      seg.className = 'tardis-mode-seg' + (options.compact ? ' compact' : '');
      seg.setAttribute('role', 'radiogroup');
      seg.setAttribute('aria-label', 'Modo de inferencia');

      INFERENCE_MODES.forEach((m) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'tardis-mode-btn' + (m.id === current ? ' active' : '');
        btn.dataset.mode = m.id;
        btn.title = m.desc;
        btn.setAttribute('aria-checked', m.id === current ? 'true' : 'false');
        btn.innerHTML = '<span>' + m.icon + '</span><span>' + escapeHtml(m.label) + '</span>';
        btn.addEventListener('click', () => {
          current = modeSelector.setMode(m.id);
          updateActive();
          if (typeof options.onChange === 'function') options.onChange(current, m);
        });
        seg.appendChild(btn);
      });

      function updateActive() {
        seg.querySelectorAll('.tardis-mode-btn').forEach((b) => {
          const isAct = b.dataset.mode === current;
          b.classList.toggle('active', isAct);
          b.setAttribute('aria-checked', isAct ? 'true' : 'false');
        });
      }

      function onExternalChange(ev) {
        const next = ev && ev.detail && ev.detail.mode;
        if (next && next !== current && MODE_IDS.includes(next)) {
          current = next;
          updateActive();
          if (typeof options.onChange === 'function') {
            const meta = INFERENCE_MODES.find((x) => x.id === current);
            options.onChange(current, meta);
          }
        }
      }

      window.addEventListener('tardis:mode-change', onExternalChange);
      el.innerHTML = '';
      el.appendChild(seg);

      return {
        getMode: () => current,
        setMode(m) {
          current = modeSelector.setMode(m);
          updateActive();
        },
        destroy() {
          window.removeEventListener('tardis:mode-change', onExternalChange);
          if (seg.parentNode) seg.parentNode.removeChild(seg);
        },
      };
    },
  };

  // ---------------------------------------------------------------------------
  // 5. SSE Streaming Client with rAF Delta Batching + TTFT / tok/s
  // ---------------------------------------------------------------------------
  const sse = {
    async streamChat(opts) {
      const {
        url,
        body,
        headers,
        onStage,
        onDelta,
        onMeta,
        onDone,
        onError,
        signal,
      } = opts || {};

      const tStart = performance.now();
      let firstTokenMs = null;
      let fullText = '';
      let chunkCount = 0;
      let metaObj = {};
      let doneObj = {};

      // rAF batching state
      let pendingDelta = '';
      let rafId = null;

      function flushDelta() {
        rafId = null;
        if (!pendingDelta) return;
        const batch = pendingDelta;
        pendingDelta = '';
        if (typeof onDelta === 'function') {
          onDelta(batch, fullText, getStats());
        }
      }

      function enqueueDelta(piece) {
        if (!piece) return;
        if (firstTokenMs === null) {
          firstTokenMs = performance.now();
        }
        chunkCount += 1;
        fullText += piece;
        pendingDelta += piece;
        if (rafId === null) {
          if (typeof requestAnimationFrame === 'function') {
            rafId = requestAnimationFrame(flushDelta);
          } else {
            flushDelta();
          }
        }
      }

      function getStats() {
        const now = performance.now();
        const elapsedS = Math.max(0.001, (now - tStart) / 1000);
        const ttftMs = firstTokenMs !== null ? Math.max(1, Math.round(firstTokenMs - tStart)) : null;
        const genS = firstTokenMs !== null ? Math.max(0.05, (now - firstTokenMs) / 1000) : elapsedS;
        const approxTokens = Math.max(chunkCount, Math.round(fullText.length / 4));
        const tokS = approxTokens > 0 ? Number((approxTokens / genS).toFixed(1)) : 0;
        return {
          ttft_ms: ttftMs,
          tok_s: tokS,
          elapsed_s: Number(elapsedS.toFixed(2)),
          approx_tokens: approxTokens,
        };
      }

      try {
        const reqHeaders = auth.headers(Object.assign({
          'Content-Type': 'application/json',
          'Accept': 'text/event-stream, application/json',
        }, headers || {}));

        const resp = await global.fetch(url, {
          method: 'POST',
          headers: reqHeaders,
          body: JSON.stringify(body || {}),
          signal,
        });

        if (!resp.ok) {
          const errTxt = await resp.text().catch(() => '');
          throw new Error('HTTP ' + resp.status + (errTxt ? ': ' + errTxt.slice(0, 240) : ''));
        }

        const ct = (resp.headers.get('content-type') || '').toLowerCase();

        // Fallback gracefully if server returned a single JSON payload instead of SSE
        if (ct.includes('application/json') || !resp.body || typeof resp.body.getReader !== 'function') {
          const data = await resp.json();
          if (typeof onMeta === 'function') onMeta(data);
          const reply = data.reply || data.response || data.text || '';
          if (reply) {
            firstTokenMs = firstTokenMs || performance.now();
            fullText = reply;
            if (typeof onDelta === 'function') onDelta(reply, fullText, getStats());
          }
          const summary = Object.assign({ fullText, meta: data, rawDone: data }, getStats());
          if (typeof onDone === 'function') onDone(summary);
          return summary;
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let buffer = '';
        let currentEventName = '';

        function handleEvent(evName, payloadStr) {
          if (!payloadStr || payloadStr === '[DONE]') return;
          let ev;
          try {
            ev = JSON.parse(payloadStr);
          } catch (e) {
            // Plain text delta fallback
            enqueueDelta(payloadStr);
            return;
          }

          const type = String(ev.type || evName || '').toLowerCase();
          if (type === 'stage' || (!type && ev.stage && !ev.delta)) {
            if (typeof onStage === 'function') {
              onStage(ev.stage || ev.label || ev.message || 'procesando', ev);
            }
          } else if (type === 'meta') {
            metaObj = Object.assign(metaObj, ev);
            if (typeof onMeta === 'function') onMeta(ev);
          } else if (type === 'token' || type === 'delta' || ev.delta != null) {
            enqueueDelta(String(ev.delta || ev.text || ''));
          } else if (ev.choices && ev.choices[0] && ev.choices[0].delta && ev.choices[0].delta.content) {
            enqueueDelta(String(ev.choices[0].delta.content));
          } else if (type === 'error') {
            const errMsg = ev.error || ev.message || 'Error en streaming';
            if (typeof onError === 'function') onError(new Error(errMsg), ev);
          } else if (type === 'done') {
            doneObj = Object.assign(doneObj, ev);
          } else if (ev.reply && !fullText) {
            enqueueDelta(String(ev.reply));
          }
        }

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() || '';

          for (let i = 0; i < lines.length; i++) {
            const line = lines[i].replace(/\r$/, '');
            if (!line) {
              currentEventName = '';
              continue;
            }
            if (line.startsWith('event:')) {
              currentEventName = line.slice(6).trim();
            } else if (line.startsWith('data:')) {
              handleEvent(currentEventName, line.slice(5).trim());
            }
          }
        }

        if (buffer.trim().startsWith('data:')) {
          handleEvent(currentEventName, buffer.trim().slice(5).trim());
        }

        if (rafId !== null && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(rafId);
        }
        flushDelta();

        const stats = getStats();
        if (doneObj.ttft_ms != null && stats.ttft_ms == null) stats.ttft_ms = doneObj.ttft_ms;
        if (doneObj.tok_s != null && (!stats.tok_s || stats.tok_s === 0)) stats.tok_s = doneObj.tok_s;
        if (doneObj.elapsed_s != null) stats.elapsed_s = doneObj.elapsed_s;

        const summary = Object.assign({
          fullText,
          meta: metaObj,
          rawDone: doneObj,
        }, stats);

        if (typeof onDone === 'function') onDone(summary);
        return summary;
      } catch (err) {
        if (rafId !== null && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(rafId);
        }
        flushDelta();
        if (typeof onError === 'function') onError(err);
        throw err;
      }
    },
  };

  // ---------------------------------------------------------------------------
  // 6. Reusable Ctrl+K Command Palette
  // ---------------------------------------------------------------------------
  const commandPalette = {
    install(items, opts) {
      injectStyles();
      if (typeof document === 'undefined') return null;
      const options = opts || {};
      const id = options.id || 'tardis-cmdk-backdrop';
      let existing = document.getElementById(id);
      if (existing) existing.remove();

      const backdrop = document.createElement('div');
      backdrop.id = id;
      backdrop.className = 'tardis-cmdk-backdrop';
      backdrop.innerHTML =
        '<div class="tardis-cmdk-modal" role="dialog" aria-modal="true" aria-label="Salto rápido TARDIS">' +
        '<input type="text" class="tardis-cmdk-input" placeholder="⚡ Buscar subsistema, panel o comando… (Esc cerrar)" autocomplete="off">' +
        '<div class="tardis-cmdk-list"></div>' +
        '<div class="tardis-cmdk-foot"><span>↑↓ navegar · ↵ abrir</span><span>Ctrl+K · TARDIS HUD</span></div>' +
        '</div>';

      document.body.appendChild(backdrop);
      const input = backdrop.querySelector('.tardis-cmdk-input');
      const listEl = backdrop.querySelector('.tardis-cmdk-list');
      let activeIdx = 0;
      let filtered = items.slice();

      function renderList() {
        listEl.innerHTML = '';
        if (!filtered.length) {
          listEl.innerHTML = '<div style="padding:14px;text-align:center;color:#64748b;font-size:12px;">Sin coincidencias</div>';
          return;
        }
        filtered.forEach((item, idx) => {
          const row = document.createElement('div');
          row.className = 'tardis-cmdk-item' + (idx === activeIdx ? ' active' : '');
          row.innerHTML =
            '<span>' + escapeHtml((item.icon ? item.icon + ' ' : '') + item.label) + '</span>' +
            '<span class="tardis-cmdk-sub">' + escapeHtml(item.sub || item.url || '') + '</span>';
          row.addEventListener('mouseenter', () => {
            activeIdx = idx;
            updateHighlight();
          });
          row.addEventListener('click', () => triggerItem(item));
          listEl.appendChild(row);
        });
      }

      function updateHighlight() {
        const rows = listEl.querySelectorAll('.tardis-cmdk-item');
        rows.forEach((r, idx) => r.classList.toggle('active', idx === activeIdx));
        if (rows[activeIdx]) rows[activeIdx].scrollIntoView({ block: 'nearest' });
      }

      function open() {
        backdrop.classList.add('open');
        input.value = '';
        filtered = items.slice();
        activeIdx = 0;
        renderList();
        setTimeout(() => input.focus(), 10);
      }

      function close() {
        backdrop.classList.remove('open');
      }

      function triggerItem(item) {
        close();
        if (typeof item.action === 'function') {
          item.action(item);
        } else if (item.url) {
          window.open(item.url, item.target || '_self');
        }
      }

      input.addEventListener('input', () => {
        const q = input.value.trim().toLowerCase();
        filtered = !q
          ? items.slice()
          : items.filter((it) =>
              (it.label || '').toLowerCase().includes(q) ||
              (it.sub || '').toLowerCase().includes(q) ||
              (it.keywords || '').toLowerCase().includes(q)
            );
        activeIdx = 0;
        renderList();
      });

      input.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          if (filtered.length) {
            activeIdx = (activeIdx + 1) % filtered.length;
            updateHighlight();
          }
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          if (filtered.length) {
            activeIdx = (activeIdx - 1 + filtered.length) % filtered.length;
            updateHighlight();
          }
        } else if (e.key === 'Enter') {
          e.preventDefault();
          if (filtered[activeIdx]) triggerItem(filtered[activeIdx]);
        } else if (e.key === 'Escape') {
          e.preventDefault();
          close();
        }
      });

      backdrop.addEventListener('click', (e) => {
        if (e.target === backdrop) close();
      });

      document.addEventListener('keydown', (e) => {
        if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'k') {
          e.preventDefault();
          if (backdrop.classList.contains('open')) close();
          else open();
        } else if (e.key === 'Escape' && backdrop.classList.contains('open')) {
          close();
        }
      });

      return { open, close };
    },
  };

  if (typeof document !== 'undefined') {
    if (document.head) injectStyles();
    else document.addEventListener('DOMContentLoaded', injectStyles);
  }

  global.TardisHUD = {
    __version: '2.0-frontier',
    auth,
    markdown,
    telemetryBar,
    modeSelector,
    sse,
    commandPalette,
    _copyCodeBtn,
  };
})(typeof window !== 'undefined' ? window : globalThis);
