# The public practice site

`deploy/modal_site.py` serves the website (`web/`) on Modal, CPU only, in front of the GPU scene API. It adds:

- **Cost limits** (`web/limits.py`): a shared pool of **809 GPU-awake minutes (≈ $10) per UTC day** for everyone together;
  **30 partner lines a day per guest** (counted by internet address) and **60 per signed-in learner** (counted by
  account); per minute, **6 requests for a guest, 12 signed in**. Only partner lines (POST /talk) count toward the
  daily lines; every request that reaches the GPU API counts per minute and toward the pool. Over a limit the site
  answers 429 with `Retry-After`, and the page shows the message instead of retrying.
- **Sign-in with Google or GitHub** (`web/auth.py`), our own code. A signed-in learner gets a word list only they can
  use; guests keep the "practice name" trial.

Expected URL once deployed (not verified until `modal deploy` prints it):
`https://wh-tjsxi--scene-practice-site-serve.modal.run`. Below it is written `<SITE>`.

## OAUTH-SETUP

You need the site's URL first (deploy once without sign-in, or use the expected URL above). Each provider gives a
**client ID** and a **client secret**; keep the secrets out of git and chat.

### Google

1. Open <https://console.cloud.google.com/> and pick (or create) a project: top bar, project picker, **New project**.
2. **APIs & Services → OAuth consent screen** (newer consoles: **Google Auth Platform → Branding**):
   - User type **External**; app name e.g. "Scene practice"; your email as support and developer contact.
   - Scopes: only `openid` and `.../auth/userinfo.profile` (the site asks for nothing else).
   - **Audience**: while "Testing", only the test users you add can sign in; press **Publish app** to let anyone in
     (with only these basic scopes Google does not require a review).
3. **APIs & Services → Credentials → + Create credentials → OAuth client ID**.
   - Application type: **Web application**; name: "Scene practice site".
   - **Authorized redirect URIs → + Add URI**: `<SITE>/auth/google/callback`
   - **Create**, then copy the **Client ID** and **Client secret**.

### GitHub

1. GitHub → your avatar → **Settings → Developer settings → OAuth Apps → New OAuth App**.
2. Application name "Scene practice"; **Homepage URL** `<SITE>`;
   **Authorization callback URL** `<SITE>/auth/github/callback`. Leave "Enable Device Flow" off. **Register application**.
3. Copy the **Client ID**; press **Generate a new client secret** and copy it (shown once).

### The Modal secret

```
modal secret create scene-site \
  SCENE_SITE_URL=<SITE> \
  SCENE_SESSION_SECRET=<a long random string, e.g. the output of: python3 -c "import secrets; print(secrets.token_urlsafe(48))"> \
  GOOGLE_CLIENT_ID=<google client id> GOOGLE_CLIENT_SECRET=<google client secret> \
  GITHUB_CLIENT_ID=<github client id> GITHUB_CLIENT_SECRET=<github client secret>
```

A provider whose two values are missing is simply hidden; with no `SCENE_SESSION_SECRET` or `SCENE_SITE_URL`, sign-in
is off and guests still work. To change a value later, run the command again with `--force`. The site also reads the
existing `scene-model-token` secret (the GPU API's token); the browser never sees it.

### Deploy and stop

```
modal deploy deploy/modal_site.py      # prints the site URL
modal app stop scene-practice-site     # take the site down (the GPU app is separate)
```

## What the limits do and do not do

- The **pool** is the cost cap: it estimates GPU-awake time (a wake ≈ 121 s cold start + 120 s idle tail, so ~4 min per
  wake from sleep), is stored in the Modal Dict `scene-practice-site-limits`, and survives site restarts.
- Per-visitor counts live in the site container's memory: they reset if the site scales down (5 idle minutes) or
  restarts. A guest can change address to get more lines; the pool still caps the day.
- The pool estimates **one** GPU. The practice app may run up to 2 GPUs at once (`SCENE_MAX_GPUS`, founder's choice,
  2026-12-22), so on a day busy enough to start the second one the real GPU time can be up to 2× the pool's estimate
  (809 GPU-minutes a day ≈ $10 estimated, ≤ $20 real; founder, 2026-12-22).
- Learners' saved words live in a Modal Dict, which deletes an entry after 7 days with no reads or writes
  (https://modal.com/docs/guide/dicts). A learner away for a week starts with an empty word list. Accepted by the
  founder (2026-12-22) for now.
- Outside all of it: Modal's workspace budget (Usage & Billing).
