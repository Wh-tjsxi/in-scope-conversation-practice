"""
auth.py - sign-in with Google or GitHub for the public website: our own code, the standard authorization-code flow.

    /auth/<provider>/start      sends the browser to the provider, with a random `state` (and, for Google, a PKCE
                                challenge) kept in a short-lived signed cookie
    /auth/<provider>/callback   checks that `state`, trades the code for the account (server to provider, over TLS) and
                                sets the session cookie
    /auth/me, /auth/logout      who is signed in and which providers are on; sign out

Cookies are signed with HMAC-SHA256 (stdlib) using SCENE_SESSION_SECRET; they hold no secret, only what they say. The
session holds only the account id ("google:<sub>" / "github:<id>"), a display name and the learner id derived from the
account. Settings: GOOGLE_CLIENT_ID/_SECRET, GITHUB_CLIENT_ID/_SECRET, SCENE_SITE_URL (the callback base),
SCENE_SESSION_SECRET. A provider with a missing setting is off; with no secret, sign-in is off and guests still work.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from html import escape
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

SESSION_COOKIE = "scene_session"
FLOW_COOKIE = "scene_oauth"
SESSION_SECONDS = 30 * 24 * 3600
FLOW_SECONDS = 600
ACCOUNT_PREFIXES = ("g_", "gh_")        # learner ids of signed-in accounts; a guest may not use them

PROVIDERS = {
    "google": {"authorize": "https://accounts.google.com/o/oauth2/v2/auth",
               "token": "https://oauth2.googleapis.com/token",
               "user": "https://openidconnect.googleapis.com/v1/userinfo",
               "scope": "openid profile"},
    "github": {"authorize": "https://github.com/login/oauth/authorize",
               "token": "https://github.com/login/oauth/access_token",
               "user": "https://api.github.com/user",
               "scope": ""},                      # no scope: the public profile only
}


@dataclass
class Auth:
    secret: str
    site_url: str
    clients: dict[str, tuple[str, str]] = field(default_factory=dict)    # provider -> (client id, client secret)

    def __post_init__(self) -> None:
        if len(self.secret) < 32:
            raise ValueError("SCENE_SESSION_SECRET must be at least 32 characters")
        self.site_url = self.site_url.rstrip("/")
        self.clients = {name: pair for name, pair in self.clients.items() if name in PROVIDERS and all(pair)}


def auth_from_env() -> Auth | None:
    secret, site_url = os.environ.get("SCENE_SESSION_SECRET", ""), os.environ.get("SCENE_SITE_URL", "")
    if not secret or not site_url:
        return None
    return Auth(secret, site_url, {name: (os.environ.get(f"{name.upper()}_CLIENT_ID", ""),
                                          os.environ.get(f"{name.upper()}_CLIENT_SECRET", "")) for name in PROVIDERS})


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(secret: str, purpose: str, payload: dict, seconds: int) -> str:
    """purpose keeps a flow cookie from being replayed as a session cookie and the other way round."""
    body = _b64(json.dumps({**payload, "exp": int(time.time()) + seconds}, separators=(",", ":")).encode())
    mac = hmac.new(secret.encode(), f"{purpose}.{body}".encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def unsign(secret: str, purpose: str, value: str | None) -> dict | None:
    try:
        body, mac = (value or "").split(".")
        good = hmac.new(secret.encode(), f"{purpose}.{body}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(good, _unb64(mac)):
            return None
        payload = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) and payload.get("exp", 0) > time.time() else None


def learner_id_for(account: str) -> str:
    """google:<sub> -> g_<24 hex>; github:<id> -> gh_<id>. Always matches [A-Za-z0-9_-]{1,64}."""
    provider, _, number = account.partition(":")
    if provider == "github" and number.isdigit() and len(number) <= 40:
        return f"gh_{number}"
    return "g_" + hashlib.sha256(account.encode()).hexdigest()[:24]


def account_of(request: Request, auth: "Auth | None") -> dict | None:
    """The signed-in account ({"account", "name", "learner_id"}) or None for a guest."""
    if auth is None:
        return None
    session = unsign(auth.secret, "session", request.cookies.get(SESSION_COOKIE))
    if not session or not isinstance(session.get("account"), str):
        return None
    return {"account": session["account"], "name": str(session.get("name", ""))[:80],
            "learner_id": learner_id_for(session["account"])}


def _cookie(response: Response, name: str, value: str, seconds: int, path: str = "/") -> None:
    response.set_cookie(name, value, max_age=seconds, path=path, httponly=True, secure=True, samesite="lax")


def _failed(reason: str) -> Response:
    page = (f'<!DOCTYPE html><meta charset="utf-8"><title>Sign-in failed</title><p>Sign-in did not complete '
            f'({escape(reason)}). 登录未完成。</p><p><a href="/">Back to the practice site · 返回</a></p>')
    response = Response(page, 400, media_type="text/html")
    response.delete_cookie(FLOW_COOKIE, path="/auth")
    return response


def add_auth_routes(site: FastAPI, auth: Auth | None, http: httpx.AsyncClient, allowance: dict | None) -> None:
    @site.get("/auth/me")
    async def me(request: Request) -> dict:
        return {"account": account_of(request, auth), "providers": sorted(auth.clients) if auth else [],
                "allowance": allowance}

    @site.post("/auth/logout")
    async def logout() -> Response:
        response = JSONResponse({"ok": True})
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @site.get("/auth/{provider}/start")
    async def start(provider: str) -> Response:
        if auth is None or provider not in auth.clients:
            return Response(status_code=404)
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        query = {"client_id": auth.clients[provider][0], "redirect_uri": f"{auth.site_url}/auth/{provider}/callback",
                 "response_type": "code", "state": state, "scope": PROVIDERS[provider]["scope"]}
        if provider == "google":
            query |= {"code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
                      "code_challenge_method": "S256", "prompt": "select_account"}
        response = RedirectResponse(f"{PROVIDERS[provider]['authorize']}?{urlencode(query)}", 302)
        _cookie(response, FLOW_COOKIE, sign(auth.secret, "flow", {"provider": provider, "state": state,
                                                                  "verifier": verifier}, FLOW_SECONDS),
                FLOW_SECONDS, path="/auth")
        return response

    @site.get("/auth/{provider}/callback")
    async def callback(provider: str, request: Request) -> Response:
        if auth is None or provider not in auth.clients:
            return Response(status_code=404)
        flow = unsign(auth.secret, "flow", request.cookies.get(FLOW_COOKIE))
        state, code = request.query_params.get("state", ""), request.query_params.get("code", "")
        if not flow or flow.get("provider") != provider or not hmac.compare_digest(str(flow.get("state")), state):
            return _failed("the sign-in link expired or did not match; please try again")
        if not code:
            return _failed(request.query_params.get("error", "no code")[:60])
        try:
            account, name = await _exchange(provider, auth, code, flow["verifier"], http)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return _failed(f"{provider} did not confirm the account")
        response = RedirectResponse("/#words", 303)       # the page opens the word list after a fresh sign-in
        response.delete_cookie(FLOW_COOKIE, path="/auth")
        _cookie(response, SESSION_COOKIE, sign(auth.secret, "session", {"account": account, "name": name},
                                               SESSION_SECONDS), SESSION_SECONDS)
        return response


async def _exchange(provider: str, auth: Auth, code: str, verifier: str, http: httpx.AsyncClient) -> tuple[str, str]:
    """The code -> an access token -> the account. Raises on any unexpected answer."""
    client_id, client_secret = auth.clients[provider]
    form = {"client_id": client_id, "client_secret": client_secret, "code": code,
            "redirect_uri": f"{auth.site_url}/auth/{provider}/callback"}
    if provider == "google":
        form |= {"grant_type": "authorization_code", "code_verifier": verifier}
    answer = await http.post(PROVIDERS[provider]["token"], data=form, headers={"Accept": "application/json"})
    answer.raise_for_status()
    token = answer.json()["access_token"]
    if not isinstance(token, str) or not token:
        raise ValueError("no access token")
    user = await http.get(PROVIDERS[provider]["user"], headers={"Authorization": f"Bearer {token}",
                                                                 "Accept": "application/json"})
    user.raise_for_status()
    profile = user.json()
    if provider == "google":
        sub = str(profile["sub"])
        if not sub:
            raise ValueError("no account id")
        return f"google:{sub}", str(profile.get("name") or "Google learner")[:80]
    number = profile["id"]
    if not isinstance(number, int):
        raise ValueError("no account id")
    return f"github:{number}", str(profile.get("name") or profile.get("login") or "GitHub learner")[:80]
