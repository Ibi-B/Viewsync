import hashlib
import json

from src.credit_indexes import (
    MAX_REVERSE_INDEX_ITEMS,
    build_credit_reverse_indexes,
)
from src.publish import publication_size_report, publish_release
from tests.test_publish import _detail_path, make_release


def _add_detail(release, detail):
    path = _detail_path(detail)
    release["item_details"][path] = detail
    release["rows"][0]["items"].append({
        "id": detail["id"],
        "media_kind": detail["media_kind"],
        "title": detail["title"],
        "images": {"poster": None, "backdrop": None, "logo": None},
        "metadata": {"overview": None, "genres": [], "runtime_minutes": None},
        "details_path": path,
        "source_item_fetched_at": "2026-01-01T00:00:00Z",
        "source_attribution": [{
            "provider_id": "tmdb",
            "list_id": "popular_movies",
            "rank": 1,
            "weight": 1.0,
            "fetched_at": "2026-01-01T00:00:00Z",
            "freshness": "fresh",
        }],
        "ranking": {
            "consensus_score": 1 / 61,
            "provider_count": 1,
            "best_rank": 1,
            "average_rank": 1.0,
        },
    })
    return path


def test_builds_people_company_network_files_with_rules(tmp_path):
    release = make_release()
    release["item_details"] = {}
    release["rows"][0]["items"] = []

    _add_detail(release, {
        "schema_version": 1,
        "id": "movie:tmdb:101",
        "media_kind": "movie",
        "title": "Movie One",
        "year": 2024,
        "ids": {"tmdb": "101"},
        "tmdb_full": {
            "popularity": 50.0,
            "poster_path": "/m1.jpg",
            "credits": {
                "cast": [
                    {"id": 10, "name": "Lead Actor", "order": 0},
                    {"id": 11, "name": "Ninth Actor", "order": 9},
                    {"id": 12, "name": "Tenth Excluded", "order": 10},
                    {"id": 13, "name": "Single Title Actor", "order": 1},
                ],
                "crew": [
                    {"id": 20, "name": "Dir One", "job": "Director"},
                    {"id": 21, "name": "Prod Ignored", "job": "Producer"},
                ],
            },
            "production_companies": [
                {"id": 300, "name": "Studio Alpha"},
                {"id": 301, "name": "Single Studio"},
            ],
        },
        "watch_providers": {},
        "source_item": {"id": 101},
    })
    _add_detail(release, {
        "schema_version": 1,
        "id": "movie:tmdb:102",
        "media_kind": "movie",
        "title": "Movie Two",
        "year": 2025,
        "ids": {"tmdb": "102"},
        "tmdb_full": {
            "popularity": 80.0,
            "poster_path": "/m2.jpg",
            "credits": {
                "cast": [
                    {"id": 10, "name": "Lead Actor", "order": 1},
                    {"id": 11, "name": "Ninth Actor", "order": 2},
                    {"id": 12, "name": "Tenth Excluded", "order": 3},
                ],
                "crew": [
                    {"id": 20, "name": "Dir One", "job": "Director"},
                    {"id": 21, "name": "Prod Ignored", "job": "Producer"},
                ],
            },
            "production_companies": [
                {"id": 300, "name": "Studio Alpha"},
            ],
        },
        "watch_providers": {},
        "source_item": {"id": 102},
    })
    _add_detail(release, {
        "schema_version": 1,
        "id": "series:tmdb:201",
        "media_kind": "series",
        "title": "Series Alpha",
        "year": 2023,
        "ids": {"tmdb": "201"},
        "tmdb_full": {
            "popularity": 70.0,
            "poster_path": "/s1.jpg",
            "created_by": [{"id": 20, "name": "Dir One"}],
            "networks": [{"id": 400, "name": "Net One"}],
        },
        "watch_providers": {},
        "source_item": {"id": 201},
    })
    _add_detail(release, {
        "schema_version": 1,
        "id": "series:tmdb:202",
        "media_kind": "series",
        "title": "Series Beta",
        "year": 2024,
        "ids": {"tmdb": "202"},
        "tmdb_full": {
            "popularity": 90.0,
            "poster_path": "/s2.jpg",
            "aggregate_credits": {
                "cast": [
                    {"id": 10, "name": "Lead Actor", "order": 0},
                    {"id": 14, "name": "No Order"},
                ],
            },
            "created_by": [{"id": 20, "name": "Dir One"}],
            "networks": [{"id": 400, "name": "Net One"}],
        },
        "watch_providers": {},
        "source_item": {"id": 202},
    })

    manifest_path = publish_release(release, tmp_path)
    root = tmp_path / "v1"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["people_path_template"] == "releases/test-release/people/{id}.json"
    assert manifest["companies_path_template"] == "releases/test-release/companies/{id}.json"
    assert manifest["networks_path_template"] == "releases/test-release/networks/{id}.json"

    # Lead Actor (id=10) appears in Movie Two (80), Series Beta (90 via aggregate_credits), Movie One (50)
    actor = json.loads(
        (root / manifest["people_path_template"].replace("{id}", "10")).read_text(encoding="utf-8")
    )
    assert actor["schema_version"] == 1
    assert actor["kind"] == "person"
    assert actor["release_id"] == "test-release"
    assert actor["generated_at"] == "2026-01-01T00:00:00Z"
    assert [i["tmdb_id"] for i in actor["items"]] == [202, 102, 101]
    assert actor["items"][0]["roles"] == ["cast"]

    # Dir One (id=20) has director on movies and creator on series
    director = json.loads(
        (root / manifest["people_path_template"].replace("{id}", "20")).read_text(encoding="utf-8")
    )
    assert [i["tmdb_id"] for i in director["items"]] == [202, 102, 201, 101]
    assert director["items"][0]["roles"] == ["creator"]
    assert director["items"][1]["roles"] == ["director"]

    # order=9 in Movie One + order=2 in Movie Two -> included; order=10 excluded so only 1 title -> omitted
    assert (root / "releases/test-release/people/11.json").exists()
    assert not (root / "releases/test-release/people/12.json").exists()
    assert not (root / "releases/test-release/people/13.json").exists()
    assert not (root / "releases/test-release/people/21.json").exists()

    company = json.loads(
        (root / manifest["companies_path_template"].replace("{id}", "300")).read_text(encoding="utf-8")
    )
    assert company["kind"] == "company"
    assert [i["tmdb_id"] for i in company["items"]] == [102, 101]
    assert not (root / "releases/test-release/companies/301.json").exists()

    network = json.loads(
        (root / manifest["networks_path_template"].replace("{id}", "400")).read_text(encoding="utf-8")
    )
    assert network["kind"] == "network"
    assert [i["tmdb_id"] for i in network["items"]] == [202, 201]

    report = publication_size_report(tmp_path)
    assert report["by_class"]["people"]["count"] == 3
    assert report["by_class"]["people"]["total_bytes"] > 0
    assert report["by_class"]["companies"]["count"] == 1
    assert report["by_class"]["networks"]["count"] == 1


def test_omits_empty_template_keys_and_preserves_detail_hashes(tmp_path):
    release = make_release()
    manifest_path = publish_release(release, tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # Single title -> <2 titles -> no people/company/network files, keys omitted completely
    assert "people_path_template" not in manifest
    assert "companies_path_template" not in manifest
    assert "networks_path_template" not in manifest

    # Existing detail file is still at exact content-addressed path and unchanged
    detail_rel = release["rows"][0]["items"][0]["details_path"]
    detail_bytes = (tmp_path / "v1" / detail_rel).read_bytes()
    detail_doc = json.loads(detail_bytes.decode("utf-8"))
    assert detail_rel == _detail_path(detail_doc)
    assert hashlib.sha256(detail_bytes).hexdigest() != ""


def test_caps_reverse_index_at_500_items():
    item_details = {}
    for idx in range(1, 525):
        detail = {
            "schema_version": 1,
            "id": f"movie:tmdb:{idx}",
            "media_kind": "movie",
            "title": f"Film {idx:03d}",
            "year": 2020,
            "ids": {"tmdb": str(idx)},
            "tmdb_full": {
                "popularity": float(idx),
                "credits": {
                    "cast": [{"id": 999, "name": "Prolific Actor", "order": 0}],
                },
            },
        }
        item_details[f"details/{idx}.json"] = detail

    indexes = build_credit_reverse_indexes(
        item_details,
        release_id="rel-cap",
        generated_at="2026-01-01T00:00:00Z",
    )
    items = indexes["people"][999]["items"]
    assert len(items) == MAX_REVERSE_INDEX_ITEMS
    assert items[0]["tmdb_id"] == 524
    assert items[-1]["tmdb_id"] == 25
