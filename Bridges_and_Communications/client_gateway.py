"""
client_gateway.py - Gateway seguro de acceso para clientes externos de TARDIS
==============================================================================
Servicio independiente y aislado del bridge de control (omni_temporal_control.py).
Expone únicamente chat con el modelo para clientes autorizados por email
(login sin contraseña vía magic link), y proxya al endpoint interno
/api/client/chat del bridge por loopback. No expone ninguna otra
funcionalidad del sistema (cámaras, sensores, telemetría, administración).
"""

from __future__ import annotations

import hashlib
import json
import re
import smtplib
import time
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

BASE_DIR = Path(__file__).resolve().parent
SECRETS_PATH = BASE_DIR / "client_gateway_secrets.json"

with SECRETS_PATH.open("r", encoding="utf-8") as f:
    SECRETS = json.load(f)

SECRET_KEY: str = SECRETS["secret_key"]
SMTP_CFG: dict = SECRETS["smtp"]
ALLOWLIST = {e.strip().lower() for e in SECRETS.get("allowlist", [])}
GATEWAY_PORT: int = SECRETS.get("gateway_port", 8790)
PUBLIC_HOSTS = {h.strip().lower() for h in SECRETS.get("public_hosts", []) if h.strip()}
BRIDGE_URL: str = SECRETS.get("bridge_url", "http://127.0.0.1:8757").rstrip("/")

LOGIN_SALT = "client-gateway-login"
SESSION_SALT = "client-gateway-session"
LOGIN_MAX_AGE = 15 * 60          # 15 minutos para usar el link mágico
SESSION_MAX_AGE = 30 * 24 * 3600  # 30 días de sesión

login_serializer = URLSafeTimedSerializer(SECRET_KEY, salt=LOGIN_SALT)
session_serializer = URLSafeTimedSerializer(SECRET_KEY, salt=SESSION_SALT)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Tokens de login ya usados (evita reutilización); entradas se purgan por expiración natural
_used_tokens: set[str] = set()
# Rate limit simple por email
_last_login_request: dict[str, float] = {}
LOGIN_COOLDOWN_SECONDS = 60

app = FastAPI(title="TARDIS Client Gateway")


def _client_id_for(email: str) -> str:
    return "web_" + hashlib.sha256(email.encode("utf-8")).hexdigest()[:24]


def _public_base_url(request: Request) -> str:
    forwarded_host = request.headers.get("x-forwarded-host", "").strip()
    if forwarded_host:
        candidate = forwarded_host.split(",")[0].strip()
    else:
        candidate = request.headers.get("host", f"127.0.0.1:{GATEWAY_PORT}").strip()
    if candidate in PUBLIC_HOSTS:
        proto = request.headers.get("x-forwarded-proto", "https").split(",")[0].strip()
        return f"{proto}://{candidate}"
    host = request.headers.get("host", f"127.0.0.1:{GATEWAY_PORT}")
    proto = request.headers.get("x-forwarded-proto", "https")
    return f"{proto}://{host}"


def _send_magic_link(to_email: str, link: str) -> None:
    body = (
        "Hola,\n\n"
        "Este es tu link de acceso a TARDIS. Es válido por 15 minutos y solo se puede usar una vez:\n\n"
        f"{link}\n\n"
        "Si no pediste este acceso, podés ignorar este mensaje.\n"
    )
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = "Tu acceso a TARDIS"
    from_name = SMTP_CFG.get("from_name", "TARDIS")
    msg["From"] = f"{from_name} <{SMTP_CFG['user']}>"
    msg["To"] = to_email

    password = SMTP_CFG["app_password"].replace(" ", "")
    with smtplib.SMTP_SSL(SMTP_CFG["host"], SMTP_CFG["port"], timeout=15) as server:
        server.login(SMTP_CFG["user"], password)
        server.sendmail(SMTP_CFG["user"], [to_email], msg.as_string())


def _get_session_email(request: Request) -> Optional[str]:
    token = request.cookies.get("tardis_session")
    if not token:
        return None
    try:
        data = session_serializer.loads(token, max_age=SESSION_MAX_AGE)
        return data.get("email")
    except (BadSignature, SignatureExpired):
        return None


LOGIN_PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Acceso TARDIS</title>
<style>
body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#06090e;color:#e6f7f5;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0}
.card{background:#0d141c;padding:2rem;border-radius:12px;width:min(360px,90vw);box-shadow:0 0 0 1px #1c2836}
h1{font-size:1.2rem;color:#00d4c8;margin:0 0 1rem}
input{width:100%;padding:.7rem;border-radius:8px;border:1px solid #1c2836;background:#06090e;color:#e6f7f5;box-sizing:border-box;margin-bottom:.8rem}
button{width:100%;padding:.7rem;border-radius:8px;border:none;background:#00d4c8;color:#06090e;font-weight:600;cursor:pointer}
button:disabled{opacity:.6;cursor:default}
#msg{margin-top:1rem;font-size:.9rem;color:#8ea3ad;min-height:1.2em}
</style></head>
<body><div class="card">
<h1>Acceso a TARDIS</h1>
<form id="f">
<input type="email" id="email" placeholder="REDACTED_EMAIL" required>
<button type="submit">Enviar link de acceso</button>
</form>
<div id="msg"></div>
</div>
<script>
document.getElementById('f').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = e.target.querySelector('button');
  const msg = document.getElementById('msg');
  btn.disabled = true;
  msg.textContent = 'Enviando...';
  try {
    const r = await fetch('/login', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({email: document.getElementById('email').value})
    });
    const j = await r.json();
    msg.textContent = j.ok ? 'Si tu email está autorizado, te enviamos un link. Revisá tu correo.' : (j.error || 'Error');
  } catch (err) {
    msg.textContent = 'Error de red, probá de nuevo.';
  }
  btn.disabled = false;
});
</script></body></html>"""

CHAT_PAGE = r"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TARDIS · mundo-sin-censura:latest</title>
<style>
body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#06090e;color:#e6f7f5;margin:0;
display:flex;flex-direction:column;height:100vh}
header{padding:.8rem 1rem;border-bottom:1px solid #1c2836;display:flex;justify-content:space-between;align-items:center;gap:.8rem;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:.55rem;flex-wrap:wrap}
header b{color:#00d4c8;letter-spacing:.04em}
.badge{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.75rem;padding:.18rem .5rem;border-radius:999px;
background:#0d1a24;border:1px solid #1e3b4c;color:#7ef2e8}
.actions{display:flex;align-items:center;gap:.75rem}
.ghost-btn{padding:.38rem .72rem;border-radius:7px;border:1px solid #26394c;background:#0d141c;color:#c9e6e4;font-size:.82rem;font-weight:500;cursor:pointer}
.ghost-btn:hover{border-color:#00d4c8;color:#00d4c8}
.ghost-btn:disabled{opacity:.55;cursor:default}
header a{color:#8ea3ad;font-size:.85rem;text-decoration:none}
header a:hover{color:#e6f7f5}
#log{flex:1;overflow-y:auto;padding:1rem;display:flex;flex-direction:column;gap:.7rem}
.msg{max-width:min(82%,760px);padding:.68rem .9rem;border-radius:10px;line-height:1.45;word-break:break-word}
.user{align-self:flex-end;background:#00d4c8;color:#06090e;white-space:pre-wrap}
.assistant{align-self:flex-start;background:#131c26;border:1px solid #1d2b3a}
.assistant p{margin:.35rem 0}
.assistant p:first-child{margin-top:0}
.assistant p:last-child{margin-bottom:0}
.assistant h1,.assistant h2,.assistant h3{margin:.55rem 0 .3rem;color:#7ef2e8;line-height:1.25}
.assistant h1{font-size:1.15rem}.assistant h2{font-size:1.05rem}.assistant h3{font-size:.96rem}
.assistant ul,.assistant ol{margin:.35rem 0 .35rem 1.25rem;padding:0}
.assistant li{margin:.18rem 0}
.assistant blockquote{margin:.4rem 0;padding:.25rem .7rem;border-left:3px solid #00d4c8;color:#a7c4c9;background:#0d151e;border-radius:0 6px 6px 0}
.assistant code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.86em;background:#0a1017;color:#9ef7ee;padding:.1rem .35rem;border-radius:5px;border:1px solid #1e2d3d}
.assistant a{color:#4ee3d8;text-decoration:underline}
.code-wrap{margin:.5rem 0;border:1px solid #223447;border-radius:8px;overflow:hidden;background:#080d14}
.code-hdr{display:flex;justify-content:space-between;align-items:center;padding:.28rem .65rem;background:#0e1722;border-bottom:1px solid #1c2c3d;
font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.73rem;color:#8ea3ad}
.copy-code{padding:.16rem .5rem;font-size:.72rem;border-radius:5px;border:1px solid #2a4054;background:#13202e;color:#d6f2ef;cursor:pointer;font-weight:500}
.copy-code:hover{border-color:#00d4c8;color:#00d4c8}
.code-wrap pre{margin:0;padding:.7rem .8rem;overflow-x:auto;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.84rem;line-height:1.45;color:#e6f7f5}
.code-wrap pre code{background:transparent;border:none;padding:0;color:inherit;font-size:inherit}
form{display:flex;padding:.8rem;gap:.5rem;border-top:1px solid #1c2836}
input{flex:1;padding:.7rem;border-radius:8px;border:1px solid #1c2836;background:#0d141c;color:#e6f7f5}
form button{padding:.7rem 1.1rem;border-radius:8px;border:none;background:#00d4c8;color:#06090e;font-weight:600;cursor:pointer}
form button:disabled{opacity:.6}
</style></head>
<body>
<header>
  <div class="brand">
    <b>TARDIS</b>
    <span class="badge">mundo-sin-censura:latest</span>
  </div>
  <div class="actions">
    <button type="button" id="clearBtn" class="ghost-btn">Limpiar chat</button>
    <a href="/logout">Salir</a>
  </div>
</header>
<div id="log"></div>
<form id="f">
<input id="inp" autocomplete="off" placeholder="Escribí tu mensaje..." required>
<button type="submit">Enviar</button>
</form>
<script>
const log = document.getElementById('log');

function escapeHtml(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function renderInline(escaped) {
  const inlineCode = [];
  let s = escaped.replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = inlineCode.push('<code>' + code + '</code>') - 1;
    return '\u0000IC' + idx + '\u0000';
  });
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
    return '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + label + '</a>';
  });
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
  s = s.replace(/\u0000IC(\d+)\u0000/g, (_, i) => inlineCode[Number(i)]);
  return s;
}

function renderMarkdown(rawText) {
  const norm = String(rawText == null ? '' : rawText).replace(/\r\n?/g, '\n');
  const codeBlocks = [];
  const withPlaceholders = norm.replace(/```([a-zA-Z0-9_+#.-]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    const cleanLang = escapeHtml((lang || 'texto').trim() || 'texto');
    const cleanCode = escapeHtml(code.replace(/\n$/, ''));
    const html = '<div class="code-wrap"><div class="code-hdr"><span>' + cleanLang +
      '</span><button type="button" class="copy-code">Copiar</button></div><pre><code>' +
      cleanCode + '</code></pre></div>';
    const idx = codeBlocks.push(html) - 1;
    return '\n\u0000CB' + idx + '\u0000\n';
  });

  const lines = withPlaceholders.split('\n');
  const out = [];
  let listType = null;
  let para = [];

  function flushPara() {
    if (para.length) {
      out.push('<p>' + para.join('<br>') + '</p>');
      para = [];
    }
  }
  function flushList() {
    if (listType) {
      out.push('</' + listType + '>');
      listType = null;
    }
  }

  for (const line of lines) {
    const cbMatch = line.match(/^\u0000CB(\d+)\u0000$/);
    if (cbMatch) {
      flushPara();
      flushList();
      out.push(codeBlocks[Number(cbMatch[1])]);
      continue;
    }
    if (!line.trim()) {
      flushPara();
      flushList();
      continue;
    }
    const hMatch = line.match(/^(#{1,3})\s+(.+)$/);
    if (hMatch) {
      flushPara();
      flushList();
      const lvl = hMatch[1].length;
      out.push('<h' + lvl + '>' + renderInline(escapeHtml(hMatch[2])) + '</h' + lvl + '>');
      continue;
    }
    const bqMatch = line.match(/^>\s?(.*)$/);
    if (bqMatch) {
      flushPara();
      flushList();
      out.push('<blockquote>' + renderInline(escapeHtml(bqMatch[1])) + '</blockquote>');
      continue;
    }
    const ulMatch = line.match(/^\s*[-*+]\s+(.+)$/);
    if (ulMatch) {
      flushPara();
      if (listType !== 'ul') {
        flushList();
        listType = 'ul';
        out.push('<ul>');
      }
      out.push('<li>' + renderInline(escapeHtml(ulMatch[1])) + '</li>');
      continue;
    }
    const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
    if (olMatch) {
      flushPara();
      if (listType !== 'ol') {
        flushList();
        listType = 'ol';
        out.push('<ol>');
      }
      out.push('<li>' + renderInline(escapeHtml(olMatch[1])) + '</li>');
      continue;
    }
    flushList();
    para.push(renderInline(escapeHtml(line)));
  }
  flushPara();
  flushList();
  return out.join('');
}

function setMsgContent(el, role, text) {
  if (role === 'assistant') {
    el.innerHTML = renderMarkdown(text);
  } else {
    el.textContent = text;
  }
}

function add(role, text) {
  const d = document.createElement('div');
  d.className = 'msg ' + role;
  setMsgContent(d, role, text);
  log.appendChild(d);
  log.scrollTop = log.scrollHeight;
  return d;
}

function copyCodeText(txt) {
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(txt).then(() => true).catch(() => false);
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = txt;
    ta.style.position = 'fixed';
    ta.style.top = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return Promise.resolve(Boolean(ok));
  } catch (e) {
    return Promise.resolve(false);
  }
}

log.addEventListener('click', (e) => {
  const btn = e.target.closest('.copy-code');
  if (!btn) return;
  const codeEl = btn.closest('.code-wrap') && btn.closest('.code-wrap').querySelector('code');
  if (!codeEl) return;
  copyCodeText(codeEl.textContent || '').then((ok) => {
    const prev = btn.textContent;
    btn.textContent = ok ? 'Copiado' : 'Error';
    setTimeout(() => { btn.textContent = prev; }, 1400);
  });
});

document.getElementById('clearBtn').addEventListener('click', async () => {
  const clearBtn = document.getElementById('clearBtn');
  clearBtn.disabled = true;
  try {
    const r = await fetch('/api/chat/clear', { method: 'POST' });
    if (r.status === 401) { window.location = '/'; return; }
    log.innerHTML = '';
    add('assistant', 'Historial de chat limpiado.');
  } catch (err) {
    add('assistant', 'Error de red al limpiar el chat.');
  } finally {
    clearBtn.disabled = false;
    document.getElementById('inp').focus();
  }
});

document.getElementById('f').addEventListener('submit', async (e) => {
  e.preventDefault();
  const inp = document.getElementById('inp');
  const btn = e.target.querySelector('button');
  const text = inp.value.trim();
  if (!text) return;
  add('user', text);
  inp.value = '';
  btn.disabled = true;
  const thinking = add('assistant', 'Pensando...');
  try {
    const r = await fetch('/api/chat', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text})
    });
    if (r.status === 401) { window.location = '/'; return; }
    const j = await r.json();
    const replyText = j.ok ? (j.reply || '(sin respuesta)') : ('Error: ' + (j.error || 'desconocido'));
    setMsgContent(thinking, 'assistant', replyText);
    log.scrollTop = log.scrollHeight;
  } catch (err) {
    setMsgContent(thinking, 'assistant', 'Error de red.');
  }
  btn.disabled = false;
  inp.focus();
});
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    if _get_session_email(request):
        return RedirectResponse("/chat", status_code=302)
    return HTMLResponse(LOGIN_PAGE)


@app.post("/login")
async def login(request: Request):
    body = await request.json()
    email = str(body.get("email", "")).strip().lower()

    if not EMAIL_RE.match(email):
        return JSONResponse({"ok": False, "error": "Email inválido"}, status_code=400)

    now = time.time()
    last = _last_login_request.get(email, 0.0)
    if now - last < LOGIN_COOLDOWN_SECONDS:
        return JSONResponse({"ok": True})  # respuesta genérica, no revela rate limit
    _last_login_request[email] = now

    if email in ALLOWLIST:
        token = login_serializer.dumps({"email": email})
        base = _public_base_url(request)
        link = f"{base}/verify?token={token}"
        try:
            _send_magic_link(email, link)
        except Exception as e:
            print(f"[client_gateway] Error enviando email a {email}: {e}", flush=True)

    # Respuesta idéntica exista o no el email en el allowlist (evita enumeración)
    return JSONResponse({"ok": True})


@app.get("/verify")
async def verify(request: Request, token: str = ""):
    try:
        data = login_serializer.loads(token, max_age=LOGIN_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return HTMLResponse("<h1>Link inválido o expirado</h1><p><a href='/'>Volver</a></p>", status_code=400)

    if token in _used_tokens:
        return HTMLResponse("<h1>Este link ya fue usado</h1><p><a href='/'>Volver</a></p>", status_code=400)
    _used_tokens.add(token)

    email = data.get("email", "")
    if email not in ALLOWLIST:
        return HTMLResponse("<h1>Acceso no autorizado</h1>", status_code=403)

    session_token = session_serializer.dumps({"email": email})
    resp = RedirectResponse("/chat", status_code=302)
    resp.set_cookie(
        "tardis_session", session_token,
        max_age=SESSION_MAX_AGE, httponly=True, secure=True, samesite="lax",
    )
    return resp


@app.get("/logout")
async def logout():
    resp = RedirectResponse("/", status_code=302)
    resp.delete_cookie("tardis_session")
    return resp


@app.get("/chat", response_class=HTMLResponse)
async def chat_page(request: Request):
    if not _get_session_email(request):
        return RedirectResponse("/", status_code=302)
    return HTMLResponse(CHAT_PAGE)


@app.post("/api/chat")
async def api_chat(request: Request):
    email = _get_session_email(request)
    if not email:
        return JSONResponse({"ok": False, "error": "No autenticado"}, status_code=401)

    body = await request.json()
    message = str(body.get("message", "")).strip()
    if not message:
        return JSONResponse({"ok": False, "error": "Mensaje vacío"}, status_code=400)

    client_id = _client_id_for(email)
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            r = await client.post(
                f"{BRIDGE_URL}/api/client/chat",
                json={"message": message, "client_id": client_id, "client_mode": True},
            )
        data = r.json()
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Bridge no disponible: {e}"}, status_code=502)

    return JSONResponse({"ok": data.get("ok", False), "reply": data.get("reply", ""), "error": data.get("error")})


@app.post("/api/chat/clear")
async def api_chat_clear(request: Request):
    email = _get_session_email(request)
    if not email:
        return JSONResponse({"ok": False, "error": "No autenticado"}, status_code=401)

    client_id = _client_id_for(email)
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            await client.post(f"{BRIDGE_URL}/api/client/clear", json={"client_id": client_id})
    except Exception:
        pass
    return JSONResponse({"ok": True})


@app.get("/health")
async def health():
    return JSONResponse({"ok": True, "service": "client_gateway"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=GATEWAY_PORT)
