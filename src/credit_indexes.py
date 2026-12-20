"""Build and publish reverse credit indexes for people, companies, and networks."""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any

MAX_REVERSE_INDEX_ITEMS = 500
MAX_REVERSE_INDEX_BYTES = 1 * 1024 * 1024  # 1 MiB ceiling per reverse-index file
MIN_PUBLISHED_TITLES = 2
CAST_ORDER_LIMIT = 10

_logger = logging.getLogger(__name__)


def _numeric_id(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            parsed = int(stripped)
            return parsed if parsed > 0 else None
    return None


def _numeric_order(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def _non_empty_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None


def _parse_year(detail: dict[str, Any], tmdb_full: dict[str, Any]) -> int | None:
    year = detail.get("year")
    if isinstance(year, int) and not isinstance(year, bool):
        return year
    for candidate in (
        detail.get("release_date"),
        tmdb_full.get("release_date"),
        tmdb_full.get("first_air_date"),
    ):
        if isinstance(candidate, str) and len(candidate.strip()) >= 4:
            prefix = candidate.strip()[:4]
            if prefix.isdigit():
                return int(prefix)
    return None


def _popularity_score(tmdb_full: dict[str, Any]) -> float:
    raw = tmdb_full.get("popularity")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return 0.0
    value = float(raw)
    return value if math.isfinite(value) else 0.0


def _sort_and_cap_items(
    entries: dict[tuple[str, int], dict[str, Any]],
) -> list[dict[str, Any]]:
    ordered = sorted(
        entries.values(),
        key=lambda item: (
            -item["_popularity"],
            str(item["title"]).lower(),
            str(item["kind"]),
            int(item["tmdb_id"]),
        ),
    )[:MAX_REVERSE_INDEX_ITEMS]
    return [
        {
            "tmdb_id": entry["tmdb_id"],
            "kind": entry["kind"],
            "title": entry["title"],
            "year": entry["year"],
            "poster_path": entry["poster_path"],
            "roles": sorted(entry["roles"]),
        }
        for entry in ordered
    ]


def build_credit_reverse_indexes(
    item_details: dict[str, Any],
    *,
    release_id: str,
    generated_at: str,
) -> dict[str, dict[int, dict[str, Any]]]:
    """Build deterministic reverse-index payloads from unsharded detail docs."""
    people: dict[int, dict[str, Any]] = {}
    companies: dict[int, dict[str, Any]] = {}
    networks: dict[int, dict[str, Any]] = {}
    seen_titles: set[tuple[str, int]] = set()

    def _add_entity(
        bucket: dict[int, dict[str, Any]],
        entity_id: int,
        entity_name: str,
        title_key: tuple[str, int],
        title_meta: dict[str, Any],
        role: str | None = None,
    ) -> None:
        record = bucket.setdefault(
            entity_id,
            {"name": entity_name, "titles": {}},
        )
        title_entry = record["titles"].get(title_key)
        if title_entry is None:
            title_entry = {
                "tmdb_id": title_meta["tmdb_id"],
                "kind": title_meta["kind"],
                "title": title_meta["title"],
                "year": title_meta["year"],
                "poster_path": title_meta["poster_path"],
                "roles": set(),
                "_popularity": title_meta["_popularity"],
            }
            record["titles"][title_key] = title_entry
        if role is not None:
            title_entry["roles"].add(role)

    for relative_path in sorted(item_details):
        detail = item_details[relative_path]
        if not isinstance(detail, dict):
            continue
        media_kind = detail.get("media_kind")
        if media_kind not in {"movie", "series"}:
            continue
        ids = detail.get("ids")
        tmdb_id = _numeric_id(ids.get("tmdb")) if isinstance(ids, dict) else None
        if tmdb_id is None:
            continue
        title_key = (media_kind, tmdb_id)
        if title_key in seen_titles:
            continue
        seen_titles.add(title_key)

        tmdb_full = detail.get("tmdb_full")
        if not isinstance(tmdb_full, dict) or not tmdb_full:
            continue

        title = (
            _non_empty_str(detail.get("title"))
            or _non_empty_str(tmdb_full.get("title"))
            or _non_empty_str(tmdb_full.get("name"))
            or ""
        )
        title_meta = {
            "tmdb_id": tmdb_id,
            "kind": media_kind,
            "title": title,
            "year": _parse_year(detail, tmdb_full),
            "poster_path": _non_empty_str(tmdb_full.get("poster_path")),
            "_popularity": _popularity_score(tmdb_full),
        }

        credits = tmdb_full.get("credits")
        credits = credits if isinstance(credits, dict) else {}

        # Cast: for series, fall back to aggregate_credits.cast if credits.cast is absent/empty.
        raw_cast = credits.get("cast")
        if media_kind == "series" and not (isinstance(raw_cast, list) and raw_cast):
            agg = tmdb_full.get("aggregate_credits")
            raw_cast = agg.get("cast") if isinstance(agg, dict) else None
        if isinstance(raw_cast, list):
            for entry in raw_cast:
                if not isinstance(entry, dict):
                    continue
                pid = _numeric_id(entry.get("id"))
                name = _non_empty_str(entry.get("name"))
                order = _numeric_order(entry.get("order"))
                if (
                    pid is None
                    or name is None
                    or order is None
                    or order >= CAST_ORDER_LIMIT
                ):
                    continue
                _add_entity(people, pid, name, title_key, title_meta, role="cast")

        # Director (movies) or Creator (series).
        if media_kind == "movie":
            raw_crew = credits.get("crew")
            if isinstance(raw_crew, list):
                for entry in raw_crew:
                    if not isinstance(entry, dict):
                        continue
                    if entry.get("job") != "Director":
                        continue
                    pid = _numeric_id(entry.get("id"))
                    name = _non_empty_str(entry.get("name"))
                    if pid is None or name is None:
                        continue
                    _add_entity(
                        people, pid, name, title_key, title_meta, role="director"
                    )

            raw_companies = tmdb_full.get("production_companies")
            if isinstance(raw_companies, list):
                for entry in raw_companies:
                    if not isinstance(entry, dict):
                        continue
                    cid = _numeric_id(entry.get("id"))
                    name = _non_empty_str(entry.get("name"))
                    if cid is None or name is None:
                        continue
                    _add_entity(companies, cid, name, title_key, title_meta)
        else:
            raw_creators = tmdb_full.get("created_by")
            if isinstance(raw_creators, list):
                for entry in raw_creators:
                    if not isinstance(entry, dict):
                        continue
                    pid = _numeric_id(entry.get("id"))
                    name = _non_empty_str(entry.get("name"))
                    if pid is None or name is None:
                        continue
                    _add_entity(
                        people, pid, name, title_key, title_meta, role="creator"
                    )

            raw_networks = tmdb_full.get("networks")
            if isinstance(raw_networks, list):
                for entry in raw_networks:
                    if not isinstance(entry, dict):
                        continue
                    nid = _numeric_id(entry.get("id"))
                    name = _non_empty_str(entry.get("name"))
                    if nid is None or name is None:
                        continue
                    _add_entity(networks, nid, name, title_key, title_meta)

    def _finalize(
        bucket: dict[int, dict[str, Any]],
        entity_kind: str,
    ) -> dict[int, dict[str, Any]]:
        out: dict[int, dict[str, Any]] = {}
        for entity_id in sorted(bucket):
            record = bucket[entity_id]
            titles = record["titles"]
            if len(titles) < MIN_PUBLISHED_TITLES:
                continue
            out[entity_id] = {
                "schema_version": 1,
                "kind": entity_kind,
                "id": entity_id,
                "name": record["name"],
                "release_id": release_id,
                "generated_at": generated_at,
                "items": _sort_and_cap_items(titles),
            }
        return out

    return {
        "people": _finalize(people, "person"),
        "companies": _finalize(companies, "company"),
        "networks": _finalize(networks, "network"),
    }


def publish_credit_reverse_indexes(
    item_details: dict[str, Any],
    *,
    directory: Path,
    release_id: str,
    generated_at: str,
    write_json_fn: Any,
    max_bytes: int,
) -> tuple[dict[str, str], list[Path], dict[str, dict[str, int]]]:
    """Write people/companies/networks JSON files and return manifest templates."""
    indexes = build_credit_reverse_indexes(
        item_details,
        release_id=release_id,
        generated_at=generated_at,
    )
    byte_limit = min(MAX_REVERSE_INDEX_BYTES, max_bytes)
    templates: dict[str, str] = {}
    targets: list[Path] = []
    stats: dict[str, dict[str, int]] = {}

    class_to_template = {
        "people": "people_path_template",
        "companies": "companies_path_template",
        "networks": "networks_path_template",
    }

    for subdir in ("people", "companies", "networks"):
        docs = indexes[subdir]
        total_bytes = 0
        for entity_id in sorted(docs):
            target = directory / subdir / f"{entity_id}.json"
            write_json_fn(target, docs[entity_id], max_bytes=byte_limit)
            total_bytes += target.stat().st_size
            targets.append(target)
        stats[subdir] = {"count": len(docs), "total_bytes": total_bytes}
        if docs:
            templates[class_to_template[subdir]] = (
                f"releases/{release_id}/{subdir}/{{id}}.json"
            )

    _logger.info(
        "Published credit reverse indexes for %s: people=%d (%d B), companies=%d (%d B), networks=%d (%d B)",
        release_id,
        stats["people"]["count"],
        stats["people"]["total_bytes"],
        stats["companies"]["count"],
        stats["companies"]["total_bytes"],
        stats["networks"]["count"],
        stats["networks"]["total_bytes"],
    )
    return templates, targets, stats
