"""Mood prompt: parse, filter, loosen and score candidates for a stated mood (#194)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from ..deepseek import DeepSeekError
from ..library import FilmMeta
from ..tmdb import Tmdb, TmdbError

# TMDB /genre/movie/list ids, used for discover; hard filtering compares names.
GENRE_IDS: dict[str, int] = {
    "action": 28, "adventure": 12, "animation": 16, "comedy": 35, "crime": 80,
    "documentary": 99, "drama": 18, "family": 10751, "fantasy": 14, "history": 36,
    "horror": 27, "music": 10402, "mystery": 9648, "romance": 10749, "science fiction": 878,
    "tv movie": 10770, "thriller": 53, "war": 10752, "western": 37,
}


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
    '{"anchors":[str],"genres":[str],"keywords":[str],"era":{"from":int|null,"to":int|null}|null,'
    '"runtime":int|null,"country":str|null,"popularity":"classic"|"popular"|null,"vibe":str|null}. '
    "anchors are specific film titles named or clearly implied; genres are TMDB genre names; "
    "keywords are 1-5 short thematic tags; era is a release-year range; popularity is 'classic' "
    "for old acclaimed films; vibe is a short phrase describing tone. Leave fields empty when the "
    "prompt does not ask for them."
)


def _as_year(value) -> int | None:
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2100 else None


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_query(llm: object, prompt: str, tmdb: Tmdb) -> MoodQuery:
    try:
        data = llm.complete_json(_SYSTEM, f"Mood: {prompt}")  # type: ignore[attr-defined]
    except DeepSeekError as e:
        raise MoodParseError(f"DeepSeek unavailable: {e.detail}") from e
    if not isinstance(data, dict):
        raise MoodParseError("mood parse was not an object")

    anchors: list[str] = []
    anchor_ids: list[int] = []
    for title in data.get("anchors") or []:
        name = str(title).strip()
        if not name or name in anchors:
            continue
        try:
            hits = tmdb.search(name, None)
        except TmdbError:
            hits = []
        if hits:
            anchors.append(name)
            anchor_ids.append(hits[0].tmdb_id)

    genres = tuple(dict.fromkeys(str(g).strip().lower() for g in data.get("genres") or [] if str(g).strip()))
    genres = tuple(g for g in genres if g in GENRE_IDS)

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


def _year(meta: FilmMeta) -> int | None:
    if meta.release_date and meta.release_date[:4].isdigit():
        return int(meta.release_date[:4])
    return None


def filters_ok(meta: FilmMeta, query: MoodQuery, loosened: frozenset[str]) -> bool:
    if query.genres:
        have = {g.lower() for g in meta.genres}
        if not all(g in have for g in query.genres):
            return False
    era = loosened_era(query) if "era" in loosened else query.era
    if era is not None:
        year = _year(meta)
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
    anchor_texts: list[str],
    embedder,
) -> dict[int, float]:
    """100 * mean(cosine to best anchor, cosine to vibe), clamped to 0..100."""
    mood_texts = list(anchor_texts) + ([query.vibe] if query.vibe else [])
    if not mood_texts or not metas:
        return {tmdb_id: 0.0 for tmdb_id in metas}
    from .embed import film_text

    texts = [film_text(m) for m in metas.values()]
    vectors = embedder.embed(texts + mood_texts)
    film_vecs = vectors[: len(texts)]
    mood_vecs = vectors[len(texts):]
    n_anchor = len(anchor_texts)
    out: dict[int, float] = {}
    for row, tmdb_id in enumerate(metas):
        terms: list[float] = []
        if n_anchor:
            best = max(float(film_vecs[row] @ mood_vecs[j]) for j in range(n_anchor))
            terms.append(max(0.0, best))
        if query.vibe:
            terms.append(max(0.0, float(film_vecs[row] @ mood_vecs[-1])))
        out[tmdb_id] = round(100.0 * sum(terms) / len(terms), 1) if terms else 0.0
    return out
