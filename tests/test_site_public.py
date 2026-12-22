"""test_site_public.py - the public site: limits answered as 429 + Retry-After, Google/GitHub sign-in (state, PKCE,
signed cookies), and a signed-in learner confined to their own learner id. Providers are faked with httpx.MockTransport."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from web.auth import SESSION_COOKIE, Auth, auth_from_env, learner_id_for, sign
from web.dev_server import create_site
from web.limits import Limits, MemoryStore

SECRET = "s" * 40
SITE = "https://site.example"
CLIENTS = {"google": ("gid", "gsecret"), "github": ("hid", "hsecret")}


def provider(request: httpx.Request) -> httpx.Response:
    """A fake Google and GitHub: token endpoints and profile endpoints."""
    url = str(request.url)
    if url == "https://oauth2.googleapis.com/token":
        return httpx.Response(200, json={"access_token": "google-at"})
    if url == "https://openidconnect.googleapis.com/v1/userinfo":
        assert request.headers["authorization"] == "Bearer google-at"
        return httpx.Response(200, json={"sub": "1234567890", "name": "Ana"})
    if url == "https://github.com/login/oauth/access_token":
        return httpx.Response(200, json={"access_token": "github-at"})
    if url == "https://api.github.com/user":
        assert request.headers["authorization"] == "Bearer github-at"
        return httpx.Response(200, json={"id": 42, "login": "ana"})
    return httpx.Response(404)


def make(limits=None, auth="default", seen_api=None, seen_provider=None):
    def api(request):
        if seen_api is not None:
            seen_api.append(request)
        return httpx.Response(200, json={"ok": True})

    def auth_side(request):
        if seen_provider is not None:
            seen_provider.append(request)
        return provider(request)

    site = create_site("https://api.example", "token", transport=httpx.MockTransport(api), limits=limits,
                       auth=Auth(SECRET, SITE, dict(CLIENTS)) if auth == "default" else auth,
                       auth_transport=httpx.MockTransport(auth_side))
    return TestClient(site, base_url="https://testserver", follow_redirects=False)


def session_for(account: str, secret: str = SECRET) -> dict:
    return {"Cookie": f"{SESSION_COOKIE}={sign(secret, 'session', {'account': account, 'name': 'A'}, 3600)}"}


# --- limits -----------------------------------------------------------------------------------------------------------

def test_a_guest_over_the_daily_allowance_gets_429_with_a_long_retry_after_and_the_api_is_not_called():
    seen = []
    client = make(Limits(MemoryStore(), guest=(100, 1), signed_in=(100, 5), pool_minutes=1000), seen_api=seen)
    talk = {"learner_id": "lin", "scene_id": "coffee", "conversation": []}
    assert client.post("/api/talk", json=talk).status_code == 200
    assert client.post("/api/learners/lin/entries", json={"entries": ["hi"]}).status_code == 200   # not a turn
    answer = client.post("/api/talk", json=talk)
    assert answer.status_code == 429
    assert answer.json()["limit"] == "visitor_day" and "sign in" in answer.json()["detail"]
    assert int(answer.headers["retry-after"]) > 5
    assert len(seen) == 2


def test_the_per_minute_limit_and_the_pool_answer_429_too():
    client = make(Limits(MemoryStore(), guest=(1, 100), signed_in=(100, 100), pool_minutes=1000))
    assert client.get("/api/health").status_code == 200
    answer = client.get("/api/health")
    assert (answer.status_code, answer.json()["limit"]) == (429, "minute")
    assert 0 < int(answer.headers["retry-after"]) <= 61

    client = make(Limits(MemoryStore(), guest=(100, 100), signed_in=(100, 100), pool_minutes=1))
    assert client.get("/api/health").status_code == 200      # one wake is about 4 minutes: the pool is used up
    answer = client.get("/api/health", headers=session_for("google:1"))
    assert (answer.status_code, answer.json()["limit"]) == (429, "pool_day")
    assert "tomorrow" in answer.json()["detail"]


def test_guests_are_counted_by_their_first_forwarded_address():
    client = make(Limits(MemoryStore(), guest=(1, 100), signed_in=(100, 100), pool_minutes=1000))
    assert client.get("/api/health", headers={"X-Forwarded-For": "1.1.1.1, 10.0.0.1"}).status_code == 200
    assert client.get("/api/health", headers={"X-Forwarded-For": "2.2.2.2, 10.0.0.1"}).status_code == 200
    assert client.get("/api/health", headers={"X-Forwarded-For": "1.1.1.1, 10.0.0.9"}).status_code == 429


def test_without_limits_nothing_is_refused():
    client = make(limits=None, auth=None)
    for _ in range(30):
        assert client.get("/api/health").status_code == 200


# --- sign-in ----------------------------------------------------------------------------------------------------------

def test_google_sign_in_with_state_and_pkce_gives_a_session_and_an_own_learner_id():
    seen = []
    client = make(seen_provider=seen)
    start = client.get("/auth/google/start")
    assert start.status_code == 302
    target = urlparse(start.headers["location"])
    query = {key: values[0] for key, values in parse_qs(target.query).items()}
    assert target.netloc == "accounts.google.com"
    assert query["redirect_uri"] == f"{SITE}/auth/google/callback" and query["code_challenge_method"] == "S256"
    cookie = start.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie

    done = client.get("/auth/google/callback", params={"state": query["state"], "code": "the-code"})
    assert done.status_code == 303 and done.headers["location"] == "/#words"
    token_form = parse_qs(seen[0].content.decode())
    verifier = token_form["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == query["code_challenge"]

    me = client.get("/auth/me").json()
    assert me["account"]["account"] == "google:1234567890" and me["account"]["name"] == "Ana"
    assert me["account"]["learner_id"].startswith("g_") and me["providers"] == ["github", "google"]


def test_github_sign_in_gives_gh_and_the_account_number():
    client = make()
    query = parse_qs(urlparse(client.get("/auth/github/start").headers["location"]).query)
    assert client.get("/auth/github/callback", params={"state": query["state"][0], "code": "c"}).status_code == 303
    assert client.get("/auth/me").json()["account"]["learner_id"] == "gh_42"
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/auth/me").json()["account"] is None


def test_a_wrong_state_a_tampered_or_missing_flow_cookie_or_another_providers_cookie_is_rejected():
    start = make().get("/auth/google/start")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    flow = start.cookies["scene_oauth"]
    sent = {"Cookie": f"scene_oauth={flow}"}

    def callback(provider, state, headers):
        client = make()
        answer = client.get(f"/auth/{provider}/callback", params={"state": state, "code": "c"}, headers=headers)
        assert (SESSION_COOKIE in answer.cookies) == (answer.status_code == 303)   # a session only on success
        return answer.status_code

    assert callback("google", "guess", sent) == 400                     # wrong state
    assert callback("github", state, sent) == 400                       # Google's cookie on GitHub's callback
    assert callback("google", state, {}) == 400                         # no cookie
    body, mac = flow.split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    forged = base64.urlsafe_b64encode(json.dumps({**payload, "state": "mine"}).encode()).rstrip(b"=").decode()
    assert callback("google", "mine", {"Cookie": f"scene_oauth={forged}.{mac}"}) == 400   # edited cookie
    assert callback("google", state, sent) == 303                       # the genuine pair still works


def test_forged_session_cookies_are_ignored():
    client = make()
    assert client.get("/auth/me", headers=session_for("google:1", secret="x" * 40)).json()["account"] is None
    good = session_for("google:1")["Cookie"]
    tampered = good[:-3] + ("AAA" if not good.endswith("AAA") else "BBB")
    assert client.get("/auth/me", headers={"Cookie": tampered}).json()["account"] is None
    flow_as_session = sign(SECRET, "flow", {"account": "google:1"}, 3600)       # a cookie for another purpose
    assert client.get("/auth/me", headers={"Cookie": f"{SESSION_COOKIE}={flow_as_session}"}).json()["account"] is None
    expired = sign(SECRET, "session", {"account": "google:1"}, -10)
    assert client.get("/auth/me", headers={"Cookie": f"{SESSION_COOKIE}={expired}"}).json()["account"] is None


def test_a_provider_that_does_not_confirm_the_account_fails_cleanly():
    def refusing(request):
        return httpx.Response(400, json={"error": "bad_verification_code"})
    site = create_site("https://api.example", "token", transport=httpx.MockTransport(lambda r: httpx.Response(200)),
                       auth=Auth(SECRET, SITE, dict(CLIENTS)), auth_transport=httpx.MockTransport(refusing))
    client = TestClient(site, base_url="https://testserver", follow_redirects=False)
    state = parse_qs(urlparse(client.get("/auth/github/start").headers["location"]).query)["state"][0]
    assert client.get("/auth/github/callback", params={"state": state, "code": "c"}).status_code == 400
    assert SESSION_COOKIE not in client.cookies


# --- one's own learner id ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("method, path, body", [
    ("GET", "/api/learners/lin/entries", None),
    ("POST", "/api/learners/lin/entries", {"entries": ["hi"]}),
    ("POST", "/api/learners", {"learner_id": "lin"}),
    ("POST", "/api/talk", {"learner_id": "gh_43", "scene_id": "coffee", "conversation": []}),
])
def test_a_signed_in_learner_cannot_touch_another_learner_id(method, path, body):
    seen = []
    client = make(seen_api=seen)
    answer = client.request(method, path, json=body, headers=session_for("github:42"))
    assert answer.status_code == 403 and seen == []


def test_a_signed_in_learner_uses_their_own_id_and_duplicate_keys_cannot_sneak_past():
    seen = []
    client = make(seen_api=seen)
    own = learner_id_for("github:42")
    assert client.get(f"/api/learners/{own}/entries", headers=session_for("github:42")).status_code == 200
    assert client.post("/api/learners", json={"learner_id": own}, headers=session_for("github:42")).status_code == 200
    assert json.loads(seen[-1].content) == {"learner_id": own}
    sneaky = f'{{"learner_id": "{own}", "learner_id": "lin"}}'
    answer = client.post("/api/learners", content=sneaky, headers={**session_for("github:42"),
                                                                   "Content-Type": "application/json"})
    assert answer.status_code == 403 and len(seen) == 2


@pytest.mark.parametrize("method, path, body", [
    ("POST", "/api/learners/{id}/material", {"text": "A napkin.", "scene_id": "coffee"}),
    ("GET", "/api/learners/{id}/targets", None),
    ("POST", "/api/learners/{id}/targets", {"keep": []}),
])
def test_material_and_targets_are_only_for_the_signed_in_learners_own_id(method, path, body):
    seen = []
    client = make(seen_api=seen)
    own = learner_id_for("github:42")
    assert client.request(method, path.format(id=own), json=body, headers=session_for("github:42")).status_code == 200
    other = client.request(method, path.format(id="lin"), json=body, headers=session_for("github:42"))
    guest = client.request(method, path.format(id=own), json=body)
    assert other.status_code == 403 and guest.status_code == 403 and len(seen) == 1


def test_a_guest_cannot_use_an_accounts_learner_id_once_sign_in_exists():
    seen = []
    assert make(seen_api=seen).get("/api/learners/gh_42/entries").status_code == 403
    assert make(seen_api=seen).post("/api/talk", json={"learner_id": "g_abc"}).status_code == 403
    assert seen == []
    assert make(auth=None).get("/api/learners/gh_42/entries").status_code == 200    # no sign-in: as before


# --- providers on or off ----------------------------------------------------------------------------------------------

def test_a_provider_without_its_settings_is_hidden_and_its_routes_are_off():
    client = make(auth=Auth(SECRET, SITE, {"google": ("", ""), "github": ("hid", "hsecret")}))
    assert client.get("/auth/me").json()["providers"] == ["github"]
    assert client.get("/auth/google/start").status_code == 404
    assert client.get("/auth/github/start").status_code == 302


def test_without_sign_in_settings_only_guests_exist(monkeypatch):
    for name in ("SCENE_SESSION_SECRET", "SCENE_SITE_URL", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
                 "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    assert auth_from_env() is None
    monkeypatch.setenv("SCENE_SESSION_SECRET", SECRET)
    monkeypatch.setenv("SCENE_SITE_URL", SITE + "/")
    monkeypatch.setenv("GITHUB_CLIENT_ID", "hid")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "hsecret")
    assert sorted(auth_from_env().clients) == ["github"] and auth_from_env().site_url == SITE
    client = make(auth=None)
    assert client.get("/auth/me").json() == {"account": None, "providers": [], "allowance": None}
    assert client.get("/auth/github/start").status_code == 404


def test_a_short_session_secret_is_refused():
    with pytest.raises(ValueError):
        Auth("short", SITE, {})


def test_learner_ids_from_accounts_fit_the_apis_pattern():
    import re
    for account in ("google:1234567890", "github:42", "google:" + "9" * 200, "github:notanumber"):
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", learner_id_for(account))
