from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


FOOTYCAP_FEED_URL = "https://footycap.com/data-feed/"
FOOTYCAP_HOME_URL = "https://footycap.com/"
BRAZILIAN_SERIE_A = "Brasileirão"
APP_CLUB_IDS = {
    "athletico-pr": "athletico-paranaense",
    "atletico-mg": "atletico-mineiro",
    "bragantino": "bragantino",
    "vasco": "vasco-da-gama",
}
CLUB_NAME_IDS = {
    "athleticoparanaense": "athletico-paranaense",
    "clubathleticoparanaense": "athletico-paranaense",
    "atleticomineiro": "atletico-mineiro",
    "clubeatleticomineiro": "atletico-mineiro",
    "redbullbragantino": "bragantino",
    "vascodagama": "vasco-da-gama",
    "clubederegatasvascodagama": "vasco-da-gama",
    "clubedoremo": "remo",
    "saopaulofutebolclube": "sao-paulo",
    "sportclubcorinthianspaulista": "corinthians",
}
METRIC_FIELDS = {
    "total_revenue": ("revenue", "total"),
    "football_revenue": ("revenue", "football"),
    "squad_wages": ("spend", "wages"),
    "audited_wages": ("wagesAudited",),
    "net_debt": ("debt", "netDebt"),
}
CONFIDENCE_LEVELS = {"audited", "reported", "estimated", "modeled", "pending"}


def _validate_https_url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a URL.")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"{label} must be an HTTPS URL.")
    return value


def normalize_metric(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Footy Cap metric must be an object.")
    amount = value.get("value")
    if amount is not None and (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or not math.isfinite(amount)
    ):
        raise ValueError("Footy Cap metric value must be a finite number or null.")
    currency = value.get("currency")
    if currency is not None and (
        not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)
    ):
        raise ValueError("Footy Cap metric currency is invalid.")
    confidence = value.get("confidence")
    if confidence is not None and confidence not in CONFIDENCE_LEVELS:
        raise ValueError("Footy Cap metric confidence is invalid.")
    as_of = value.get("asOf")
    if as_of is not None:
        if not isinstance(as_of, str):
            raise ValueError("Footy Cap metric date is invalid.")
        date.fromisoformat(as_of)
    source = value.get("source")
    if source is not None and not isinstance(source, str):
        raise ValueError("Footy Cap metric source is invalid.")
    notes = value.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise ValueError("Footy Cap metric notes are invalid.")
    if amount is not None and not all((currency, confidence, source, as_of)):
        raise ValueError("Sourced Footy Cap metrics need currency, confidence, source and date.")
    return {
        "value": amount,
        "currency": currency,
        "confidence": confidence,
        "source": source,
        "source_url": _validate_https_url(value.get("url"), "Metric source"),
        "as_of": as_of,
        "notes": notes,
        "basis": value.get("basis"),
    }


def normalize_club_record(
    record: Any, page_url: str | None = None
) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ValueError("Footy Cap club record must be an object.")
    club_id = record.get("id")
    name = record.get("name")
    if (
        not isinstance(club_id, str)
        or not re.fullmatch(r"[a-z0-9-]+", club_id)
        or not isinstance(name, str)
        or not name.strip()
    ):
        raise ValueError("Footy Cap club identity is invalid.")
    if record.get("leagueId") != "brasileirao" or record.get("country") != "Brazil":
        raise ValueError(f"{club_id} is not a Brazilian Série A club.")
    metrics: dict[str, dict[str, Any] | None] = {}
    for metric_name, path in METRIC_FIELDS.items():
        value: Any = record
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        metrics[metric_name] = normalize_metric(value)
    return {
        "club_id": club_id,
        "name": name.strip(),
        "page_url": _validate_https_url(
            page_url or f"https://footycap.com/club/{club_id}/", "Club page"
        ),
        "metrics": metrics,
    }


def build_snapshot(feed: Any, records: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(feed, dict) or not isinstance(feed.get("clubs"), list):
        raise ValueError("Footy Cap feed has an invalid shape.")
    if feed.get("publisher") != "Footy Cap":
        raise ValueError("Unexpected Footy Cap feed publisher.")
    generated = feed.get("generated")
    if not isinstance(generated, str):
        raise ValueError("Footy Cap feed date is missing.")
    date.fromisoformat(generated)
    license_text = feed.get("license")
    if (
        not isinstance(license_text, str)
        or "visible link" not in license_text.lower()
        or "underlying figures" not in license_text.lower()
    ):
        raise ValueError("Footy Cap feed reuse terms could not be verified.")
    feed_url = _validate_https_url(feed.get("url"), "Footy Cap feed")
    if feed_url != FOOTYCAP_FEED_URL:
        raise ValueError("Unexpected Footy Cap feed URL.")
    clubs = sorted(records, key=lambda club: club["name"].casefold())
    ids = [club["club_id"] for club in clubs]
    if len(ids) != len(set(ids)):
        raise ValueError("Footy Cap feed contains duplicate Brazilian club IDs.")
    return {
        "metadata": {
            "publisher": "Footy Cap",
            "feed_url": feed_url,
            "generated": generated,
            "license": license_text,
            "coverage": "Brasileirão · Série A",
            "coverage_note": (
                "Este feed não cobre as Séries B e C. Valores vazios significam "
                "não encontrados, não zero."
            ),
        },
        "clubs": clubs,
    }


def load_snapshot(path: str | Path) -> dict[str, Any]:
    snapshot = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("clubs"), list):
        raise ValueError("Footy Cap snapshot has an invalid shape.")
    metadata = snapshot.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("publisher") != "Footy Cap":
        raise ValueError("Footy Cap snapshot metadata is missing.")
    clubs = [
        normalize_club_record(
            {
                "id": club.get("club_id"),
                "name": club.get("name"),
                "leagueId": "brasileirao",
                "country": "Brazil",
                "revenue": {
                    "total": _restore_metric(club, "total_revenue"),
                    "football": _restore_metric(club, "football_revenue"),
                },
                "spend": {"wages": _restore_metric(club, "squad_wages")},
                "wagesAudited": _restore_metric(club, "audited_wages"),
                "debt": {"netDebt": _restore_metric(club, "net_debt")},
            },
            club.get("page_url"),
        )
        for club in snapshot["clubs"]
        if isinstance(club, dict)
    ]
    if len(clubs) != len(snapshot["clubs"]):
        raise ValueError("Footy Cap snapshot contains an invalid club record.")
    return {"metadata": metadata, "clubs": clubs}


def _restore_metric(club: dict[str, Any], name: str) -> dict[str, Any] | None:
    metrics = club.get("metrics")
    if not isinstance(metrics, dict):
        raise ValueError("Footy Cap snapshot metrics are missing.")
    metric = metrics.get(name)
    if metric is None:
        return None
    if not isinstance(metric, dict):
        raise ValueError("Footy Cap snapshot metric is invalid.")
    return {
        "value": metric.get("value"),
        "currency": metric.get("currency"),
        "confidence": metric.get("confidence"),
        "source": metric.get("source"),
        "url": metric.get("source_url"),
        "asOf": metric.get("as_of"),
        "notes": metric.get("notes"),
        "basis": metric.get("basis"),
    }


def _normalize_name(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_name = decomposed.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", ascii_name.lower())


def find_club_profile(
    snapshot: dict[str, Any], club_id: str, club_name: str | None
) -> dict[str, Any] | None:
    slug = APP_CLUB_IDS.get(club_id, club_id)
    if club_name:
        slug = CLUB_NAME_IDS.get(_normalize_name(club_name), slug)
    return next(
        (club for club in snapshot["clubs"] if club["club_id"] == slug),
        None,
    )


def finance_response(
    snapshot: dict[str, Any],
    club_id: str,
    club_name: str | None,
) -> dict[str, Any]:
    profile = find_club_profile(snapshot, club_id, club_name)
    metadata = snapshot["metadata"]
    response: dict[str, Any] = {
        "available": profile is not None,
        "club_name": profile["name"] if profile else club_name,
        "source": metadata,
        "cash": None,
        "cash_status": "not_published",
        "budget": None,
        "metrics": profile["metrics"] if profile else {},
        "club_page_url": profile["page_url"] if profile else None,
    }
    if profile is None:
        response["reason"] = (
            "Não há perfil financeiro da Footy Cap para este clube. A cobertura "
            "consultada lista 20 clubes da Série A; não inferimos dados para "
            "clubes ausentes nem para as Séries B/C."
        )
    return response
