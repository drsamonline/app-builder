#!/usr/bin/env python3
"""drsoam.py — ONE shared module for every drsamonline refresh.

It fetches the repo list once and emits any of four outputs:

    python3 drsoam.py dashboard    # -> data.json                 (the console)
    python3 drsoam.py store        # -> docs/data/products.json   (the store)
    python3 drsoam.py posts        # -> docs/data/posts.json      (the blog)
    python3 drsoam.py plan         # -> rewrites the plan's status block

The point: **one exclusion list**, so the four outputs can never drift apart.
Previously each generator carried its own copy of the meta-repo list, and they
diverged (Matneo was excluded in one and not another).

Dependency-free. Set GH_TOKEN to raise the API rate limit.

MIT License. (c) 2026 Dr Sohil Momin.
"""
import base64, json, os, re, subprocess, sys, urllib.request, urllib.parse, datetime
from pathlib import Path
from collections import Counter

OWNER = "drsamonline"

# ---- the ONE exclusion list -------------------------------------------------
# Not products: the tooling, the storefront itself, and the kits.
META = {
    "drsamonline", "drsamonline.github.io", "app-builder", "skills", "profile-kit",
    "forge", "registry", "knowledge", "dashboard", "Matneo",
    # the change log: tooling, not a product. Without this it is counted as one
    # and appears on the hub with a licence badge, which is wrong twice over.
    "audit",
}
KITS = {
    "web-kit", "optical-kit", "crypto-kit", "compress-kit", "lan-kit", "game-kit",
    "astro-kit", "repertory-kit", "search-kit", "srs-kit", "book-kit", "case-kit",
    "frame-kit", "export-kit",
}

HOMEOPATHY = {"kent-repertory-explorer", "boericke-repertory", "remedy-relationship-explorer",
              "MATERIA-MEDICA-BUILDER", "open-materia-medica", "whispering-body-first-aid",
              "gentle-pediatrics-companion", "skin-case-tracker", "unstoppable-mind-companion",
              "mnemosyne-companion", "the-symphony-companion"}
HEALTH = {"bmi-bmr-tdee-macros-fluid-calculator"}
GAMES = {"neon-games", "neon-runner", "retro-strike", "idle-city-ages-of-growth",
         "dance-fight", "aethelgard-games", "AethelgardVN"}
DATA = {"homoeopathic-materia-medica-repertory-json", "OMM"}
UTILITIES = {"offline-pdf-toolkit", "CLDR", "TTB", "All4ONE", "ULTIMATE-WINDOWS-OPTIMIZER",
             "The_Browser", "NEO", "SmartNotes", "conqueror-os", "ambient-sound-studio",
             "read-live-transform-app", "smartbill-app", "HMS", "lexora", "lockhtml"}
FEATURED = {"today-card", "kent-repertory-explorer", "bmi-bmr-tdee-macros-fluid-calculator"}


_CACHE = {}

# Every URL whose fetch FAILED this run, with the reason. A failed fetch and an
# empty result are DIFFERENT things: on 2026-10-25 every authenticated call was
# refused (core quota 0/60) and the module still wrote an empty changes.json and
# a 335-byte feed.xml over the live ones - it reported "no activity" when the
# truth was "could not look". Nothing may be published on a failed fetch.
FAILED = {}

# Things this run could NOT do, published rather than swallowed. The dashboard is the
# estate's public face: a number on it must mean "this is what I measured", never "this is
# what happened to fit in a quota". Each entry below was an `except: pass` that turned a
# failure into a plausible-looking zero.
DEGRADED = []


class FetchError(RuntimeError):
    """A fetch that failed. Distinct from a fetch that returned nothing."""


def _get(url):
    # in-process memo: one fetch per URL per run (fewer API calls, faster)
    if url in _CACHE:
        return _CACHE[url]
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "drsoam"})
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        req.add_header("Authorization", "Bearer " + tok)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
    except Exception as e:
        FAILED[url] = "%s: %s" % (type(e).__name__, e)
        raise FetchError(FAILED[url]) from e
    _CACHE[url] = data
    return data


# What the token could actually see this run. "all" means /user/repos answered with
# everything the account owns; "public-only" means it could not, and the list below is
# the narrower truth. Callers publish this, because a count with no scope is a claim.
SCOPE = "unknown"
SCOPE_NOTE = ""


def _paged(path):
    """Fetch every page of a list endpoint. Stops on a short page or a failure.

    The old code read ONE page of /users/<owner>/repos with no page parameter at all,
    so the moment the account passed 100 public repositories the list would have
    truncated silently - the same defect as the control panel's (F-11).
    """
    out, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        try:
            batch = _get("https://api.github.com%s%sper_page=100&page=%d" % (path, sep, page))
        except FetchError:
            break
        if not isinstance(batch, list) or not batch:
            break
        out += batch
        if len(batch) < 100:
            break
        page += 1
        if page > 20:                      # a hard stop, so a bad endpoint cannot loop
            break
    return out


def _token():
    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")


def _require_full_scope():
    """Is a narrow token a DEFECT in this run, rather than a fact to publish?

    Off by default, because a local run with no credential is legitimately
    public-only. The workflows that PUBLISH A NUMBER about the estate (the plan
    block, the dashboard) set DRSOAM_REQUIRE_FULL_SCOPE=1, because there the
    difference between 147 repositories and 136 is not a scope note - it is a
    published under-count that nothing fails on.
    """
    return os.environ.get("DRSOAM_REQUIRE_FULL_SCOPE") == "1"


def _no_list_reason():
    """Why there is no repository list - and WHICH credential produced the answer.

    A rejected token and an empty estate both arrive here as an empty list, and
    for three cycles the second was reported as the first: the diagnosis was "the
    owner must supply a read token" when the credential was dead on arrival.
    """
    bad = [(u, r) for u, r in FAILED.items() if "/user/repos" in u or "/users/" in u]
    if not bad:
        return "no repository list from /user/repos or /users/%s/repos" % OWNER
    url, reason = bad[0]
    rejected = "401" in reason or "403" in reason
    return ("%s -> %s%s" % (url, reason,
            ". The credential was REJECTED: that is a dead, expired or revoked token, "
            "not an empty estate" if rejected else ""))


def repos():
    """Every live (non-fork) repo, and an honest statement of what was visible.

    Tries /user/repos first, which returns PRIVATE repositories too - but only when the
    token is allowed to see them. A repository-scoped GITHUB_TOKEN (what registry and
    knowledge pass) returns just the calling repository from that endpoint, so the
    public list is used instead and SCOPE says so. The two are compared rather than
    assumed, so this is correct with or without a cross-repository token.

    WITH DRSOAM_REQUIRE_FULL_SCOPE=1 the fallback is refused when a token WAS
    supplied: a token that answers, but cannot see the private repositories, is a
    credential problem to fix, and publishing its narrower answer as the estate is
    how the plan block came to under-state it by 11 repositories, 8 products and 6
    kits while every run reported success.
    """
    global SCOPE, SCOPE_NOTE
    owned = [x for x in _paged("/user/repos?affiliation=owner&sort=pushed") if not x.get("fork")]
    public = [x for x in _paged("/users/%s/repos?sort=pushed" % OWNER) if not x.get("fork")]
    if owned and len(owned) >= len(public):
        SCOPE = "all"
        SCOPE_NOTE = "read with a token that can see every repository the account owns"
        return owned
    if public:
        if _require_full_scope() and _token():
            SCOPE = "failed"
            SCOPE_NOTE = "the token saw only the public repositories, and this run requires all of them"
            raise FetchError(
                "the token saw %d PUBLIC repositories where the account owns at least %d: "
                "/user/repos returned %d. DRSOAM_REQUIRE_FULL_SCOPE=1 means a narrow token is a "
                "DEFECT to fix, not a smaller estate to publish - set FANOUT_TOKEN (a "
                "cross-repository token) and re-run, rather than shipping these numbers."
                % (len(public), len(public), len(owned)))
        SCOPE = "public-only"
        SCOPE_NOTE = ("the token cannot see private repositories, so this list is the PUBLIC "
                      "ones only. Add a cross-repository read token (FANOUT_TOKEN) to the "
                      "workflow to include them.")
        return public
    SCOPE = "failed"
    SCOPE_NOTE = "neither endpoint returned a repository list"
    raise FetchError(_no_list_reason())


_KIT_IDS = None


def _kits():
    """The kit ids: the built-in set PLUS whatever the registry lists (so a new
    kit can never leak into the products list)."""
    global _KIT_IDS
    if _KIT_IDS is None:
        _KIT_IDS = set(KITS) | {k.get("id") for k in kit_list() if k.get("id")}
    return _KIT_IDS


def products(rs=None):
    """The product repos: live, not meta, not a kit.

    A repo whose name ends in '-kit' is ALWAYS a kit - that naming rule means a
    new kit can never leak into the products list even if the registry lags.
    """
    kits = _kits()
    return [r for r in (rs or repos())
            if r["name"] not in META and r["name"] not in kits and not r["name"].endswith("-kit")]


def kit_list():
    """The kits, from the registry's deps.json (the source of truth).

    Reads via the authenticated contents API (the registry is private), and
    accepts either shape: a list of ids, or a list of {id,status} objects.
    Always unioned with the built-in KITS, so a kit can never be missed.
    """
    ids = set(KITS)
    try:
        d = _get("https://api.github.com/repos/%s/registry/contents/deps.json" % OWNER)
        raw = base64.b64decode((d.get("content") or "").replace("\n", "")).decode("utf-8")
        for k in json.loads(raw).get("kits", []):
            if isinstance(k, str):
                ids.add(k)
            elif isinstance(k, dict) and str(k.get("status", "live")) == "live":
                ids.add(k.get("id") or k.get("name"))
    except Exception as e:
        # The docstring promises "a kit can never be missed" because the built-in KITS are
        # always unioned in. That is only true for kits the CODE knows about; a kit
        # declared only in deps.json disappears when this read fails, and nothing said so.
        DEGRADED.append("kit list: registry/deps.json could not be read (%s: %s) - kits "
                        "declared only there are missing from this run"
                        % (type(e).__name__, e))
    ids.discard(None)
    return [{"id": k} for k in sorted(ids)]


_ROLES = None


def roles_by_repo():
    """repo name -> role, from registry/repos.json (the owner's definition).

    F-18: a kit is a kit by ROLE, not by name. This read can fail - the registry is
    private - and when it does the failure is recorded in DEGRADED and {} is
    returned, so the caller falls back to the old name rule AND SAYS SO. A silent
    fallback would publish the old definition under the new label, which is the
    exact defect this function exists to fix.
    """
    global _ROLES
    if _ROLES is None:
        try:
            d = _get("https://api.github.com/repos/%s/registry/contents/repos.json" % OWNER)
            raw = base64.b64decode((d.get("content") or "").replace("\n", "")).decode("utf-8")
            data = json.loads(raw)
            rows = data.get("repos") if isinstance(data, dict) else data
            _ROLES = {(r.get("name") or r.get("repo")): (r.get("role") or "")
                      for r in (rows or []) if isinstance(r, dict)}
            _ROLES.pop(None, None)
        except Exception as e:
            DEGRADED.append("kit roles: registry/repos.json could not be read (%s: %s) - the kit "
                            "count falls back to the NAME rule, which answers a different question"
                            % (type(e).__name__, e))
            _ROLES = {}
    return _ROLES


def kit_names(rs, roles=None):
    """The kits, and which definition produced them.

    Returns (names, definition) where definition is "role" or "name". Both numbers
    are real and they are not the same question: on 2026-10-27 the role rule gave
    13 and the name rule gave 18, and two dashboards publishing one each were both
    right. The caller publishes both, labelled.
    """
    roles = roles_by_repo() if roles is None else roles
    by_name = sorted(r["name"] for r in rs
                     if r["name"].endswith("-kit") and r["name"] not in META)
    if roles:
        by_role = sorted(n for n, role in roles.items() if role == "kit" and n not in META)
        if by_role:
            return by_role, "role"
    return by_name, "name"


def category(n):
    if n in HOMEOPATHY: return "Homeopathy"
    if n in HEALTH: return "Health Tools"
    if n in GAMES: return "Games"
    if n in DATA: return "Data"
    if n in UTILITIES: return "Utilities"
    return "HTML Apps"


def first_sentence(s):
    s = (s or "").strip()
    for end in (". ", "! ", "? "):
        if end in s:
            return s.split(end)[0] + end.strip()
    return s


def pages_url(n):
    return "https://drsamonline.github.io/%s/" % n


def shot(n):
    return "https://drsamonline.github.io/assets/shots/%s.webp" % n


def home(r):
    return r.get("homepage") or pages_url(r["name"])


def score(r):
    return sum([bool(r.get("description")), bool(r.get("license")), bool(r.get("homepage")),
                bool(r.get("has_pages")), not r.get("archived")])


# ---- the four outputs -------------------------------------------------------
# ---- the roadmap shown on the console ("next to come") ---------------------
def roadmap(rs=None):
    """Next to come — DERIVED from live data, because a hard-coded list goes stale.

    This was a fixed list and it drifted: it still queued `audio-kit` long after
    audio-kit was built, so the panel told the owner to wait for work already done.
    A list a human has to remember to edit will always lag; this reads the repos.

    The queue itself lives in the private master list, which the dashboard's token
    cannot read — so this shows what IS observable and says so, rather than guessing.
    """
    rs = rs or repos()
    kits, _ = kit_names(rs)
    prods = [r for r in rs if r["name"] not in META]
    return [
        {"what": "Kits built — %d: %s" % (len(kits), ", ".join(kits)),
         "state": "done", "link": "https://github.com/%s?tab=repositories&q=kit" % OWNER},
        {"what": "Retrofit — adopt a kit into the apps that still hand-roll it. The queue is "
                 "DERIVED from the audit (registry/audit.json), not from a list someone edits",
         "state": "in progress", "link": "https://github.com/drsamonline/forge"},
        {"what": "Apps live — %d products, %d of them pushed in the last 30 days"
                 % (len(prods), sum(1 for r in prods if (r.get("pushed_at") or "") >= _days_ago(30))),
         "state": "done", "link": "https://drsamonline.github.io/"},
        {"what": "The unbuilt queue lives in the master list, which is PRIVATE — the console cannot "
                 "read it, so it is not shown here rather than shown stale",
         "state": "not visible", "link": "https://github.com/drsamonline/knowledge"},
        {"what": "Forge as a licensed product — the commercial pack",
         "state": "planned", "link": "https://github.com/drsamonline/forge"},
    ]


def _search_open(extra="", per_page=100):
    """Open issues AND pull requests for the owner, as one list.

    GitHub's issue search now REFUSES a query that carries neither `is:issue` nor
    `is:pull-request` - HTTP 422, "Query must include 'is:issue' or 'is:pull-request'" -
    so a bare `is:open user:<owner>` returns nothing at all. It did until it didn't:
    on 2026-11-05 the dashboard's community counts went to UNKNOWN and its approvals
    inbox went silently empty, because one call site swallowed the 422 and the other
    published it as a degraded fetch. Ask twice, once per kind, and merge.
    """
    items = []
    for kind in ("issue", "pull-request"):
        q = urllib.parse.quote(("is:open is:%s user:%s %s" % (kind, OWNER, extra)).strip())
        d = _get("https://api.github.com/search/issues" + "?" + "q=" + q
                 + "&" + "per_page=" + str(per_page))
        items += (d.get("items") or [])
    return items


def _days_ago(n):
    return (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%SZ")


def attention():
    """Open pull requests and issues that need the owner (the approvals inbox)."""
    try:
        out = []
        for i in _search_open(per_page=20):
            out.append({"title": i.get("title") or "",
                        "repo": (i.get("repository_url") or "").rsplit("/", 1)[-1],
                        "url": i.get("html_url"),
                        "kind": "PR" if i.get("pull_request") else "issue",
                        "created": i.get("created_at")})
        return out
    except Exception:
        return []


def controls():
    """Deep-links to each workflow's page, where "Run workflow" dispatches it.

    Reads the same fleet scan as the Automations card, so the buttons cannot list a
    workflow the estate no longer has - which the old hand-written table could, and
    did: it offered eleven of thirty-three.
    """
    autos = fleet_schedules() or []
    return [{"label": a["name"], "what": a["what"],
             "url": "https://github.com/%s/%s/actions/workflows/%s" % (OWNER, a["repo"], a["file"])}
            for a in autos]


def _auth_get(url, tok):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "drsoam"})
    if tok:
        req.add_header("Authorization", "Bearer " + tok)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def quota():
    """Actions budget.

    GitHub RETIRED the user-level billing API (it returns 410 Gone), so the live
    figure is ESTIMATED from the private repos' run durations instead. That needs a
    token that can read those repos' Actions runs - a CLASSIC PAT with the 'repo'
    scope, supplied as the BILLING_TOKEN secret.
    """
    out = {"available": False, "included_minutes": 2000,
           "note": "Actions minutes are free on public repos; the private repos draw on the free 2,000 min/month."}
    tok = os.environ.get("BILLING_TOKEN") or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    # 1) try the (retired) billing endpoint first - harmless if it 410s
    try:
        d = _auth_get("https://api.github.com/users/%s/settings/billing/actions" % OWNER, tok)
        out["available"] = True
        out["used_minutes"] = d.get("total_minutes_used")
        out["included_minutes"] = d.get("included_minutes") or 2000
        out["source"] = "billing api"
    except Exception as e:
        # Expected (the endpoint is retired and 410s), so not a warning - but the reason
        # must travel with the number, otherwise an estimate is indistinguishable from a
        # measurement.
        out["billing_api_error"] = "%s: %s" % (type(e).__name__, e)
    # 2) estimate this month's private-repo minutes from run durations
    try:
        mstart = datetime.datetime.now(datetime.timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        total, n = 0.0, 0
        for repo in ("forge", "registry", "knowledge"):
            page = 1
            while page <= 3:
                url = ("https://api.github.com/repos/%s/%s/actions/runs" % (OWNER, repo)
                       + "?" + "per_page=100" + "&" + "page=" + str(page))
                batch = _auth_get(url, tok).get("workflow_runs") or []
                for w in batch:
                    s0 = w.get("run_started_at") or w.get("created_at")
                    e0 = w.get("updated_at")
                    if not s0 or not e0:
                        continue
                    try:
                        s = datetime.datetime.fromisoformat(s0.replace("Z", "+00:00"))
                        e = datetime.datetime.fromisoformat(e0.replace("Z", "+00:00"))
                    except Exception:
                        continue
                    if s < mstart:
                        continue
                    total += max(0.0, (e - s).total_seconds()) / 60.0
                    n += 1
                if len(batch) < 100:
                    break
                page += 1
        out["private_runs"] = n
        out["estimated_minutes"] = round(total, 1)
        if not out["available"]:
            out["note"] = ("Actions minutes are free on public repos; the private repos draw on the free "
                            "2,000 min/month. The billing API is retired (410 Gone), so this is an ESTIMATE "
                            "from %d private-repo run(s) this month." % n)
    except Exception:
        out["private_runs"] = None
        if not out["available"]:
            out["note"] += (" Set BILLING_TOKEN to a CLASSIC PAT with the 'repo' scope so usage can be "
                             "estimated from the private repos' run durations.")
    return out


def changes():
    """A recent-activity feed: pushes, PRs and releases across the account."""
    try:
        d = _get("https://api.github.com/users/%s/events" % OWNER + "?" + "per_page=30")
        out = []
        for e in d:
            t = e.get("type") or ""
            repo = (e.get("repo") or {}).get("name", "").split("/")[-1]
            p = e.get("payload") or {}
            text = ""
            if t == "PushEvent":
                cs = p.get("commits") or []
                if cs:
                    text = (cs[-1].get("message") or "").split("\n")[0][:110]
                else:
                    br = (p.get("ref") or "").split("/")[-1]
                    n = p.get("size") or p.get("distinct_size") or 0
                    text = ("%d commit(s) to %s" % (n, br)) if n else ("pushed to " + br)
            elif t == "PullRequestEvent":
                text = (p.get("action", "") + ": " + ((p.get("pull_request") or {}).get("title") or ""))[:110]
            elif t == "IssuesEvent":
                text = (p.get("action", "") + ": " + ((p.get("issue") or {}).get("title") or ""))[:110]
            out.append({"type": t.replace("Event", ""), "repo": repo,
                        "when": e.get("created_at"), "text": text})
        return out[:20]
    except Exception:
        # None means COULD NOT LOOK. An empty list would mean "we looked, and
        # nothing happened" - and publishing that deletes the live feed.
        return None


def update_history(snap):
    """Append today's snapshot to history.json (idempotent), so the charts can
    show change over weeks instead of a single day."""
    hist = []
    if os.path.exists("history.json"):
        try:
            hist = json.load(open("history.json", encoding="utf-8")).get("history", [])
        except Exception:
            hist = []
    hist = [h for h in hist if h.get("date") != snap["date"]]
    hist.append(snap)
    hist.sort(key=lambda h: h["date"])
    hist = hist[-90:]
    write("history.json", {"generated": snap["date"], "history": hist})
    return hist



def plan_block(rs=None):
    """Built vs planned — the idea list reconciled against the live repos.

    plan.json ships WITH the dashboard (public), so there is no token and no API
    call: the console owns the plan and reconciles it against the repo list it
    already fetches. The idea list is a FORWARD plan and the live repos are what
    exists, so the overlap is reported honestly rather than pretended away.
    """
    if not os.path.exists("plan.json"):
        return None
    try:
        plan = json.load(open("plan.json", encoding="utf-8"))
    except Exception:
        return None
    apps = plan.get("apps") or []
    if not apps:
        return None

    def sl(s):
        return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (s or "").lower())).strip("-")

    # The estate names its app repositories `app-<slug>`; the idea list names the
    # app. Comparing the two raw is how "built" read 3 of 153 while ten of those
    # ideas were live: app-organon-reader IS organon-reader. Both spellings point at
    # one repository, so both are registered against it.
    live = {}
    live_repos = set()
    for r in (rs or repos()):
        n = r["name"]
        if n in META or n.endswith("-kit"):
            continue
        live_repos.add(n)
        k = sl(n)
        live[k] = n
        if k.startswith("app-"):
            live.setdefault(k[4:], n)

    built = 0
    for a in apps:
        s = sl(a.get("slug") or a.get("name"))
        if s in live:
            a["built"] = True
            a["repo"] = live[s]
            built += 1
        else:
            a["built"] = False

    def on_plan(repo):
        k = sl(repo)
        return k in planned_slugs or (k.startswith("app-") and k[4:] in planned_slugs)

    planned_slugs = {sl(a.get("slug") or a.get("name")) for a in apps}
    not_planned = [n for n in live_repos if not on_plan(n)]

    # DELIVERED, NOT MATCHED (2026-12-03).
    #
    # Name matching was the only reconciliation this block had, so an idea that was
    # built INTO another app, shipped inside an existing product, shipped as a
    # utility, or folded as a duplicate had no repository of its own and counted as
    # unbuilt. The card read 30 / 153 while the plan of record
    # (forge/QUEUE/PLAN.json) had 37 of 37 builds done and 0 remaining - every idea
    # delivered, and the page said 123 outstanding.
    #
    # plan.json now carries a `delivery` block derived from that plan, one row per
    # idea with the state it reached. That block is the verdict. Name matching
    # survives as `name_matched`: a cross-check that an idea claiming its own repo
    # really has one, never the headline.
    dv = plan.get("delivery") or {}
    delivered = dv.get("delivered")
    if delivered is None:            # an older plan.json with no delivery block
        delivered = built
    return {
        "planned": len(apps),
        "built": delivered,
        "delivered": delivered,
        "remaining": len(apps) - delivered,
        "unbuilt": len(apps) - delivered,
        "built_as_apps": dv.get("built_as_apps"),
        "merged_into_those_apps": dv.get("merged_into_those_apps"),
        "absorbed_into_existing_apps": dv.get("absorbed_into_existing_apps"),
        "live_as_own_repo": dv.get("live_as_own_repo"),
        "as_utilities": dv.get("as_utilities"),
        "duplicate_specs": dv.get("duplicate_specs"),
        "queue_remaining": dv.get("queue_remaining"),
        "delivery_source": dv.get("source"),
        # What "delivered" means, stated where the number is published. The older
        # owner's definition (working release + landing page + live demo) is what the
        # registry measures per REPOSITORY; this counts IDEAS, and an idea is
        # delivered when it ships anywhere - its own app or inside one.
        "built_definition": ("an idea is delivered when it ships: built as its own app, "
                             "built into another app, shipped inside an existing product, "
                             "shipped as a utility in the toolboxes, or folded as a "
                             "duplicate. From forge/QUEUE/PLAN.json - the queue's own "
                             "accounting. `name_matched` is the old name-only cross-check "
                             "and is not the verdict."),
        "name_matched": built,
        "live_products": len(live_repos),
        "live_not_planned": len(not_planned),
        "plan_generated": plan.get("generated"),
        "link": "https://github.com/%s/dashboard/blob/main/plan.json" % OWNER,
    }



def paused():
    """Projects deliberately parked — NOT deleted, and not lost.

    paused.json ships WITH the dashboard (public), exactly like plan.json, so
    there is no token and no API call. A parked project keeps its spec and its
    study doc; this only records why it stopped and what would resume it, so it
    is visible on the console instead of being forgotten in a backlog.
    """
    if not os.path.exists("paused.json"):
        return []
    try:
        d = json.load(open("paused.json", encoding="utf-8"))
    except Exception:
        return []
    out = []
    for i in (d.get("items") or []):
        out.append({
            "id": i.get("id") or "",
            "name": i.get("name") or i.get("id") or "",
            "what": i.get("what") or "",
            "why": i.get("why") or "",
            "resume": i.get("resume") or "",
            "spec": i.get("spec") or "",
            "since": i.get("since") or "",
        })
    return out


def traffic(rs=None):
    """Views, clones, referrers and popular pages (GitHub keeps only 14 days).

    Needs a token with PUSH access to each repo. The Actions-read token does not
    have that, so we PROBE once and, if it is refused, say so plainly rather than
    making hundreds of calls that all fail. It lights up by itself when a suitable
    token is supplied.
    """
    rs = rs or repos()
    names = [r["name"] for r in rs if r["name"] not in META]
    out = {"available": False, "window": "14 days",
           "note": "Needs a token with push access to the repos (the Actions-read token is not enough).",
           "repos": {}}
    tok = (os.environ.get("TRAFFIC_TOKEN") or os.environ.get("BILLING_TOKEN")
           or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
    if not names or not tok:
        return out
    base = "https://api.github.com/repos/%s/" % OWNER
    try:
        _auth_get(base + names[0] + "/traffic/views", tok)   # the probe
    except Exception:
        return out
    out["available"] = True
    out["note"] = "Last 14 days — GitHub's retention window."
    for n in names:
        try:
            v = _auth_get(base + n + "/traffic/views", tok)
            c = _auth_get(base + n + "/traffic/clones", tok)
            rf = _auth_get(base + n + "/traffic/popular/referrers", tok)
            pp = _auth_get(base + n + "/traffic/popular/paths", tok)
            out["repos"][n] = {
                "views": v.get("count") or 0, "uniques": v.get("uniques") or 0,
                "clones": c.get("count") or 0, "clone_uniques": c.get("uniques") or 0,
                "referrers": [{"from": x.get("referrer"), "count": x.get("count")} for x in (rf or [])][:5],
                "paths": [{"path": x.get("path"), "count": x.get("count"), "title": x.get("title")} for x in (pp or [])][:5],
            }
        except Exception:
            out["repos"][n] = {}
    return out


def community(rs=None):
    """What OTHER people did: stars, forks and watchers — and who forked what.

    The counts come free with the repo list. The per-fork detail is fetched ONLY
    for repos that actually have forks, so this costs almost nothing while the
    projects are young, and stays correct once they aren't.
    """
    rs = rs or repos()
    tot = {"stars": 0, "forks": 0, "watchers": 0}
    out, detail = [], {}
    for r in rs:
        n = r["name"]
        if n in META:
            continue
        st = r.get("stargazers_count") or 0
        fk = r.get("forks_count") or 0
        wt = r.get("subscribers_count") or r.get("watchers_count") or 0
        tot["stars"] += st
        tot["forks"] += fk
        tot["watchers"] += wt
        if st or fk or wt:
            out.append({"name": n, "stars": st, "forks": fk, "watchers": wt,
                        "html_url": r.get("html_url")})
        if fk:
            url = ("https://api.github.com/repos/%s/%s/forks" % (OWNER, n)
                   + "?" + "per_page=100" + "&" + "sort=newest")
            try:
                detail[n] = [{"who": (f.get("owner") or {}).get("login"),
                              "full_name": f.get("full_name"),
                              "url": f.get("html_url"),
                              "stars": f.get("stargazers_count") or 0,
                              "created": (f.get("created_at") or "")[:10]}
                             for f in (_get(url) or [])]
            except Exception:
                detail[n] = []
    out.sort(key=lambda x: (x["stars"], x["forks"]), reverse=True)

    # issues and pull requests opened by someone OTHER than the owner
    ext = {"issues": 0, "prs": 0, "items": []}
    try:
        for i in _search_open("-author:" + OWNER):
            ext["prs" if i.get("pull_request") else "issues"] += 1
            ext["items"].append({"title": i.get("title") or "",
                                 "repo": (i.get("repository_url") or "").rsplit("/", 1)[-1],
                                 "url": i.get("html_url"),
                                 "who": (i.get("user") or {}).get("login") or ""})
    except Exception as e:
        # A FAILED FETCH IS NOT ZERO. This published `issues: 0, prs: 0` on a search
        # failure, which reads as "nobody has opened anything" when the truth was "we
        # could not look" - the same defect the activity feed had.
        ext["unknown"] = True
        ext["error"] = "%s: %s" % (type(e).__name__, e)
        DEGRADED.append("community: the open issues/PRs search failed (%s) - the external "
                        "counts are UNKNOWN, not zero" % type(e).__name__)

    return {"totals": tot, "repos": out, "forks": detail,
            "forked_repos": sum(1 for v in detail.values() if v), "external": ext}


def dashboard():
    rs = repos()
    prods = products(rs)
    # F-18: a kit is a kit by ROLE, not by name - the owner's definition, decided
    # 2026-10-27. The old name rule is still published beside it as
    # `kits_name_matched`, labelled, because the two numbers are both true and
    # answer different questions (13 vs 18 on the day this was written).
    kits, kits_definition = kit_names(rs)
    kits_name_matched = sorted(r["name"] for r in rs
                               if r["name"].endswith("-kit") and r["name"] not in META)
    rows, conf, cats = [], {}, {}
    for r in prods:
        s = score(r)
        c = category(r["name"])
        rows.append({
            "name": r["name"], "description": r.get("description") or "",
            "pushed_at": r.get("pushed_at"), "homepage": home(r),
            "html_url": r.get("html_url"), "download": "", "category": c,
            "status": "%d/5" % s, "status_tone": "ok" if s >= 4 else ("warn" if s >= 3 else "bad"),
        })
        conf[str(s)] = conf.get(str(s), 0) + 1
        cats[c] = cats.get(c, 0) + 1
    rows.sort(key=lambda x: (x["pushed_at"] or ""), reverse=True)
    total = len(rows)
    avg = round(sum(int(x["status"].split("/")[0]) for x in rows) / total, 1) if total else 0.0

    # activity: pushes per day, over the last 14 days, across every repo
    day_counts = Counter((r.get("pushed_at") or "")[:10] for r in rs if r.get("pushed_at"))
    today = datetime.date.today()
    activity = []
    for i in range(13, -1, -1):
        d = (today - datetime.timedelta(days=i)).isoformat()
        activity.append({"date": d, "count": day_counts.get(d, 0)})

    pushed_today = {}
    for r in rs:
        if (r.get("pushed_at") or "")[:10] == today.isoformat():
            pushed_today[r["name"]] = 1

    autos = automation()
    # CANCELLED IS NOT A FAILURE. The estate has 256 cancelled runs in the inspected window,
    # most of them from `cancel-in-progress: true` on the build callers - superseded pushes,
    # which is the INTENDED behaviour. Counting them made `health` permanently "bad", and a
    # flag that is always bad carries no information: it stops being read. A superseded run
    # tells you nothing about the machinery; a failure does.
    def _conc(a):
        return str(a.get("conclusion", "")).lower()

    bad = [a for a in autos if _conc(a) in ("failure", "timed_out")]
    cancelled = [a for a in autos if _conc(a) == "cancelled"]
    unobservable = [a for a in autos if _conc(a).startswith(("not visible", "not readable", "no runs yet"))]
    plan = plan_block(rs)

    cards = [
        {"title": "Products", "value": str(total), "tone": ""},
        {"title": "Kits", "value": str(len(kits)), "tone": "ok"},
        {"title": "Metadata completeness", "value": "%s/5" % avg, "tone": "ok" if avg >= 4 else "warn"},
    ]
    # "?" when the fleet scan could not be read. A count of zero would be a claim the
    # console cannot make, and a stale eleven is what this card used to print.
    if AUTOMATION_SOURCE == "fleet-scan":
        cards.append({"title": "Automations", "value": str(len(autos)), "tone": "ok"})
    else:
        cards.append({"title": "Automations", "value": "?", "tone": "warn"})
    if plan:
        # "Delivered", not "matched": see plan.built_definition. The card used to print
        # a name match as if it were the plan's progress - "30 / 153" while every idea
        # was delivered and the queue had 0 remaining. It now reads the delivery block
        # built from forge/QUEUE/PLAN.json.
        cards.append({"title": "Ideas delivered / planned",
                      "value": "%s / %s" % (plan.get("delivered"), plan.get("planned")),
                      "tone": "ok" if plan.get("remaining") == 0 else ""})

    return {
        "generated": today.isoformat(),
        "generated_at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "reckoning": "%d products \u00b7 %d kits (%s) \u00b7 avg metadata completeness %s/5 \u00b7 updated automatically."
                     % (total, len(kits), kits_definition, avg),
        # `health` stays a string so the console keeps working; the counts ride alongside it
        # so a reader can see WHY. "9 of 11 green, 3 unobservable" is true and useful;
        # a bare "bad" is neither.
        "health": "bad" if bad else "ok",
        "health_detail": {
            "state": "bad" if bad else "ok",
            "failing": len(bad),
            "cancelled": len(cancelled),
            "unobservable": len(unobservable),
            "total": len(autos),
            "source": AUTOMATION_SOURCE,
            "note": ("cancelled runs are excluded: a superseded push is intended behaviour, "
                     "not a fault. unobservable means the console could not read the history - "
                     "which is NOT the same as 'never ran'. " + AUTOMATION_NOTE),
        },
        "cards": cards,
        "summary": {"products": total, "kits": len(kits),
                    "kits_name_matched": len(kits_name_matched),
                    "kits_definition": kits_definition, "avg": avg,
                    "pushes": sum(a["count"] for a in activity), "byrepo": pushed_today},
        # F-15: this was called "conformance" and read as a quality score. It is five
        # metadata booleans - description, licence, homepage, Pages, not archived - so a
        # repository whose build failed on its latest run still scores 5/5. The name now
        # says what it measures. `conformance` is kept as an alias for one release so the
        # published page keeps working while it is updated, and both keys carry the same
        # histogram - they are the same number, not two.
        "stats": {"metadata_completeness": conf, "conformance": conf, "categories": cats},
        "activity": activity,
        "attention": attention(),
        "controls": controls(),
        "quota": quota(),
        "changes": changes(),
        "automation": autos,
        "automation_source": AUTOMATION_SOURCE,
        "automation_note": AUTOMATION_NOTE,
        "roadmap": roadmap(rs),
        "plan": plan,
        "paused": paused(),
        "leaderboard": leaderboard(rs),
        "community": community(rs),
        "traffic": traffic(rs),
        "repos": rows,
        "links": {"store": "https://drsamonline.github.io/Matneo/",
                  "hub": "https://drsamonline.github.io/",
                  "forge": "https://github.com/%s/forge" % OWNER,
                  "registry": "https://github.com/%s/registry" % OWNER,
                  "knowledge": "https://github.com/%s/knowledge" % OWNER,
                  "actions": "https://github.com/%s?tab=repositories" % OWNER},
    }



# ---- the leaderboard: rank, and MOVEMENT (tools/leaderboard.py) -------------
# A ranking table is static; movement is the useful part, and the console already keeps
# history.json, so it is computable from data we already store. The score is a HEURISTIC
# and is shown only relative to our own repos - never as an absolute.
def leaderboard(rs=None):
    """The ranked rows plus the movement, computed by the shared tool."""
    import importlib.util, pathlib, datetime as _dt
    p = pathlib.Path(__file__).with_name("tools") / "leaderboard.py"
    if not p.exists():
        p = pathlib.Path(__file__).parent / "leaderboard.py"
    try:
        spec = importlib.util.spec_from_file_location("leaderboard", p)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    except Exception as e:
        return {"error": f"leaderboard tool unavailable: {type(e).__name__}"}
    m.NOW = _dt.datetime.now(_dt.timezone.utc)
    rs = rs if rs is not None else repos()
    hist = []
    try:
        if os.path.exists("history.json"):
            h = json.load(open("history.json", encoding="utf-8"))
            hist = h if isinstance(h, list) else (h.get("history") or h.get("snapshots") or [])
    except Exception:
        pass
    # A tool bug must DEGRADE the console, not break it. The first version wrapped only
    # the import, so an int() crash inside build() took the whole refresh down with it.
    try:
        return m.build(rs, hist)
    except Exception as e:
        return {"error": f"leaderboard failed: {type(e).__name__}: {e}"}


# --------------------------------------------------------------------------- #
# WHAT MATNEO SELLS
#
# The store listed every repo as "Free / open-source", so it was SELLING NOTHING
# while looking like a shop - 46 free apps presented as a catalogue. The commercial
# plan is explicit: you sell FORGE (the control plane), and "the apps remain your
# free, open brand". So the catalogue is the LICENCE, and the apps belong to the hub.
#
# The prices are deliberately NOT invented here: the plan sets the tiers and leaves
# the numbers to TERMS.md, so the store says "Paid" and links to the terms.
# --------------------------------------------------------------------------- #
HUB = "https://drsamonline.github.io/"

# There is no checkout yet. Until there is, every Forge licence button opens a
# pre-filled enquiry email instead of pointing at HUB: a button that says "Get
# this product" and lands the visitor on the site's front page reads as broken,
# and the front page is a project index, not a shop. When a payment link exists,
# set ENQUIRE to it and nothing else in this file needs to change.
ENQUIRE = ("mailto:sohilmomin2000@gmail.com"
           "?subject=Forge%20licence%20enquiry"
           "&body=Which%20licence%20are%20you%20after%20(personal%2C%20commercial%2C%20"
           "reseller%2FOEM)%3F%0A%0AWhat%20are%20you%20building%3F%0A")
PRODUCT_PAGE = HUB + "Matneo/product.html?id=%s"

# sourceRepo is deliberately absent: the Forge repo is private, so a "View source"
# button built from it 404s for every visitor. The detail page renders that button
# only when sourceRepo is set, so leaving the key out removes a dead link.
FOR_SALE = [
    # A PRODUCT THAT IS NOT HERE GETS DELETED BY THE NEXT RUN - and the manifest
    # gate is right to allow it, because the gate's contract is "overwrite what we
    # generated", not "merge what you find". The NTET course was added to
    # Matneo's docs/data/products.json by hand on 2026-11-12 (5e20cd4, 8b57a18)
    # and never to this list, so the catalogue has been frozen since: the drift
    # guard refused every store run (correctly - regenerating would have dropped a
    # ₹999 product from the shop) and the store went stale. The catalogue is the
    # module, so the product belongs here, verbatim from the entry the owner wrote.
    {"id": "ntet-homoeopathy-course",
     "title": "NTET 2026 Homoeopathy \u2014 15-Day Course & CBT Simulator", "category": "Education",
     "type": "paid", "price": "\u20b9999",
     "link": "https://drsamonline.github.io/Matneo/ntet/",
     "landingPage": "https://drsamonline.github.io/Matneo/ntet/",
     # Absolute, like the book covers: the card is also rendered on /products/, where a
     # relative path resolves to /products/ntet/… and 404s.
     "image": "https://drsamonline.github.io/Matneo/ntet/assets/blueprint.png",
     "license": "Proprietary (single user, 365 days)",
     "tagline": "Offline course + 400-question CBT simulator for the NCH/NTA teaching test.",
     "description": "15 study days in plain English, a 112-term glossary, 400 questions with rationales, "
                    "a full 100-question paper, four mocks, a sprint, two exam-style sets and a 2026-pattern "
                    "set. One HTML file, works offline, licensed for 365 days from first activation. UPI "
                    "payment, file and PIN sent by email.",
     "tags": ["education", "homoeopathy", "ntet", "exam", "offline", "cbt"],
     "buyLinks": [], "rating": {"avg": 0, "count": 0}, "featured": True},
    {
        "id": "book-open-materia-medica",
        "title": "Open Materia Medica: The classical materia medica, in plain language",
        "category": "Publication \u2014 Ebooks",
        "type": "book",
        "format": "ebook",
        "price": "$3.18",
        "link": "",
        "landingPage": "https://drsamonline.github.io/Matneo/product.html?id=book-open-materia-medica",
        # The cover is HOSTED HERE, not hotlinked. Amazon's CDN refused it in the
  # owner's browser and every card fell back to a generic icon, so the shop
  # looked empty; the file is copied from the retailer by
  # .github/workflows/book-covers.yml and served from our own Pages. The
  # original URL is kept in coverSource, so the copy is traceable.
  "image": "https://drsamonline.github.io/Matneo/images/covers/book-open-materia-medica.jpg",
  "coverSource": "https://m.media-amazon.com/images/I/41ECNIS3B6L._SL500_.jpg",
        "license": "All rights reserved (sold on Amazon)",
        "tagline": "344 classical remedy portraits, each set beside the real pharmacology of its source substance.",
        "description": "A single-volume reference covering 344 homeopathic remedies. Each portrait gives the core picture, the traditional symptoms, the historical origin and the actual pharmacology and toxicology of the source substance, keeping traditional claims visibly separate from unproven clinical evidence. Compiled from six public-domain masters: Boericke, Clarke, Kent, Allen, Nash and Farrington.",
        "features": [
            "Kindle edition \u2014 1,104 pages, 43.7 MB",
            "344 remedies, in plain language",
            "Publisher: MatNeo \u00b7 1st edition",
            "Published 6 November 2026",
            "ASIN B0HQP2K44S",
            "Paperback edition also available ($39.00)",
        ],
        "tags": [
            "book",
            "ebook",
            "kindle",
            "materia medica",
            "homoeopathy",
            "reference",
        ],
        "asin": "B0HQP2K44S",
        "buyLinks": [
            {
                "store": "Amazon (Kindle)",
                "url": "https://www.amazon.com/dp/B0HQP2K44S",
            },
        ],
        "rating": {
            "avg": 0,
            "count": 0,
        },
        "featured": True,
    },
    {
        "id": "book-clinical-governance-manual",
        "title": "Comprehensive Clinical Governance and Hospital Operations Manual",
        "category": "Publication \u2014 Ebooks",
        "type": "book",
        "format": "ebook",
        "price": "$4.00",
        "link": "",
        "landingPage": "https://drsamonline.github.io/Matneo/product.html?id=book-clinical-governance-manual",
        # The cover is HOSTED HERE, not hotlinked. Amazon's CDN refused it in the
  # owner's browser and every card fell back to a generic icon, so the shop
  # looked empty; the file is copied from the retailer by
  # .github/workflows/book-covers.yml and served from our own Pages. The
  # original URL is kept in coverSource, so the copy is traceable.
  "image": "https://drsamonline.github.io/Matneo/images/covers/book-clinical-governance-manual.jpg",
  "coverSource": "https://m.media-amazon.com/images/I/61IVE6sNZ7L._SL500_.jpg",
        "license": "All rights reserved (sold on Amazon)",
        "tagline": "20 essential SOPs, audits and rosters aligned with NABH, NQAS and the Clinical Establishments Act.",
        "description": "A ready-to-use administrative framework for quality managers, hospital administrators and medical directors: 20 templates grouped into compliance and facility management, clinical SOPs and triage, and staffing and rosters. Editable Microsoft Word versions of all 20 documents are included through a link inside the book.",
        "features": [
            "Kindle edition \u2014 120 pages, 781 KB",
            "20 SOP, audit and roster templates",
            "Aligned with NABH, NQAS and the Clinical Establishments Act",
            "Includes editable .docx downloads",
            "Published 17 June 2026 \u00b7 ASIN B0H5SPSFLB",
        ],
        "tags": [
            "book",
            "ebook",
            "kindle",
            "hospital administration",
            "NABH",
            "compliance",
            "SOP",
        ],
        "asin": "B0H5SPSFLB",
        "buyLinks": [
            {
                "store": "Amazon (Kindle)",
                "url": "https://www.amazon.com/dp/B0H5SPSFLB",
            },
        ],
        "rating": {
            "avg": 0,
            "count": 0,
        },
        "featured": True,
    },
    {
        "id": "book-the-unbroken",
        "title": "The Unbroken: poems & aphorisms",
        "category": "Publication \u2014 Ebooks",
        "type": "book",
        "format": "ebook",
        "price": "$2.99",
        "link": "",
        "landingPage": "https://drsamonline.github.io/Matneo/product.html?id=book-the-unbroken",
        # The cover is HOSTED HERE, not hotlinked. Amazon's CDN refused it in the
  # owner's browser and every card fell back to a generic icon, so the shop
  # looked empty; the file is copied from the retailer by
  # .github/workflows/book-covers.yml and served from our own Pages. The
  # original URL is kept in coverSource, so the copy is traceable.
  "image": "https://drsamonline.github.io/Matneo/images/covers/book-the-unbroken.jpg",
  "coverSource": "https://m.media-amazon.com/images/I/41-HC1uM1oL._SL500_.jpg",
        "license": "All rights reserved (sold on Amazon)",
        "tagline": "Short, hard poems and aphorisms on refusing to disappear.",
        "description": "Some run to a page, most to a line. The poet at his most direct: poems and aphorisms about refusal, endurance and staying visible.",
        "features": [
            "Kindle edition \u2014 49 pages, 133 KB",
            "Poetry and aphorisms",
            "Published 14 October 2026",
            "ASIN B0HN1HTJ48",
        ],
        "tags": [
            "book",
            "ebook",
            "kindle",
            "poetry",
            "aphorisms",
        ],
        "asin": "B0HN1HTJ48",
        "buyLinks": [
            {
                "store": "Amazon (Kindle)",
                "url": "https://www.amazon.com/dp/B0HN1HTJ48",
            },
        ],
        "rating": {
            "avg": 0,
            "count": 0,
        },
        "featured": False,
    },
    {
        "id": "book-whispers-in-the-rain",
        "title": "Whispers in the Rain: love poems",
        "category": "Publication \u2014 Ebooks",
        "type": "book",
        "format": "ebook",
        "price": "$2.99",
        "link": "",
        "landingPage": "https://drsamonline.github.io/Matneo/product.html?id=book-whispers-in-the-rain",
        # The cover is HOSTED HERE, not hotlinked. Amazon's CDN refused it in the
  # owner's browser and every card fell back to a generic icon, so the shop
  # looked empty; the file is copied from the retailer by
  # .github/workflows/book-covers.yml and served from our own Pages. The
  # original URL is kept in coverSource, so the copy is traceable.
  "image": "https://drsamonline.github.io/Matneo/images/covers/book-whispers-in-the-rain.jpg",
  "coverSource": "https://m.media-amazon.com/images/I/41+70-4bCtL._SL500_.jpg",
        "license": "All rights reserved (sold on Amazon)",
        "tagline": "Love poems of nearness and distance.",
        "description": "The first sight of someone, the rain that arrives with them, and the long echo after they are gone.",
        "features": [
            "Kindle edition \u2014 25 pages, 81 KB",
            "Love poems",
            "Published 14 October 2026",
            "ASIN B0HN1WGHLX",
        ],
        "tags": [
            "book",
            "ebook",
            "kindle",
            "poetry",
            "love poems",
        ],
        "asin": "B0HN1WGHLX",
        "buyLinks": [
            {
                "store": "Amazon (Kindle)",
                "url": "https://www.amazon.com/dp/B0HN1WGHLX",
            },
        ],
        "rating": {
            "avg": 0,
            "count": 0,
        },
        "featured": False,
    },
    {
        "id": "book-9-shorts",
        "title": "9 Shorts",
        "category": "Publication \u2014 Ebooks",
        "type": "book",
        "format": "ebook",
        "price": "$0.99",
        "link": "",
        "landingPage": "https://drsamonline.github.io/Matneo/product.html?id=book-9-shorts",
        # The cover is HOSTED HERE, not hotlinked. Amazon's CDN refused it in the
  # owner's browser and every card fell back to a generic icon, so the shop
  # looked empty; the file is copied from the retailer by
  # .github/workflows/book-covers.yml and served from our own Pages. The
  # original URL is kept in coverSource, so the copy is traceable.
  "image": "https://drsamonline.github.io/Matneo/images/covers/book-9-shorts.jpg",
  "coverSource": "https://m.media-amazon.com/images/I/713TwN8pOSL._SL500_.jpg",
        "license": "All rights reserved (sold on Amazon)",
        "tagline": "Nine short stories, nine experiences, nine lessons.",
        "description": "Nine short stories, nine experiences, nine lessons \u2014 the author's first collection, in Amazon's Print Replica format.",
        "features": [
            "Kindle edition (Print Replica) \u2014 518 KB",
            "Nine short stories",
            "Published 19 March 2021",
            "ASIN B08ZL5P6MN",
        ],
        "tags": [
            "book",
            "ebook",
            "kindle",
            "short stories",
        ],
        "asin": "B08ZL5P6MN",
        "buyLinks": [
            {
                "store": "Amazon (Kindle)",
                "url": "https://www.amazon.com/dp/B08ZL5P6MN",
            },
        ],
        "rating": {
            "avg": 0,
            "count": 0,
        },
        "featured": False,
    },
    {
        "id": "book-open-materia-medica-paperback",
        "title": "Open Materia Medica \u2014 Paperback",
        "category": "Publication \u2014 Paperbacks",
        "type": "book",
        "format": "paperback",
        "price": "$39.00",
        "link": "",
        "landingPage": "https://drsamonline.github.io/Matneo/product.html?id=book-open-materia-medica-paperback",
        # The cover is HOSTED HERE, not hotlinked. Amazon's CDN refused it in the
  # owner's browser and every card fell back to a generic icon, so the shop
  # looked empty; the file is copied from the retailer by
  # .github/workflows/book-covers.yml and served from our own Pages. The
  # original URL is kept in coverSource, so the copy is traceable.
  "image": "https://drsamonline.github.io/Matneo/images/covers/book-open-materia-medica-paperback.jpg",
  "coverSource": "https://m.media-amazon.com/images/I/41zuzYU9jnL._SL500_.jpg",
        "license": "All rights reserved (sold on Amazon)",
        "tagline": "The print edition \u2014 750 pages, 344 classical remedy portraits in plain language.",
        "description": "The physical edition of Open Materia Medica: a single-volume reference covering 344 homeopathic remedies, each portrait giving the core picture, the traditional symptoms, the historical origin and the actual pharmacology and toxicology of the source substance, with traditional claims kept visibly separate from unproven clinical evidence. Compiled from six public-domain masters: Boericke, Clarke, Kent, Allen, Nash and Farrington.",
        "features": [
            "Paperback \u2014 750 pages",
            "ISBN 979-8140354640",
            "Published 10 November 2026",
            "6 \u00d7 1.69 \u00d7 9 in \u00b7 2.7 lb",
            "Also available as a Kindle edition ($3.18)",
        ],
        "tags": [
            "book",
            "paperback",
            "print",
            "materia medica",
            "homoeopathy",
            "reference",
        ],
        "asin": "B0HRJTCD79",
        "buyLinks": [
            {
                "store": "Amazon (Paperback)",
                "url": "https://www.amazon.com/dp/B0HRJTCD79",
            },
        ],
        "rating": {
            "avg": 0,
            "count": 0,
        },
        "featured": True,
    },
    {"id": "forge-personal", "title": "Forge — Personal licence", "category": "Licence",
     "type": "licence", "price": "Free", "link": ENQUIRE, "landingPage": PRODUCT_PAGE % "forge-personal",
     "image": "", "license": "Proprietary (EULA)",
     "tagline": "Use Forge on your own non-commercial repos.",
     "description": "Run the whole system — the workflows, the kits, the queue, the console — "
                    "on your own non-commercial repositories. Attribution required; no resale.",
     "tags": ["licence", "personal"], "buyLinks": [], "rating": {"avg": 0, "count": 0}, "featured": True},
    {"id": "forge-commercial", "title": "Forge — Commercial licence", "category": "Licence",
     "type": "licence", "price": "Paid", "link": ENQUIRE, "landingPage": PRODUCT_PAGE % "forge-commercial",
     "image": "", "license": "Proprietary (EULA)",
     "tagline": "Use Forge in commercial work, for one entity.",
     "description": "For companies, freelancers and client work: use Forge in commercial projects "
                    "for one entity. Terms and pricing are in TERMS.md.",
     "tags": ["licence", "commercial"], "buyLinks": [], "rating": {"avg": 0, "count": 0}, "featured": True},
    {"id": "forge-reseller", "title": "Forge — Reseller / OEM licence", "category": "Licence",
     "type": "licence", "price": "Paid", "link": ENQUIRE, "landingPage": PRODUCT_PAGE % "forge-reseller",
     "image": "", "license": "Proprietary (EULA)",
     "tagline": "Bundle Forge into your own product.",
     "description": "Embed Forge in something you ship and resell. A higher tier, with terms and "
                    "pricing in TERMS.md.",
     "tags": ["licence", "oem"], "buyLinks": [], "rating": {"avg": 0, "count": 0}, "featured": False},
]


def store():
    """The catalogue: WHAT IS FOR SALE.

    It used to be every repo, each hard-coded "Free / open-source" - a shop selling
    nothing, with 46 free apps presented as products. The apps are free and they
    belong to the hub; this catalogue is the licence.
    """
    cat = [dict(x) for x in FOR_SALE]
    ids = [p["id"] for p in cat]
    assert len(ids) == len(set(ids)), "duplicate id in catalogue"
    cat.sort(key=lambda p: (not p.get("featured"), p["title"].lower()))
    return cat

def posts():
    """The product blog: posts about WHAT MATNEO SELLS.

    It used to emit one post per repo - 24 free-app announcements, which is a
    changelog of free things, not a product blog. Matneo carries no free-repo
    posts: those listings belong to the hub. Every post here is about something
    the shop actually offers.
    """
    out = []
    for p in store():
        out.append({
            "title": p["title"],
            "repo": p["id"],
            "category": "For sale" if p["price"] != "Free" else "Licence",
            "date": datetime.date.today().isoformat(),
            "summary": p.get("description") or p.get("tagline") or "",
            "url": p.get("landingPage") or p.get("link") or HUB,
            "source": p.get("sourceRepo") or "",
            "image": p.get("image") or "",
            "kind": "product",
            "price": p.get("price") or "",
        })
    out.sort(key=lambda p: (p["price"] == "Free", p["title"]))
    return {"generated": datetime.date.today().isoformat(), "posts": out}

def plan_status(path):
    """Rewrite the plan's FORGE:STATUS block from live data (kits included)."""
    rs = repos()
    prods = products(rs)
    kits = kit_list()
    newest = sorted(prods, key=lambda r: r.get("pushed_at") or "", reverse=True)[:5]
    L = []
    L.append("_Auto-generated %s by `drsoam.py plan`._" % datetime.date.today().isoformat())
    L.append("")
    L.append("- **Repos live:** %d (products %d, kits %d, meta %d)"
             % (len(rs), len(prods), len(kits), len(rs) - len(prods) - len(kits)))
    L.append("- **Kits live (%d):** %s" % (len(kits), ", ".join("`%s`" % k.get("id") for k in kits)))
    L.append("- **Most recently updated products:**")
    for r in newest:
        L.append("  - `%s` — %s" % (r["name"], (r.get("description") or "").strip()[:80]))
    L.append("- **Store / console / registry:** refreshed by the same scheduled pass (and by their")
    L.append("  own GitHub Actions), so this plan and the live surfaces never drift.")
    block = "<!-- FORGE:STATUS:START -->\n" + "\n".join(L) + "\n<!-- FORGE:STATUS:END -->"
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if "<!-- FORGE:STATUS:START -->" in text and "<!-- FORGE:STATUS:END -->" in text:
        text = re.sub(r"<!-- FORGE:STATUS:START -->.*?<!-- FORGE:STATUS:END -->", block, text, flags=re.S)
    else:
        text = text.rstrip() + "\n\n" + block + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print("plan status updated")


# ---- automation status (what self-updates, and when it last ran) -----------
#
# WAS: a hand-written list of eleven. It had drifted from its own text - it called
# heartbeat "daily 06:00" when it runs Mon/Wed/Fri 06:45, Matneo's blog and this
# dashboard "daily" when both run weekly - and it named 11 of the fleet's 33
# scheduled workflows, omitting forge's seventeen entirely. A count of a hand-kept
# list is a count of the list, not of the estate, and it says "11" with the same
# confidence as a measurement.
#
# The control panel already fetches every workflow in every repository and records
# its cron triggers (control-panel/tools/scan.py, published daily). This reads that
# scan instead of keeping a second copy of the answer: one API call, no Pages
# dependency, and it works for private repositories with the same token. When the
# scan cannot be read the console says the number is unknown - it does not fall back
# to eleven and hope.
INVENTORY_URL = "https://api.github.com/repos/%s/control-panel/contents/docs/inventory.json"

AUTOMATION_SOURCE = "unknown"     # "fleet-scan" once fleet_schedules() has answered
AUTOMATION_NOTE = ""

# Cosmetic only - a friendlier "what updates" than the workflow's own name. Nothing
# is counted from this table, so the worst it can do is read slightly stale.
WHAT = {
    ("drsamonline.github.io", "refresh-hub.yml"): "the project hub",
    ("drsamonline", "update-profile.yml"): "the profile README",
    ("dashboard", "refresh.yml"): "this dashboard",
    ("drsamonline", "metrics.yml"): "the metric cards",
    ("Matneo", "blog.yml"): "the blog",
    ("Matneo", "store.yml"): "the store",
    ("knowledge", "refresh.yml"): "the plan",
    ("registry", "refresh.yml"): "the registry",
    ("app-builder", "kit-tests.yml"): "every kit's tests",
    ("skills", "refresh.yml"): "the skills catalogue",
    ("forge", "heartbeat.yml"): "the control plane",
    ("control-panel", "scan.yml"): "the fleet inventory",
    ("audit", "health.yml"): "the fleet health report",
    ("audit", "licence-check.yml"): "the licence badges",
    ("dumps", "backup-all.yml"): "the weekly backup",
}

_DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def cron_text(cron):
    """A cron line in words, or the cron line itself when it is not a shape we know.

    An unrecognised expression is printed verbatim on purpose: a wrong gloss is
    worse than a raw one, and a raw one the reader can check.
    """
    f = (cron or "").split()
    if len(f) != 5:
        return cron or ""
    minute, hour, dom, mon, dow = f
    if not (minute.isdigit() and hour.isdigit()):
        return cron
    at = "%02d:%02d UTC" % (int(hour), int(minute))
    if dom == "*" and mon == "*" and dow == "*":
        return "daily " + at
    if dom == "*" and mon == "*" and dow != "*":
        days = [_DAYS[int(x) % 7] for x in dow.split(",") if x.isdigit()]
        if len(days) == 7:
            return "daily " + at
        if days:
            return "weekly (%s) %s" % (", ".join(days), at)
        return cron
    if dow == "*" and mon == "*" and dom.isdigit():
        return "monthly (day %s) %s" % (dom, at)
    if dow == "*" and mon == "*":
        return "monthly (days %s) %s" % (dom, at)
    return cron


def _get_file(url):
    """A JSON file from the contents API, whatever its size.

    The contents API inlines a file in the JSON envelope only up to 1 MB. Past that
    it answers with the envelope and NONE of the file:

        {"name": "inventory.json", "size": 1129493,
         "content": "", "encoding": "none", "download_url": "..."}

    Decoded that is an empty string, so `json.loads` raised, and the console
    reported the estate's whole schedule as UNKNOWN on a file that was right there
    and readable. The size was never a permission problem; it was a transport one.

    So: inline when it is inline, and otherwise ask for the same file's raw bytes
    (Accept: application/vnd.github.raw keeps the token, so a private file works
    too), falling back to the envelope's download_url. Memoised under the raw key so
    a run fetches it once.
    """
    blob = _get(url)
    enc = (blob.get("encoding") or "").lower() if isinstance(blob, dict) else ""
    if enc != "none" and isinstance(blob, dict) and blob.get("content"):
        return json.loads(base64.b64decode("".join(blob["content"].split())).decode("utf-8"))

    key = url + "#raw"
    if key in _CACHE:
        return _CACHE[key]
    candidates = [url]
    dl = blob.get("download_url") if isinstance(blob, dict) else None
    if dl and dl != url:
        candidates.append(dl)
    last = None
    for u in candidates:
        req = urllib.request.Request(u, headers={"Accept": "application/vnd.github.raw",
                                                 "User-Agent": "drsoam"})
        tok = _token()
        if tok:
            req.add_header("Authorization", "Bearer " + tok)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.load(r)
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, e)
            continue
        _CACHE[key] = data
        return data
    FAILED[key] = last or "the file was not inlined and no raw form answered"
    raise FetchError(FAILED[key])


def fleet_schedules():
    """Every workflow in the fleet that carries a schedule, from the control panel.

    Returns a list, or None when the scan cannot be read. None is a different answer
    from "there are none", and the caller publishes it as such.
    """
    global AUTOMATION_SOURCE, AUTOMATION_NOTE
    url = INVENTORY_URL % OWNER
    try:
        inv = _get_file(url)
    except Exception as e:
        AUTOMATION_NOTE = ("The control panel's fleet inventory could not be read (%s), so "
                           "the scheduled-workflow list is UNKNOWN this run - not empty." % e)
        DEGRADED.append({"what": "scheduled workflows", "why": AUTOMATION_NOTE})
        return None
    out = []
    for r in inv.get("repos") or []:
        repo = r.get("repo")
        if not repo:
            continue
        for w in r.get("workflows") or []:
            crons = (w.get("triggers") or {}).get("crons") or []
            if not crons:
                continue
            f = w.get("file") or ""
            out.append({
                "repo": repo,
                "file": f,
                "name": w.get("name") or f,
                "what": WHAT.get((repo, f)) or (w.get("name") or f),
                "crons": crons,
                "schedule": ", ".join(cron_text(c) for c in crons),
            })
    if not out:
        AUTOMATION_NOTE = ("The control panel's inventory parsed but lists no scheduled "
                           "workflow, which contradicts the estate's own record - the list "
                           "is unknown, not empty.")
        DEGRADED.append({"what": "scheduled workflows", "why": AUTOMATION_NOTE})
        return None
    out.sort(key=lambda a: (a["repo"].lower(), a["file"]))
    AUTOMATION_SOURCE = "fleet-scan"
    AUTOMATION_NOTE = ("%d scheduled workflows in %d repositories, read from the control "
                       "panel's fleet scan." % (len(out), len({a["repo"] for a in out})))
    return out


def automation():
    """For each self-updating workflow: its schedule and its most recent run.

    Batched: ONE /actions/runs call per repo, then match each workflow by file (and
    by name as a fallback) - instead of one call per workflow.
    """
    autos = fleet_schedules()
    if autos is None:
        return []

    repos_needed = sorted({a["repo"] for a in autos})
    latest = {}
    unreadable = set()
    for repo in repos_needed:
        if repo in ("registry", "forge", "knowledge") and SCOPE != "all":
            continue  # private: this token cannot read their runs
        try:
            d = _get("https://api.github.com/repos/%s/%s/actions/runs" % (OWNER, repo)
                     + "?per_page=100")
            for w in d.get("workflow_runs") or []:
                base = (w.get("path") or "").rsplit("/", 1)[-1]
                # The run's `path` is the workflow FILE, which is what the scan records.
                # Name is the fallback: a workflow without a `name:` is published by
                # GitHub under its path, and the two would then never match.
                for key in ((repo, base), (repo, (w.get("name") or "").strip())):
                    latest.setdefault(key, w)
        except Exception:
            # NOT "no runs yet" - we simply could not look. Saying "never ran"
            # about a workflow that runs daily is the same lie of omission the
            # console already had to correct once.
            unreadable.add(repo)
    out = []
    for a in autos:
        rec = dict(a)
        rec["repo_url"] = "https://github.com/%s/%s" % (OWNER, a["repo"])
        rec["url"] = "%s/actions/workflows/%s" % (rec["repo_url"], a["file"])
        rec["last_run"] = None
        rec["conclusion"] = "no runs yet"
        if a["repo"] in ("registry", "forge", "knowledge") and SCOPE != "all":
            # NOT "never ran". The workflow runs; the console simply cannot see it,
            # because its token reads public repos only. Saying "never" is a lie of
            # omission - the owner read it as a broken schedule.
            rec["conclusion"] = "not visible (private repo)"
            rec["note"] = ("This repository is private, so the console cannot read its run "
                           "history. That is NOT the same as 'never ran' - open the link to see it.")
        elif a["repo"] in unreadable:
            rec["conclusion"] = "not readable (fetch failed)"
            rec["note"] = ("The runs API refused this repository on the last refresh, so this "
                           "is UNKNOWN - not 'never ran'. It lights up again when the fetch does.")
        else:
            w = latest.get((a["repo"], a["file"])) or latest.get((a["repo"], a["name"]))
            if w:
                rec["last_run"] = w.get("updated_at") or w.get("created_at")
                rec["conclusion"] = w.get("conclusion") or w.get("status") or "?"
                rec["url"] = w.get("html_url") or rec["url"]
        out.append(rec)
    return out


def esc_xml(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def rss(items):
    """A tiny RSS feed of the recent-activity list (subscribable)."""
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0"><channel>',
           '<title>drsamonline — what changed</title>',
           '<link>https://drsamonline.github.io/dashboard/play/</link>',
           '<description>Recent pushes, pull requests and releases across drsamonline.</description>',
           '<lastBuildDate>' + now + '</lastBuildDate>']
    for c in items or []:
        title = "%s — %s" % (c.get("repo", ""), c.get("text") or c.get("type", ""))
        out.append("<item><title>%s</title><description>%s</description><guid>%s</guid><pubDate>%s</pubDate></item>"
                   % (esc_xml(title), esc_xml(c.get("text", "")),
                      esc_xml(c.get("repo", "") + "-" + str(c.get("when", ""))), esc_xml(c.get("when") or now)))
    out.append("</channel></rss>")
    return "\n".join(out) + "\n"


# ---- manifest gate: refuse to overwrite a file a human changed ---------------
def _find_manifest_tool() -> Path:
    """Known locations, in order. Raise if neither exists — never silently skip.

    A missing tool is a deployment error and must be a red run, not a quiet no-op:
    silently returning False here would stop every generator in the estate from
    writing anything, and would look like a broken product rather than a broken
    deployment.
    """
    here = Path(__file__).resolve().parent
    candidates = [here / "manifest.py", here / "tools" / "manifest.py"]
    for c in candidates:
        if c.exists():
            return c
    raise SystemExit(
        "manifest.py not found. Expected one of: "
        + ", ".join(str(c) for c in candidates)
        + ". This is a deployment error — the tool must be present beside the generator.")


def _manifest_check(paths: list) -> bool:
    """True = safe to write every path. False = refuse the whole batch.

    Exit 0 (clean, new) -> safe. 3 (drift) -> refuse. 4 (protected, locked) ->
    refuse. Anything else -> refuse, treating it as broken. A gate that fails open
    on the one case it exists for is not a gate.
    """
    tool = _find_manifest_tool()
    try:
        r = subprocess.run([sys.executable, str(tool), "check", *paths],
                           capture_output=True, text=True, timeout=30)
    except Exception as e:
        print(f"::warning::manifest check crashed ({e}) — refusing write", file=sys.stderr)
        return False
    if r.returncode not in (0, 3, 4):
        print(f"::warning::manifest check exited {r.returncode} — refusing write",
              file=sys.stderr)
        return False
    if r.returncode == 0:
        return True
    repo_locked_seen = False
    for line in r.stdout.splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("status") in {"clean", "new"}:
            continue
        if e.get("scope") == "repo":
            if not repo_locked_seen:
                print("::warning::skip all: repository is locked (repo-level)", file=sys.stderr)
                repo_locked_seen = True
        else:
            print(f"::warning::skip {e['path']}: {e['status']} "
                  f"(class={e.get('class')}, "
                  f"manifest={str(e.get('manifest_sha'))[:12]}, "
                  f"committed={str(e.get('committed_sha'))[:12]}, "
                  f"worktree={str(e.get('worktree_sha'))[:12]})", file=sys.stderr)
    return False


def _manifest_record(paths, producer, cls="generated"):
    """Record AFTER the write lands. A record failure is a warning, not a rollback."""
    try:
        tool = _find_manifest_tool()
    except SystemExit:
        return
    try:
        subprocess.run([sys.executable, str(tool), "record", *paths,
                        "--producer", producer, "--class", cls],
                       capture_output=True, text=True, timeout=30)
    except Exception as e:
        print(f"::warning::manifest record failed ({e}) — next run will see drift",
              file=sys.stderr)


def _producer(tool: str) -> str:
    try:
        sha = subprocess.run(["git", "hash-object", "--", __file__],
                             capture_output=True, text=True, check=True).stdout.strip()[:7]
    except Exception:
        sha = "unknown"
    return f"{tool}@{sha}"
# ---- end manifest gate ------------------------------------------------------


def write(path, obj, gated=False):
    """Write a published artifact atomically.

    `open(path, "w")` truncates first and writes second, so a run killed in between
    left an empty or half-written file where valid JSON used to be - and the workflow
    then committed it. This writes a sibling temp file and renames it over the target,
    which is atomic on the same filesystem: a reader sees the old file or the new one,
    never a fragment.
    """
    if not gated and not _manifest_check([path]):
        return False
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            if isinstance(obj, str):
                f.write(obj)
            else:
                json.dump(obj, f, indent=2, ensure_ascii=False)
                f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    # OUTSIDE the try: a record failure must not undo a successful write.
    _manifest_record([path], _producer("drsoam"), cls="generated")
    print("wrote", path)
    return True


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def publish_dashboard(data):
    """Write the dashboard outputs; return the list of things that could NOT be
    written truthfully (empty when everything was).

    The rule this exists for: a feed built on a FAILED fetch is not an empty
    feed. When the activity fetch fails, the feed already published is kept
    byte-for-byte, and the caller is told - so the run is visibly degraded
    instead of quietly publishing "nothing happened" over the real history.
    """
    degraded = []
    changes = data.get("changes")
    fetched = changes is not None   # did we actually LOOK this run?
    if changes is None:
        prev = _read_json("changes.json")
        if (isinstance(prev, dict) and isinstance(prev.get("changes"), list)
                and os.path.exists("feed.xml")):
            data["changes"] = prev["changes"]
            degraded.append("activity feed: the fetch failed, so the published feed was kept as it was")
        else:
            degraded.append("activity feed: the fetch failed and there is no published feed to keep")

    # ONE check for every path this run will write, taken BEFORE the first write.
    # history.json is written by update_history() below, outside the artifact, so
    # checking only the artifact would let a protected history.json be skipped while
    # data.json - which carries data["history"] - was still written. All-or-nothing
    # has to mean every file the run touches, not just the index's siblings.
    will_write = ["history.json", "forks.json", "community.json", "traffic.json",
                  "data.json"]
    if fetched:
        will_write += ["changes.json", "feed.xml"]
    if not _manifest_check(will_write):
        degraded.append("manifest: the dashboard artifact needs a human decision - "
                        "nothing was written this run")
        return degraded

    snap = {"date": data["generated"], "products": data["summary"]["products"],
            "kits": data["summary"]["kits"], "avg": data["summary"]["avg"],
            "pushes": data["summary"]["pushes"], "byrepo": data["summary"]["byrepo"],
            "stars": data["community"]["totals"]["stars"], "forks": data["community"]["totals"]["forks"],
            "watchers": data["community"]["totals"]["watchers"]}
    hist = update_history(snap)
    data["history"] = hist
    for row in data["repos"]:
        row["spark"] = [h.get("byrepo", {}).get(row["name"], 0) for h in hist]
    data["degraded"] = list(degraded) + [d for d in DEGRADED if d not in degraded]
    # data.json is the index: it names forks.json, community.json, traffic.json,
    # changes.json and feed.xml, so it is written LAST. Writing it first meant a run
    # killed between the writes left an index pointing at files that had not been
    # updated - the page would render last run's numbers under this run's date.
    artifact = [
        ("forks.json", {"generated": data["generated"], "forks": data["community"]["forks"]}),
        ("community.json", {"generated": data["generated"], **data["community"]}),
        ("traffic.json", {"generated": data["generated"], **data["traffic"]}),
    ]
    if fetched:
        artifact.append(("changes.json", {"generated": data["generated"], "changes": data["changes"]}))
        artifact.append(("feed.xml", rss(data["changes"])))
    artifact.append(("data.json", data))          # the index, always last
    # already checked at the top of this function, before any write
    for _p, _o in artifact:
        write(_p, _o, gated=True)
    return degraded


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("dashboard", "store", "posts", "plan"):
        print("usage: drsoam.py <dashboard|store|posts|plan>", file=sys.stderr)
        sys.exit(2)
    mode = sys.argv[1]
    if mode == "dashboard":
        data = dashboard()
        degraded = publish_dashboard(data)
        if degraded:
            for d in degraded:
                print("::warning::" + d)
            print("DEGRADED - nothing was invented; the published feed was left as it was",
                  file=sys.stderr)
            sys.exit(3)
    elif mode == "store":
        data = store()
        write("docs/data/products.json", data)
        write("data/products.json", data)
    elif mode == "posts":
        write("docs/data/posts.json", posts())
    elif mode == "plan":
        plan_status("docs/drsamonline_system_plan.md")


if __name__ == "__main__":
    main()
