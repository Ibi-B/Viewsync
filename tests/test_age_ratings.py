import json
import re
from datetime import datetime, timezone

import pytest

from src.fetch import SourceSnapshot
from src.manifest import build_release
from src.merge_metadata import age_ratings_by_region, merge_item
from src.publish import _slim_row_item, _slim_shelf_item, publish_release
from src.validate import ValidationError, validate_release


NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)


def _movie_full():
    return {
        "id": 101,
        "release_dates": {
            "results": [
                {
                    "iso_3166_1": "SE",
                    "release_dates": [
                        {"type": 1, "certification": "   "},
                        {"type": 6, "certification": "TV-14"},
                        {"type": 5, "certification": "R"},
                        {"type": 4, "certification": "15"},
                        {"type": 3, "certification": " 11 "},
                    ],
                },
                {
                    "iso_3166_1": "US",
                    "release_dates": [
                        {"type": 3, "certification": " NR "},
                        {"type": 4, "certification": " PG-13 "},
                        {"type": 5, "certification": "R"},
                    ],
                },
                {
                    "iso_3166_1": "CA",
                    "release_dates": [
                        {"type": 3, "certification": "PG"},
                    ],
                },
            ]
        },
    }


def _series_full():
    return {
        "id": 101,
        "content_ratings": {
            "results": [
                {"iso_3166_1": "SE", "rating": " 16 "},
                {"iso_3166_1": "US", "rating": "TV-MA"},
                {"iso_3166_1": "CA", "rating": "14+"},
            ]
        },
    }


def _enrichment(full):
    return {
        "ids": {"tmdb": "101"},
        "tmdb_full": full,
        "watch_providers": {},
    }


def _snapshot(media_type, item, request_id):
    return SourceSnapshot(
        request_id=request_id,
        provider_id="tmdb",
        list_id=request_id,
        media_type=media_type,
        fetched_at=NOW.isoformat(),
        items=[item],
    )


def _shelf_item(media_type, title):
    return {
        "id": f"{media_type}:tmdb:101",
        "tmdb_id": "101",
        "media_kind": media_type,
        "title": title,
        "year": "2024",
        "images": {
            "poster": "https://example.test/poster.jpg",
            "backdrop": "https://example.test/backdrop.jpg",
        },
        "popularity": 80,
        "rating": 8.1,
        "vote_count": 120,
        "rank": 1,
    }


def _enriched_release(monkeypatch):
    monkeypatch.setenv("TMDB_WATCH_REGIONS", "SE,GB")
    movie_enrichment = _enrichment(_movie_full())
    series_enrichment = _enrichment(_series_full())
    rows = [
        {
            "id": "popular-movies",
            "name": "Popular movies",
            "type": "movie",
            "source_lists": ["popular_movies"],
        },
        {
            "id": "popular-series",
            "name": "Popular series",
            "type": "series",
            "source_lists": ["popular_series"],
        },
    ]
    snapshots = [
        _snapshot(
            "movie",
            {
                "id": 101,
                "title": "Age Rated Film",
                "release_date": "2024-01-01",
                "tmdb_enrichment": movie_enrichment,
            },
            "popular_movies",
        ),
        _snapshot(
            "series",
            {
                "id": 101,
                "title": "Age Rated Series",
                "first_air_date": "2024-02-01",
                "tmdb_enrichment": series_enrichment,
            },
            "popular_series",
        ),
    ]
    shelves = {
        "SE": [
            {
                "id": "netflix:movie",
                "service_key": "netflix",
                "provider_id": 8,
                "provider_name": "Netflix",
                "provider_logo": None,
                "media_kind": "movie",
                "title": "Top 10 on Netflix",
                "display_mode": "top_10",
                "availability_status": "fresh",
                "availability_updated_at": NOW.isoformat(),
                "items": [_shelf_item("movie", "Age Rated Film")],
            },
            {
                "id": "netflix:series",
                "service_key": "netflix",
                "provider_id": 8,
                "provider_name": "Netflix",
                "provider_logo": None,
                "media_kind": "series",
                "title": "Top 10 on Netflix",
                "display_mode": "top_10",
                "availability_status": "fresh",
                "availability_updated_at": NOW.isoformat(),
                "items": [_shelf_item("series", "Age Rated Series")],
            },
        ]
    }
    return build_release(
        rows,
        snapshots,
        NOW,
        watch_regions=[{
            "iso_code": "SE",
            "english_name": "Sweden",
            "native_name": "Sverige",
            "availability_updated_at": NOW.isoformat(),
        }],
        provider_shelves=shelves,
    )


def test_movie_certifications_prefer_release_type_and_us_fallback(monkeypatch):
    monkeypatch.setenv("TMDB_WATCH_REGIONS", "SE,GB")
    ratings = age_ratings_by_region("movie", _movie_full())
    assert ratings == {"SE": "11", "US": "PG-13"}


def test_series_content_ratings_are_published_per_region(monkeypatch):
    monkeypatch.setenv("TMDB_WATCH_REGIONS", "SE,GB")
    ratings = age_ratings_by_region("series", _series_full())
    assert ratings == {"SE": "16", "US": "TV-MA"}


def test_only_nr_and_empty_ratings_are_omitted_without_empty_metadata(monkeypatch):
    monkeypatch.setenv("TMDB_WATCH_REGIONS", "SE")
    empty_full = {
        "release_dates": {
            "results": [{
                "iso_3166_1": "SE",
                "release_dates": [
                    {"type": 1, "certification": ""},
                    {"type": 3, "certification": "NR"},
                    {"type": 4, "certification": "Not Rated"},
                    {"type": 5, "certification": "Unrated"},
                    {"type": 6, "certification": " n/a "},
                ],
            }]
        }
    }
    merged = merge_item(
        "movie",
        None,
        {
            "id": 303,
            "tmdb_id": "303",
            "title": "Unrated title",
            "tmdb_enrichment": {"tmdb_full": empty_full},
        },
        "tmdb",
    )
    assert "_age_ratings" not in merged
    row_item = _slim_row_item({
        "id": "movie:tmdb:303",
        "details_path": "details/unrated.json",
        "_age_ratings": merged.get("_age_ratings"),
    })
    shelf_item = _slim_shelf_item({
        "id": "movie:tmdb:303",
        "details_path": "details/unrated.json",
    })
    assert "metadata" not in row_item
    assert "metadata" not in shelf_item


def test_slim_shelf_item_attaches_age_ratings_and_preserves_metadata():
    source = {
        "id": "movie:tmdb:101",
        "details_path": "details/example.json",
        "metadata": {"overview": "Existing summary", "genres": ["Drama"]},
        "_age_ratings": {"SE": "11", "US": "PG-13"},
    }
    slim = _slim_shelf_item(source)
    assert slim["metadata"] == {
        "overview": "Existing summary",
        "genres": ["Drama"],
        "age_ratings": {"SE": "11", "US": "PG-13"},
    }


def test_movie_and_series_with_same_tmdb_id_get_distinct_published_ratings(
    monkeypatch, tmp_path
):
    release = _enriched_release(monkeypatch)
    movie = next(row for row in release["rows"] if row["media_kind"] == "movie")
    series = next(row for row in release["rows"] if row["media_kind"] == "series")
    assert movie["items"][0]["_age_ratings"] == {"SE": "11", "US": "PG-13"}
    assert series["items"][0]["_age_ratings"] == {"SE": "16", "US": "TV-MA"}

    manifest_path = publish_release(release, tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    row_items = {}
    for entry in manifest["rows"]:
        row = json.loads((manifest_path.parent / entry["path"]).read_text())
        row_items[row["media_kind"]] = row["items"][0]
    assert row_items["movie"]["metadata"]["age_ratings"] == {"SE": "11", "US": "PG-13"}
    assert row_items["series"]["metadata"]["age_ratings"] == {"SE": "16", "US": "TV-MA"}

    shelf_path = manifest_path.parent / manifest["watch_regions"][0]["provider_shelves_path"]
    shelf_payload = json.loads(shelf_path.read_text(encoding="utf-8"))
    shelf_items = {
        shelf["items"][0]["media_kind"]: shelf["items"][0]
        for shelf in shelf_payload["shelves"]
    }
    assert shelf_items["movie"]["metadata"]["age_ratings"] == {"SE": "11", "US": "PG-13"}
    assert shelf_items["series"]["metadata"]["age_ratings"] == {"SE": "16", "US": "TV-MA"}


def test_shelf_without_enriched_entry_has_no_age_rating_and_no_network_call(
    monkeypatch
):
    calls = []

    def no_network(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("Age-rating publication must not make a TMDB request")

    monkeypatch.setattr("src.tmdb_enrichment.requests.get", no_network)
    row = {
        "id": "popular-movies",
        "name": "Popular movies",
        "type": "movie",
        "source_lists": ["popular_movies"],
    }
    snapshot = _snapshot(
        "movie",
        {"id": 1, "tmdb_id": "1", "title": "Existing row title"},
        "popular_movies",
    )
    shelf = {
        "id": "netflix:movie",
        "service_key": "netflix",
        "provider_id": 8,
        "provider_name": "Netflix",
        "provider_logo": None,
        "media_kind": "movie",
        "title": "Top 10 on Netflix",
        "display_mode": "top_10",
        "availability_status": "fresh",
        "availability_updated_at": NOW.isoformat(),
        "items": [{
            "id": "movie:tmdb:999",
            "tmdb_id": "999",
            "media_kind": "movie",
            "title": "Unenriched Discover title",
            "year": "2024",
            "images": {},
            "rank": 1,
        }],
    }
    release = build_release(
        [row],
        [snapshot],
        NOW,
        watch_regions=[{"iso_code": "SE", "english_name": "Sweden"}],
        provider_shelves={"SE": [shelf]},
    )
    shelf_item = release["provider_shelves"][0]["shelves"][0]["items"][0]
    assert "_age_ratings" not in shelf_item

    from src.publish import _slim_shelf_item

    published_item = _slim_shelf_item(shelf_item)
    assert "metadata" not in published_item
    assert calls == []


def test_age_ratings_survive_merge_from_a_second_provider(monkeypatch):
    monkeypatch.setenv("TMDB_WATCH_REGIONS", "SE")
    first = merge_item(
        "movie",
        None,
        {
            "id": 101,
            "tmdb_id": "101",
            "title": "Age Rated Film",
            "tmdb_enrichment": {"tmdb_full": _movie_full()},
        },
        "tmdb",
    )
    second = merge_item(
        "movie",
        first,
        {
            "id": 101,
            "tmdb_id": "101",
            "title": "Age Rated Film",
            "imdbRating": "7.5",
        },
        "other-provider",
    )
    assert second["_age_ratings"] == {"SE": "11", "US": "PG-13"}


def test_age_rating_shape_is_flat_iso_map_with_non_empty_strings(monkeypatch):
    monkeypatch.setenv("TMDB_WATCH_REGIONS", "SE,GB")
    ratings = age_ratings_by_region("movie", _movie_full())
    assert ratings
    assert all(re.fullmatch(r"[A-Z]{2}", region) for region in ratings)
    assert all(isinstance(value, str) and value.strip() for value in ratings.values())
    assert all(not isinstance(value, (dict, list)) for value in ratings.values())


def test_validate_accepts_optional_age_ratings_on_rows_and_shelves(monkeypatch):
    release = _enriched_release(monkeypatch)
    for row in release["rows"]:
        item = row["items"][0]
        item["metadata"]["age_ratings"] = dict(item["_age_ratings"])
    for regional in release["provider_shelves"]:
        for shelf in regional["shelves"]:
            item = shelf["items"][0]
            item["metadata"] = {"age_ratings": dict(item["_age_ratings"])}
    validate_release(release)

    invalid = {"SE": {"rating": "11"}}
    release["rows"][0]["items"][0]["metadata"]["age_ratings"] = invalid
    with pytest.raises(ValidationError):
        validate_release(release)
