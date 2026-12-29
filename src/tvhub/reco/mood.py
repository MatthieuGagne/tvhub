"""Mood prompt: parse, filter, loosen and score candidates for a stated mood (#194)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass

import numpy as np

from ..deepseek import DeepSeekError
from ..library import FilmMeta
from ..tmdb import GENRES, Tmdb, TmdbError, _year


class MoodParseError(ValueError):
    """The prompt could not be turned into a usable mood."""


@dataclass(frozen=True)
class MoodQuery:
    anchors: tuple[str, ...] = ()
    anchor_ids: tuple[int, ...] = ()
    genres: tuple[str, ...] = ()
    keywords: tuple[tuple[int, str], ...] = ()
    era: tuple[int | None, int | None] | None = None
    runtime_max: int | None = None
    countries: tuple[str, ...] = ()
    popularity: str | None = None
    vibe: str | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str) -> "MoodQuery":
        data = json.loads(text)
        era = data.get("era")
        return cls(
            anchors=tuple(data.get("anchors", ())),
            anchor_ids=tuple(data.get("anchor_ids", ())),
            genres=tuple(data.get("genres", ())),
            keywords=tuple((int(i), str(n)) for i, n in data.get("keywords", ())),
            era=(era[0], era[1]) if era else None,
            runtime_max=data.get("runtime_max"),
            countries=tuple(data.get("countries", ())),
            popularity=data.get("popularity"),
            vibe=data.get("vibe"),
        )


_SYSTEM = (
    "You turn a film mood request into search constraints. Reply with one JSON object only: "
    '{"anchors":[{"title":str,"year":int|null}],"genres":[str],"keywords":[str],'
    '"era":{"from":int|null,"to":int|null}|null,'
    '"runtime":int|null,"country":str|null,"popularity":"classic"|"popular"|null,"vibe":str|null}. '
    "anchors are specific films named or clearly implied, with the release year when the prompt gives "
    "it or the film is unambiguous; genres are TMDB genre names; "
    "keywords are 1-5 short thematic tags, never country, nationality or language words (those go in "
    "country as an ISO 3166-1 code); era is a release-year range; popularity is 'classic' "
    "for old acclaimed films; vibe is a short phrase describing tone. Leave fields empty when the "
    "prompt does not ask for them."
)


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_year(value) -> int | None:
    year = _as_int(value)
    return year if year is not None and 1900 <= year <= 2100 else None


def parse_query(
    llm: object, prompt: str, tmdb: Tmdb, resolve: Callable[[str, int | None], int | None]
) -> MoodQuery:
    """Parse a mood prompt; `resolve` maps an anchor title and optional year to a TMDB id, or None."""
    try:
        data = llm.complete_json(_SYSTEM, f"Mood: {prompt}")  # type: ignore[attr-defined]
    except DeepSeekError as e:
        raise MoodParseError(f"DeepSeek unavailable: {e.detail}") from e
    if not isinstance(data, dict):
        raise MoodParseError("mood parse was not an object")

    anchors: list[str] = []
    anchor_ids: list[int] = []
    for raw in data.get("anchors") or []:
        # Older replies send plain titles; the prompt asks for {"title", "year"} objects.
        title, year = (raw.get("title"), _as_year(raw.get("year"))) if isinstance(raw, dict) else (raw, None)
        name = str(title or "").strip()
        if not name or name in anchors:
            continue
        if (tmdb_id := resolve(name, year)) is not None:
            anchors.append(name)
            anchor_ids.append(tmdb_id)

    genres = tuple(
        dict.fromkeys(
            name for g in data.get("genres") or []
            if (name := str(g).strip().lower()) in GENRES
        )
    )

    keywords: list[tuple[int, str]] = []
    seen_kw: set[int] = set()
    for name in data.get("keywords") or []:
        text = str(name).strip()
        if not text:
            continue
        try:
            kid = tmdb.search_keyword(text)
        except TmdbError:
            kid = None
        if kid is not None and kid not in seen_kw:
            seen_kw.add(kid)
            keywords.append((kid, text))

    era_raw = data.get("era")
    era: tuple[int | None, int | None] | None = None
    if isinstance(era_raw, dict):
        lo, hi = _as_year(era_raw.get("from")), _as_year(era_raw.get("to"))
        if lo is not None or hi is not None:
            if lo is not None and hi is not None and lo > hi:
                lo, hi = hi, lo
            era = (lo, hi)

    countries_raw = data.get("country")
    countries = (
        (str(countries_raw).strip().upper(),)
        if isinstance(countries_raw, str) and len(str(countries_raw).strip()) == 2
        else ()
    )
    popularity = data.get("popularity")
    popularity = popularity if popularity in ("classic", "popular") else None
    vibe = str(data.get("vibe")).strip() if data.get("vibe") else None
    if not (anchors or genres or keywords or era or vibe):
        raise MoodParseError("couldn't understand that mood")
    return MoodQuery(
        anchors=tuple(anchors),
        anchor_ids=tuple(anchor_ids),
        genres=genres,
        keywords=tuple(keywords),
        era=era,
        runtime_max=_as_int(data.get("runtime")),
        countries=countries,
        popularity=popularity,
        vibe=vibe,
    )


LOOSEN_ORDER: tuple[str, ...] = ("vibe", "keywords", "era")


def loosened_era(query: MoodQuery) -> tuple[int | None, int | None] | None:
    if query.era is None:
        return None
    lo, hi = query.era
    return (lo - 5 if lo is not None else None, hi + 5 if hi is not None else None)


def loosen_label(query: MoodQuery, step: str) -> str:
    if step == "vibe":
        return "vibe dropped"
    if step == "keywords":
        return "keywords relaxed"
    lo, hi = loosened_era(query) or (None, None)
    if hi is None:
        return f"era widened to {lo}"
    if lo is None:
        return f"era widened to {hi}"
    end = f"{hi % 100:02d}" if hi // 100 == lo // 100 else str(hi)
    return f"era widened to {lo}–{end}"


def filters_ok(meta: FilmMeta, query: MoodQuery, loosened: frozenset[str]) -> bool:
    if query.genres:
        have = {g.lower() for g in meta.genres}
        if not any(g in have for g in query.genres):
            return False
    era = loosened_era(query) if "era" in loosened else query.era
    if era is not None:
        year = _year(meta.release_date)
        lo, hi = era
        if year is None:
            return False
        if lo is not None and year < lo:
            return False
        if hi is not None and year > hi:
            return False
    if query.keywords and "keywords" not in loosened:
        have_kw = {kid for kid, _ in meta.keywords}
        if not any(kid in have_kw for kid, _ in query.keywords):
            return False
    if query.runtime_max is not None:
        if meta.runtime is None or meta.runtime > query.runtime_max:
            return False
    if query.countries:
        if not all(c in meta.countries for c in query.countries):
            return False
    return True


def blend(fit: float, mood_fit: float) -> float:
    return round(0.7 * fit + 0.3 * mood_fit, 1)


def mood_fit_scores(
    metas: dict[int, FilmMeta],
    query: MoodQuery,
    embedder,
    stored: dict[int, np.ndarray],
) -> tuple[dict[int, float], dict[int, np.ndarray]]:
    """100 * mean(cosine to best anchor, cosine to vibe), clamped to 0..100.

    Films in ``stored`` reuse their saved vector; the rest are embedded once and returned
    in ``new_vectors`` so the caller can persist them.
    """
    anchors = list(query.anchors)
    mood_texts = anchors + ([query.vibe] if query.vibe else [])
    if not mood_texts or not metas:
        return {tmdb_id: 0.0 for tmdb_id in metas}, {}
    from .embed import film_text

    missing_ids = [tmdb_id for tmdb_id in metas if tmdb_id not in stored]
    texts = [film_text(metas[tmdb_id]) for tmdb_id in missing_ids]
    vectors = embedder.embed(texts + mood_texts)
    new_vectors = dict(zip(missing_ids, vectors))
    mood_vecs = vectors[len(texts):]
    n_anchor = len(anchors)
    out: dict[int, float] = {}
    for tmdb_id in metas:
        film_vec = stored.get(tmdb_id)
        if film_vec is None:
            film_vec = new_vectors[tmdb_id]
        terms: list[float] = []
        if n_anchor:
            best = max(float(film_vec @ mood_vecs[j]) for j in range(n_anchor))
            terms.append(max(0.0, best))
        if query.vibe:
            terms.append(max(0.0, float(film_vec @ mood_vecs[-1])))
        out[tmdb_id] = round(100.0 * sum(terms) / len(terms), 1) if terms else 0.0
    return out, new_vectors
