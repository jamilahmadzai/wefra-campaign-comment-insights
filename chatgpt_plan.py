"""Use the local user's authorized ChatGPT plan for Responses API requests."""

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
import uuid
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

AUTH = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"


def registration_db():
    folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "campaign-comment-insights"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "registration.sqlite3")
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS host (id TEXT PRIMARY KEY, singleton INTEGER UNIQUE CHECK(singleton=1))")
        db.execute("INSERT OR IGNORE INTO host VALUES (?, 1)", (f"urn:uuid:{uuid.uuid4()}",))
        db.execute("CREATE TABLE IF NOT EXISTS profiles (name TEXT PRIMARY KEY, client TEXT NOT NULL, subject TEXT)")
    return db


def token_request(**fields):
    request = Request(AUTH + "/api/accounts/oauth/token", data=urlencode(dict(fields, resource=RESOURCE)).encode())
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        with exc:
            raise ValueError(f"ChatGPT token exchange failed (HTTP {exc.code}). Resume and sign in again.") from exc
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise TimeoutError("ChatGPT token request timed out") from exc
        raise


def verify_identity(id_token, client, nonce=None):
    import jwt

    try:
        key = jwt.PyJWKClient(AUTH + "/.well-known/jwks.json", timeout=15).get_signing_key_from_jwt(id_token)
        claims = jwt.decode(id_token, key.key, algorithms=["RS256"], issuer=AUTH, audience=client,
                            options={"require": ["iss", "aud", "exp", "iat", "sub"]})
        if (nonce is not None and claims.get("nonce") != nonce
                or claims.get("azp", client) != client
                or isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and claims.get("azp") != client):
            raise ValueError("ID token does not match this sign-in")
        return claims["sub"]
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise ValueError("Could not verify the identity returned by ChatGPT.") from exc


def browser_grant(host_id, saved_client):
    state, nonce, verifier = (secrets.token_urlsafe(40) for _ in range(3))
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # The callback URL contains a one-time authorization code.

        def do_GET(self):
            if self.headers.get("Host") != address:
                self.send_error(400)
                return
            url = urlsplit(self.path)
            if url.path == "/connect":
                self.send_response(302)
                self.send_header("Location", authorize_url)
                body = b""
            elif url.path == "/":
                self.send_response(200)
                body = (b"<title>Campaign Comment Insights</title><h1>Campaign Comment Insights</h1>"
                        b"<p>Use your ChatGPT plan to classify comments on this computer.</p>"
                        b"<p><a href='/connect'>Continue with ChatGPT</a></p>"
                        b"<a href='https://chatgpt.com/settings/usage'>Manage plan usage</a>")
            elif url.path == "/auth/callback":
                params = parse_qs(url.query)
                if params.get("state") != [state]:
                    self.send_error(400, "Invalid sign-in state")
                    return
                self.send_response(200)
                result.update(params)
                body = (b"<title>Campaign Comment Insights</title>"
                        b"<script>history.replaceState(null, '', '/auth/callback')</script>"
                        b"<h1>Browser sign-in step finished</h1><p>You can close this tab. "
                        b"Campaign Comment Insights is checking the result in the terminal where you started it.</p>")
            else:
                self.send_error(404)
                return
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        address = f"127.0.0.1:{server.server_port}"
        origin = "http://" + address
        redirect = origin + "/auth/callback"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = dict(client_id=saved_client or "dynamic_agent_client", ext_agent_host_id=host_id,
                      response_type="code", redirect_uri=redirect, resource=RESOURCE,
                      scope="openid profile email offline_access resource.invoke " + PLAN_SCOPE,
                      state=state, nonce=nonce, code_challenge_method="S256", code_challenge=challenge)
        if not saved_client:
            params["agent_name_hint"] = "Campaign Comment Insights"
        authorize_url = AUTH + "/api/accounts/authorize?" + urlencode(params)
        print(f"Continue with ChatGPT at {origin}/", file=sys.stderr, flush=True)
        webbrowser.open(origin + "/")
        deadline = time.monotonic() + 900
        while not result and time.monotonic() < deadline:
            server.timeout = max(0, deadline - time.monotonic())
            server.handle_request()
    if "error" in result or len(result.get("code", [])) != 1:
        raise ValueError("ChatGPT sign-in was declined, incomplete or expired.")
    clients = result.get("client_id", [saved_client])
    if (len(clients) != 1 or not clients[0] or clients[0] == "dynamic_agent_client"
            or saved_client and clients[0] != saved_client):
        raise ValueError("ChatGPT returned an invalid client registration.")
    return clients[0], result["code"][0], verifier, nonce, redirect


def sign_in():
    try:
        import jwt
        import openai
    except ImportError as exc:
        raise ValueError("Install the ChatGPT dependencies with python -m pip install -r requirements.txt.") from exc

    profile = os.environ.get("WEFRA_CHATGPT_PROFILE", "default")
    with closing(registration_db()) as db:
        host_id = db.execute("SELECT id FROM host").fetchone()[0]
        saved = db.execute("SELECT client, subject FROM profiles WHERE name=?", (profile,)).fetchone()
        client, code, verifier, nonce, redirect = browser_grant(host_id, saved[0] if saved else None)
        with db:
            db.execute("INSERT OR IGNORE INTO profiles(name, client) VALUES(?, ?)", (profile, client))
        if db.execute("SELECT client FROM profiles WHERE name=?", (profile,)).fetchone()[0] != client:
            raise ValueError("This profile registered in another process. Run again to use that registration.")
        tokens = token_request(grant_type="authorization_code", client_id=client, code=code,
                               code_verifier=verifier, redirect_uri=redirect)
        subject = verify_identity(tokens.get("id_token", ""), client, nonce)
        with db:
            changed = db.execute("UPDATE profiles SET subject=? WHERE name=? AND (subject IS NULL OR subject=?)",
                                 (subject, profile, subject)).rowcount
            if not changed:
                raise ValueError("The signed-in account does not match the saved profile.")
    session = PlanSession(client, subject, tokens)
    session.select_model()
    print(f"Using ChatGPT plan with {session.model}. Manage usage at https://chatgpt.com/settings/usage",
          file=sys.stderr, flush=True)
    return session


class PlanSession:
    """Keep expiring and rotating credentials in memory for this invocation."""

    def __init__(self, client, subject, tokens):
        self.client, self.subject = client, subject
        self.scopes = set()
        self.refresh_token = None
        self.accept(tokens)

    def accept(self, tokens):
        scopes = set(tokens["scope"].split()) if "scope" in tokens else self.scopes
        if PLAN_SCOPE not in scopes:
            raise ValueError("ChatGPT plan usage was not granted. Review the app connection in ChatGPT settings.")
        if tokens.get("token_type", "").lower() != "bearer" or not tokens.get("access_token") or not tokens.get("expires_in"):
            raise ValueError("ChatGPT returned an incomplete access token.")
        self.scopes = scopes
        self.access = tokens["access_token"]
        self.refresh_token = tokens.get("refresh_token", self.refresh_token)
        self.expires = time.monotonic() + int(tokens["expires_in"])

    def select_model(self):
        req = Request(RESOURCE + "/models", headers={"Authorization": "Bearer " + self.access})
        with urlopen(req, timeout=30) as response:
            models = [m["slug"] for m in json.load(response).get("models", []) if m.get("visibility") == "list"]
        if not models:
            raise ValueError("No eligible ChatGPT plan model was available.")
        self.model = "gpt-6.2-sol" if "gpt-6.2-sol" in models else models[0]

    def classify(self, prompt, comment, *, on_request=None):
        import httpx
        import openai
        from classification import parse_classification

        if time.monotonic() + 30 >= self.expires:
            if not self.refresh_token:
                raise ValueError("ChatGPT sign-in has expired. Resume the delivery and sign in again.")
            tokens = token_request(grant_type="refresh_token", client_id=self.client, refresh_token=self.refresh_token)
            if "id_token" in tokens and verify_identity(tokens["id_token"], self.client) != self.subject:
                raise ValueError("ChatGPT refreshed the session for a different account.")
            self.accept(tokens)
        try:
            with openai.OpenAI(api_key=self.access, base_url=RESOURCE, max_retries=0, timeout=90) as api:
                if on_request is not None:
                    on_request()
                with api.responses.create(model=self.model, instructions=prompt, input=[{"role": "user", "content": comment}],
                                          store=False, stream=True) as events:
                    for event in events:
                        if event.type == "response.completed" and event.response.status == "completed":
                            return parse_classification(event.response.output_text)
                        if event.type in ("response.failed", "response.incomplete", "error"):
                            raise ValueError(f"ChatGPT did not complete the classification ({event.type}).")
        except httpx.TransportError as exc:
            raise ValueError(f"ChatGPT stream interrupted ({type(exc).__name__}).") from exc
        except openai.APIError as exc:
            status = getattr(exc, "status_code", None)
            code = getattr(exc, "code", None)
            known_codes = {"rate_limit_exceeded", "insufficient_quota", "server_error", "internal_server_error",
                           "overloaded", "usage_limit_reached", "invalid_token", "model_not_found"}
            detail = code if code in known_codes else type(exc).__name__
            detail = f"{status}, {detail}" if status else detail
            raise ValueError(f"ChatGPT request failed ({detail}).") from exc
        raise ValueError("ChatGPT stream ended without a completed classification.")
