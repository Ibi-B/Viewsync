"""Normalised metadata with provider-specific ratings and provenance."""
import math
import re

from .identity import media_identity


_MOVIE_GENRES = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy",
    80: "Crime", 99: "Documentary", 18: "Drama", 10751: "Family",
    14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music",
    9648: "Mystery", 10749: "Romance", 878: "Science Fiction",
    10770: "TV Movie", 53: "Thriller", 10752: "War", 37: "Western",
}

_TV_GENRES = {
    10759: "Action & Adventure", 16: "Animation", 35: "Comedy",
    80: "Crime", 99: "Documentary", 18: "Drama", 10751: "Family",
    10762: "Kids", 9648: "Mystery", 10763: "News", 10764: "Reality",
    10765: "Sci-Fi & Fantasy", 10766: "Soap", 10767: "Talk",
    10768: "War & Politics", 37: "Western",
}


def year_number(value):
    match = re.match(r'^([0-9]{4})', str(value or ''))
    return int(match.group(1)) if match else None


def rating_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and 0 <= number <= 10 else None


_IGNORED_AGE_RATINGS = {"nr", "not rated", "unrated", "n/a"}
_RELEASE_TYPE_PRIORITY = {3: 0, 4: 1, 5: 2, 6: 3}


def _usable_age_rating(value):
    if not isinstance(value, str):
        return None
    rating = value.strip()
    if not rating or rating.casefold() in _IGNORED_AGE_RATINGS:
        return None
    return rating


def age_ratings_by_region(media_type, tmdb_full, configured_regions=None):
    """Return TMDB certifications for the configured watch regions only."""
    if not isinstance(tmdb_full, dict):
        return {}

    if configured_regions is None:
        # Keep age-rating coverage aligned with the same configured regions
        # used by regional provider discovery, without copying its defaults.
        from .tmdb_enrichment import _configured_regions

        regions = _configured_regions()
    else:
        regions = list(configured_regions)

    allowed = {
        str(region).strip().upper()
        for region in regions
        if re.fullmatch(r"[A-Za-z]{2}", str(region).strip())
    }
    allowed.add("US")

    ratings = {}
    if media_type == "movie":
        release_dates = tmdb_full.get("release_dates")
        results = release_dates.get("results", []) if isinstance(release_dates, dict) else []
        candidates = {}
        for region_entry in results if isinstance(results, list) else []:
            if not isinstance(region_entry, dict):
                continue
            region = str(region_entry.get("iso_3166_1") or "").strip().upper()
            if region not in allowed:
                continue
            releases = region_entry.get("release_dates")
            if not isinstance(releases, list):
                continue
            for index, release in enumerate(releases):
                if not isinstance(release, dict):
                    continue
                certification = _usable_age_rating(release.get("certification"))
                if certification is None:
                    continue
                try:
                    release_type = int(release.get("type"))
                except (TypeError, ValueError):
                    release_type = None
                priority = _RELEASE_TYPE_PRIORITY.get(release_type, 4)
                candidates.setdefault(region, []).append(
                    (priority, index, certification)
                )
        for region, values in candidates.items():
            ratings[region] = min(values, key=lambda value: (value[0], value[1]))[2]
        return ratings

    if media_type == "series":
        content_ratings = tmdb_full.get("content_ratings")
        results = (
            content_ratings.get("results", [])
            if isinstance(content_ratings, dict)
            else []
        )
        for entry in results if isinstance(results, list) else []:
            if not isinstance(entry, dict):
                continue
            region = str(entry.get("iso_3166_1") or "").strip().upper()
            if region not in allowed or region in ratings:
                continue
            rating = _usable_age_rating(entry.get("rating"))
            if rating is not None:
                ratings[region] = rating
    return ratings


def _normalise_genres(incoming, media_type):
    raw_genres = incoming.get("genres")
    if isinstance(raw_genres, str):
        raw_genres = [raw_genres]
    if isinstance(raw_genres, list) and raw_genres:
        names = []
        for genre in raw_genres:
            if isinstance(genre, str) and genre.strip():
                names.append(genre.strip())
            elif isinstance(genre, dict) and isinstance(genre.get("name"), str):
                if genre["name"].strip():
                    names.append(genre["name"].strip())
        if names:
            return list(dict.fromkeys(names))

    genre_map = _MOVIE_GENRES if media_type == "movie" else _TV_GENRES
    genre_ids = incoming.get("genre_ids")
    if not isinstance(genre_ids, list):
        return []

    names = []
    for genre_id in genre_ids:
        try:
            numeric_id = int(genre_id)
        except (TypeError, ValueError):
            continue
        name = genre_map.get(numeric_id)
        if name:
            names.append(name)
    return list(dict.fromkeys(names))


def merge_item(media_type, existing, incoming, provider_id):
    incoming = dict(incoming)
    enrichment = incoming.get("tmdb_enrichment")
    details = (
        enrichment.get("tmdb_full")
        if isinstance(enrichment, dict)
        else None
    )
    if isinstance(details, dict):
        enriched_identity = dict(details)
        enriched_identity.update(incoming)
        external_ids = details.get("external_ids")
        if isinstance(external_ids, dict) and external_ids.get("imdb_id"):
            enriched_identity.setdefault("imdb_id", external_ids["imdb_id"])
        retained_ids = enrichment.get("ids")
        if isinstance(retained_ids, dict):
            if retained_ids.get("tmdb"):
                enriched_identity["tmdb_id"] = retained_ids["tmdb"]
            if retained_ids.get("imdb"):
                enriched_identity["imdb_id"] = retained_ids["imdb"]
        incoming = enriched_identity

    identity = media_identity(media_type, incoming, provider_id)
    merged = dict(existing or {})
    if isinstance(details, dict):
        age_ratings = age_ratings_by_region(media_type, details)
        if age_ratings:
            merged["_age_ratings"] = age_ratings
    merged.update(id=identity['id'], type=media_type)
    ids = dict(merged.get('ids', {}))
    for key in ('imdb', 'tmdb'):
        if identity.get(key):
            ids[key] = identity[key]
    retained_ids = enrichment.get("ids") if isinstance(enrichment, dict) else None
    if isinstance(retained_ids, dict):
        for key, value in retained_ids.items():
            if value not in (None, ""):
                ids[str(key)] = str(value)
    merged['ids'] = ids
    if isinstance(enrichment, dict):
        if isinstance(details, dict):
            merged['tmdb_full'] = dict(details)
        watch_providers = enrichment.get('watch_providers')
        if isinstance(watch_providers, dict):
            merged['watch_providers'] = dict(watch_providers)
        merged['tmdb_enrichment'] = dict(enrichment)
        for field in (
            'tmdb_details_fetched_at',
            'tmdb_details_status',
            'tmdb_watch_providers_fetched_at',
            'tmdb_watch_providers_status',
        ):
            if enrichment.get(field) is not None:
                merged[field] = enrichment[field]
    provenance = dict(merged.get('field_sources', {}))
    mapping = [
        ('name', 'title'), ('title', 'title'),
        ('poster', 'poster'), ('poster_path', 'poster'),
        ('background', 'backdrop'), ('backdrop_path', 'backdrop'),
        ('description', 'overview'), ('overview', 'description'),
        ('release_date', 'release_date'), ('first_air_date', 'release_date'),
        ('date_kind', 'date_kind'), ('date_scope', 'date_scope'),
        ('runtime', 'runtime'), ('runtime_minutes', 'runtime'),
        ('original_title', 'original_title'), ('original_name', 'original_title'),
        ('original_language', 'original_language'),
        ('popularity', 'popularity'), ('vote_count', 'vote_count'),
    ]
    for source, target in mapping:
        value = incoming.get(source)
        if value not in (None, '', []) and merged.get(target) in (None, '', []):
            merged[target] = value
            provenance[target] = provider_id

    genres = _normalise_genres(incoming, media_type)
    if genres and not merged.get('genres'):
        merged['genres'] = genres
        provenance['genres'] = provider_id

    year = year_number(
        incoming.get('releaseInfo')
        or incoming.get('year')
        or incoming.get('release_date')
        or incoming.get('first_air_date')
    )
    if merged.get('year') is None and year is not None:
        merged['year'] = year
        provenance['year'] = provider_id

    ratings = dict(merged.get('ratings', {}))
    for field, source in (('imdbRating', 'imdb'), ('tmdbRating', 'tmdb')):
        value = rating_number(incoming.get(field))
        if value is not None:
            ratings[source] = {'value': value, 'scale': 10}
    tmdb_vote = rating_number(incoming.get('vote_average'))
    if tmdb_vote is not None and 'tmdb' not in ratings:
        ratings['tmdb'] = {'value': tmdb_vote, 'scale': 10}

    merged['ratings'] = ratings
    preferred = 'imdb' if 'imdb' in ratings else ('tmdb' if 'tmdb' in ratings else None)
    merged['rating'] = ratings[preferred]['value'] if preferred else None
    merged['rating_source'] = preferred
    if preferred:
        provenance['rating'] = preferred
    merged['field_sources'] = provenance
    return merged
