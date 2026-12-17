# Service Offering and Ranking Rework Implementation Plan (#34)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Offer services playability-first, then by the user's single ordered `services` list; stop offering stale automatic links; remove `service_rank`.

**Architecture:** One pure function in `resolver.py` (`rank_services`) decides which services are offered for a film and in what order. `build_plans` (film detail) and `Hub.search` (search badge) both call it, so they cannot disagree. `service_rank` is deleted end to end; `load_config` rejects configs that still carry it.

**Tech Stack:** Python 3, FastAPI, SQLite, pytest, `uv`.

**Spec:** GitHub issue #34 (decisions dated 2026-12-17); `docs/superpowers/specs/2026-12-16-tvhub-design.md` §4, §11.

## Global Constraints

- **Two classes** (user decision, 2026-12-17): sort key is `(0 if the service has a usable link else 1, position in services, service_id)`. Anything that plays directly comes before open-only, and within each class the `services` list decides. Manual vs confirmed vs unconfirmed only chooses *which link* a service uses (`best_link`). It never reorders services: an unconfirmed Crave link beats a confirmed Prime link when Crave is higher in the list.
- An **auto** link counts only when the service is in the current `offered` set. Otherwise it is ignored, and if the service is still offered it drops to open-only. **Manual** links always count, even with no JustWatch offer.
- Cost (free/ads vs paid) plays no part in ordering.
- `service_rank` is removed, not aliased. A config containing `[service_rank]` fails to load with a message naming the fix.
- Out of scope: search fallback inside open-only apps (#12).
- Run tests with `uv run pytest <file> -q`.

---

## File map

| File | Change |
|---|---|
| `src/tvhub/resolver.py` | Add `rank_services`; rewrite `build_plans` on top of it; delete `service_sort_key` and the `ranks` parameter |
| `src/tvhub/library.py` | Add `links_by_tmdb` |
| `src/tvhub/core.py` | Drop `service_rank`; `search` uses `rank_services` with stored links |
| `src/tvhub/config.py` | Drop `service_rank`; reject it on load |
| `src/tvhub/cli/common.py` | Stop passing `service_rank` |
| `config.example.toml` | Remove the `[service_rank]` block; document "position = preference" |
| `tests/test_resolver.py`, `tests/test_core.py`, `tests/test_api.py`, `tests/test_config.py`, `tests/test_library.py` | Tests per decision; delete rank tests |

---

### Task 1: `rank_services` and playability-first `build_plans`

**Files:**
- Modify: `src/tvhub/resolver.py` (the `_tier` … `build_plans` block, roughly lines 197–250)
- Test: `tests/test_resolver.py`

**Interfaces:**
- Produces:
  ```python
  def rank_services(
      order: Sequence[str], links: list[Link], offered: set[str]
  ) -> list[tuple[str, Link | None]]
  def build_plans(services: list[ServiceState], links: list[Link], offered: set[str]) -> list[Plan]
  ```
  `rank_services` returns `(service_id, best usable link or None)`, best first. Only service ids in `order` are considered. `service_sort_key` is removed.

- [ ] **Step 1: Write the failing tests**

In `tests/test_resolver.py`, delete `test_service_rank_beats_playability_tier_and_config_order` and add:

```python
from tvhub.resolver import rank_services


def test_open_only_top_service_loses_to_lower_deep_link() -> None:
    services = [svc("crave", 0, "1"), svc("tubi", 1, "41468")]
    links = [Link("tubi", "675222", "movie", "auto", False)]
    plans = build_plans(services, links, offered={"crave", "tubi"})
    assert [(p.service_id, p.kind) for p in plans] == [("tubi", "deep_link"), ("crave", "open")]


def test_stale_auto_link_is_not_offered() -> None:
    # JustWatch no longer lists Tubi for this film; the stored auto link must not be offered.
    links = [Link("tubi", "675222", "movie", "auto", True)]
    assert build_plans([svc("tubi", 0, "41468")], links, offered=set()) == []


def test_stored_auto_link_kept_while_service_still_offered() -> None:
    links = [Link("tubi", "675222", "movie", "auto", False)]
    plans = build_plans([svc("tubi", 0, "41468")], links, offered={"tubi"})
    assert [(p.service_id, p.kind) for p in plans] == [("tubi", "deep_link")]


def test_manual_link_offered_without_justwatch_offer() -> None:
    links = [Link("crave", "61743", "movie", "manual", False)]
    plans = build_plans([svc("tubi", 0, "41468"), svc("crave", 1, "1")], links, offered=set())
    assert [(p.service_id, p.kind, p.link_source) for p in plans] == [("crave", "deep_link", "manual")]


def test_stale_auto_link_does_not_shadow_manual_link() -> None:
    links = [Link("crave", "1", "movie", "auto", True), Link("crave", "2", "movie", "manual", False)]
    assert rank_services(["crave"], links, offered=set()) == [("crave", links[1])]


def test_rank_services_direct_class_then_list_order() -> None:
    links = [
        Link("prime", "p", "movie", "auto", False),       # unconfirmed
        Link("tubi", "t", "movie", "auto", True),         # confirmed
        Link("plex", "x", "movie", "manual", False),      # pasted
    ]
    order = ["crave", "prime", "tubi", "plex", "shudder"]
    offered = {"crave", "prime", "tubi", "shudder"}
    # Link kind does not reorder services: direct ones in list order, then open-only in list order.
    assert [s for s, _ in rank_services(order, links, offered)] == ["prime", "tubi", "plex", "crave", "shudder"]


def test_unconfirmed_higher_service_beats_confirmed_lower_service() -> None:
    services = [svc("crave", 0, "1"), svc("prime", 1, "13")]
    links = [Link("crave", "c", "movie", "auto", False), Link("prime", PRIME_GTI, "movie", "auto", True)]
    assert [p.service_id for p in build_plans(services, links, {"crave", "prime"})] == ["crave", "prime"]


def test_rank_services_ignores_services_not_in_order() -> None:
    links = [Link("netflix", "n", "movie", "manual", False)]
    assert rank_services(["tubi"], links, offered={"netflix", "tubi"}) == [("tubi", None)]
```

Keep `test_deep_link_plans_come_before_open_plans` unchanged. **Delete** `test_build_plans_orders_by_tier_then_priority`: it pins verified-beats-list-order, which the two-class decision reverses, and `test_unconfirmed_higher_service_beats_confirmed_lower_service` replaces it. Keep `test_best_link_prefers_manual_then_verified`, because link choice within a service is unchanged.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_resolver.py -q`
Expected: FAIL. `rank_services` can't be imported, and `test_stale_auto_link_is_not_offered` returns a plan.

- [ ] **Step 3: Implement**

Replace everything from `OPEN_TIER = 3` through the end of `build_plans` in `src/tvhub/resolver.py` with the code below. Leave `_tier` and `best_link` as they are. `rank_services` filters out stale auto links before calling `best_link`, so a stale auto link can't hide a manual link. Remove the now-unused `Mapping` import if nothing else uses it. Add `Sequence` to the `collections.abc` import.

```python
def _usable(link: Link, offered: set[str]) -> bool:
    """Manual links always count; an auto link only while JustWatch still lists its service."""
    return link.source == "manual" or link.service_id in offered


def rank_services(order: Sequence[str], links: list[Link], offered: set[str]) -> list[tuple[str, Link | None]]:
    """Services to offer for one film: those that play directly, then open-only, each in `order`."""
    usable = [l for l in links if _usable(l, offered)]
    direct: list[tuple[str, Link | None]] = []
    open_only: list[tuple[str, Link | None]] = []
    for service_id in order:
        link = best_link(usable, service_id)
        if link is not None:
            direct.append((service_id, link))
        elif service_id in offered:
            open_only.append((service_id, None))
    return direct + open_only


def build_plans(services: list[ServiceState], links: list[Link], offered: set[str]) -> list[Plan]:
    playable = {s.id: s for s in services if s.subscribed and s.channel_id is not None}
    order = sorted(playable, key=lambda sid: playable[sid].priority)
    return [_plan(playable[sid], link) for sid, link in rank_services(order, links, offered)]
```

Leave `plan_for` alone. Playback uses the plan the user picked, and `best_link` there still sees all links.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_resolver.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

`feat: rank services playability-first and drop stale auto links (#34)`

---

### Task 2: Remove `service_rank` from config, Hub and CLI; reject old configs

**Files:**
- Modify: `src/tvhub/config.py`, `src/tvhub/core.py:115,129,206-209,316-321`, `src/tvhub/cli/common.py:38`, `config.example.toml`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `build_plans(services, links, offered)` from Task 1.
- Produces: `Config` with no `service_rank` field. `load_config` raises `ValueError` when `service_rank` is present. `Hub.__init__` has no `service_rank` kwarg.

- [ ] **Step 1: Write the failing test**

In `tests/test_config.py`, delete `test_service_rank_is_read`, remove the `assert cfg.service_rank == {}` line from `test_values_are_read`, and add:

```python
import pytest


def test_service_rank_is_rejected_with_fix(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('services = ["tubi", "crave"]\n[service_rank]\ncrave = 1\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"service_rank.*services"):
        load_config(p)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_config.py -q`
Expected: FAIL (no error raised).

- [ ] **Step 3: Implement**

`src/tvhub/config.py`: delete the `service_rank` field and its `load_config` line. At the top of `load_config`, right after `data = tomllib.loads(...)`, add:

```python
    if "service_rank" in data:
        raise ValueError(
            f"{path}: [service_rank] is no longer supported. Delete it and order the `services` list "
            "instead: first = most preferred."
        )
```

Drop `field` from the `dataclasses` import only if nothing else uses it. `recommend` still uses it, so keep it.

`src/tvhub/core.py`: remove the `service_rank` parameter and `self.service_rank`. In `film_detail`, call `build_plans(library.list_services(conn, subscribed_only=True), library.list_links(conn, film_id), offered)`. Remove `service_sort_key` from the `.resolver` import. Task 3 rewrites `search`. For now, swap its `sorted(...)` for a temporary `ordered = [s for s, _ in rank_services(self.subscribed, [], offered)]` so the module imports. Task 3 replaces that line.

`src/tvhub/cli/common.py:38`: remove `service_rank=config.service_rank,`.

`config.example.toml`: delete the three `service_rank` comment lines and the commented `[service_rank]`/`crave = 1`. Replace the `services` comment with:

```toml
# Services you subscribe to, most preferred first: position = preference.
# A service that can play the film directly always comes before one that can only open its app.
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_config.py tests/test_resolver.py -q`
Expected: PASS.

- [ ] **Step 5: Migrate the user's local config (not committed)**

`config.toml` is git-ignored and currently has `[service_rank] crave=1, shudder=2, tubi=3, prime=4`. After the first change below, the server won't start until this is fixed. Fold the ranks into `services` and delete the `[service_rank]` block and its comment:

```toml
services = ["crave", "shudder", "tubi", "appletv", "disney", "prime", "nfb", "tv5", "telequebec", "toutv", "midnightpulp", "pluto", "plex", "fawesome"]
```

This order was confirmed by the user on 2026-12-17. It adds `disney` and `appletv`, which have connectors but were missing from the list, so they were never offered. Netflix and Paramount+ have no connector and the user doesn't subscribe, so they're left out. Show the user the diff before saving. This is their file.

- [ ] **Step 6: Commit**

`refactor!: replace service_rank with services order (#34)`

---

### Task 3: Search badge uses the same ranking as film detail

**Files:**
- Modify: `src/tvhub/library.py` (after `list_links`), `src/tvhub/core.py` (`search`)
- Test: `tests/test_library.py`, `tests/test_api.py:271-302`, `tests/test_core.py`

**Interfaces:**
- Consumes: `rank_services(order, links, offered)` from Task 1.
- Produces: `library.links_by_tmdb(conn, tmdb_ids: Iterable[int]) -> dict[int, list[Link]]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_library.py`, using that file's existing connection/film fixtures (it already calls `library.mark_verified(conn, fid, "tubi", "auto", NOW)`):

```python
def test_links_by_tmdb_groups_stored_links(conn) -> None:
    fid = library.upsert_film(conn, FILM, NOW)  # FILM must carry a tmdb_id; reuse the file's FilmInfo fixture
    library.upsert_auto_link(conn, fid, "tubi", "675222", "movie")
    tmdb = library.get_film(conn, fid)["tmdb_id"]
    assert library.links_by_tmdb(conn, [tmdb, 999]) == {tmdb: [Link("tubi", "675222", "movie", "auto", False)]}
    assert library.links_by_tmdb(conn, []) == {}
```

Adapt `conn`/`FILM`/`NOW` to the names `tests/test_library.py` already uses. Don't add new fixtures.

`tests/test_api.py`: in `test_search_marks_subscribed_services_and_toutv_catalog_matches`, delete the second half (the `ranked` hub built with `service_rank`). The first half already covers playability beating list order. Also update the comment on line 286: `# TOU.TV is first in services, but Tubi deep-links, so Tubi comes first.`

`tests/test_core.py`. These are the badge-vs-detail consistency and manual-link-in-search cases:

```python
def test_search_badge_matches_film_detail_order(tmp_path: Path) -> None:
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    jw = StubJustWatch(search_results=[hit])
    jw.search = lambda q: [(hit, tuple(jw.offer_list))]  # search returns the same offers as detail
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), jw,
              lambda: Roku("x", transport=fake.transport), ["crave", "prime", "tubi"])
    hub.startup()
    detail = hub.film_detail(SLUG)
    [badge] = [h.available for h in hub.search("night")]
    assert badge == tuple(p["service_name"] for p in detail["plans"])


def test_search_badge_lists_service_with_manual_link_but_no_offer(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.db_path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'prime', 'x', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    hub.justwatch.search = lambda q: [(hit, ())]
    assert [h.available for h in hub.search("night")] == [(rule_for("prime").name,)]
```

Add `SearchHit` to the `tvhub.models` import in `tests/test_core.py`. In the first test, the FakeRoku app list has to resolve channel ids for crave/prime/tubi. If `FakeRoku` doesn't list Crave, use services the fake does list, keeping one open-only service ahead of a deep-link one in `services`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_library.py tests/test_core.py tests/test_api.py -q`
Expected: FAIL. `links_by_tmdb` is missing, and the manual-link badge is empty.

- [ ] **Step 3: Implement**

`src/tvhub/library.py`, after `list_links`:

```python
def links_by_tmdb(conn: sqlite3.Connection, tmdb_ids: Iterable[int]) -> dict[int, list[Link]]:
    ids = list(tmdb_ids)
    if not ids:
        return {}
    out: dict[int, list[Link]] = {}
    rows = conn.execute(
        f"""SELECT f.tmdb_id, l.* FROM content_link l JOIN film f ON f.id = l.film_id
            WHERE f.tmdb_id IN ({','.join('?' * len(ids))}) ORDER BY l.service_id, l.source""",
        ids,
    )
    for r in rows:
        out.setdefault(r["tmdb_id"], []).append(
            Link(r["service_id"], r["content_id"], r["media_type"], r["source"], r["verified_at"] is not None)
        )
    return out
```

(Import `Iterable` from `collections.abc` if it isn't already.)

`src/tvhub/core.py` `search`: collect the JustWatch results first, load the stored links for their tmdb ids in one query, then rank each hit with the current offers' links plus the stored ones:

```python
        results = self.justwatch.search(query)
        with self._db() as conn:
            stored = library.links_by_tmdb(conn, {h.tmdb_id for h, _ in results if h.tmdb_id is not None})
        hits: list[SearchHit] = []
        for hit, offers in results:
            ...  # seen-status block unchanged
            offered = offered_services(offers)
            if "toutv" in self.subscribed and _normalize_title(hit.title) in toutv_films:
                offered.add("toutv")
            current = [Link(s, cid, mt, "auto", False) for s, (cid, mt) in links_from_offers(offers).items()]
            links = current + stored.get(hit.tmdb_id, [])
            names = tuple(rule_for(s).name for s, _ in rank_services(self.subscribed, links, offered))
            hits.append(replace(hit, available=names))
```

`best_link` picks the stored verified or manual link over the synthesized unverified one, so the badge and film detail use the same link for each service. Delete the `priority`/`deep` locals. Add `Link` to the `.models` import and `rank_services` to the `.resolver` import.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_library.py tests/test_core.py tests/test_api.py tests/test_resolver.py tests/test_config.py -q`
Expected: PASS.

- [ ] **Step 5: Check no references remain**

Run: `rg -n "service_rank|service_sort_key" src tests config.example.toml frontend/src`
Expected: no output.

- [ ] **Step 6: Commit**

`feat: search badge ranks services like film detail (#34)`

---

### Task 4: Film-detail stale-link test through the Hub

**Files:**
- Test: `tests/test_core.py`

These tests pin decision 2 end to end. A film was once on Tubi and an auto link was stored. JustWatch then drops Tubi.

- [ ] **Step 1: Write the test**

```python
def test_film_detail_drops_stored_auto_link_when_offer_disappears(env) -> None:
    hub, *_ = env
    assert [p["service_id"] for p in hub.film_detail(SLUG)["plans"]][:1] == ["tubi"]
    hub.justwatch.offer_list = [o for o in hub.justwatch.offer_list if o.service_id != "tubitv"]
    assert "tubi" not in [p["service_id"] for p in hub.film_detail(SLUG)["plans"]]


def test_film_detail_keeps_manual_link_without_offer(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.db_path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'tubi', '999', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hub.justwatch.offer_list = []
    plans = hub.film_detail(SLUG)["plans"]
    assert [(p["service_id"], p["link_source"], p["content_id"]) for p in plans] == [("tubi", "manual", "999")]
```

- [ ] **Step 2: Run**

Run: `uv run pytest tests/test_core.py -q`
Expected: PASS. Task 1 implements the behaviour. If either test fails, the bug is in `film_detail`'s wiring and needs fixing there.

- [ ] **Step 3: Runtime check (required, see AGENTS.md "Verification")**

Start the server with the migrated `config.toml` (`uv run tvhub serve`, or the repo's usual serve command). Open a film that Crave carries open-only and Tubi carries with a deep link. Confirm in the UI that **Play on Tubi** comes before **Open on Crave**, and that the search badge for the same film lists services in the same order.

- [ ] **Step 4: Commit**

`test: pin stale and manual link behaviour in film detail (#34)`

---

### Task 5: Fawesome catalog feasibility spike (ships separately)

No production code here. The result decides whether a follow-up plan is needed.

- [ ] **Step 1: Catalog search without a session.** Try Fawesome's web search endpoints, starting with `rapi.ifood.tv` (it currently returns "Unauthorized access"). Look for a public token issued to anonymous web-app visitors, using the browser devtools network tab on fawesome.tv. Record the request and response shape.
- [ ] **Step 2: Roku deep link.** With a known Fawesome content id, run `curl -X POST "http://<tv_ip>:8060/launch/48630?contentId=<id>&mediaType=movie"` and check whether the title starts or just the home screen opens. One try per id format. Stop after two failed formats (AGENTS.md: "stop after two failed probes").
- [ ] **Step 3: Record the outcome.** Draft a comment for #34 and show it to the user before posting:
  - Both work → propose a follow-up plan modeled on `toutv.py` (cached catalog table plus title match adding `"fawesome"` to `offered`).
  - Either fails → Fawesome stays launch-only from the remote and is never offered for a film. The current `RULES` entry already does this, so no code change.

---

## Self-review

- Decision 1, refined to two classes on 2026-12-17 (plays directly, then open-only, each by list order): Task 1 tests `test_open_only_top_service_loses_to_lower_deep_link`, `test_rank_services_direct_class_then_list_order` and `test_unconfirmed_higher_service_beats_confirmed_lower_service`.
- Decision 2 (stale auto links dropped, manual links kept): Task 1 resolver tests, plus Task 4 Hub tests.
- Decision 3 (one list, `service_rank` rejected with a fix message): Task 2.
- Decision 4 (no cost handling): nothing in the code reads cost. Covered by Global Constraints.
- Decision 5 (Fawesome catalog): Task 5 spike, as the issue scopes it.
- Requirement "detail and badge same order": Task 3, `test_search_badge_matches_film_detail_order`.
- Behavioural difference to note: the badge still lists subscribed services whose Roku channel isn't resolved yet. Film detail hides them because they can't be played. That matches today's behaviour and only differs when the TV is unreachable at startup.
