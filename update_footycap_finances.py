from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from footycap_finances import (
    FOOTYCAP_FEED_URL,
    build_snapshot,
    normalize_club_record,
)


ROOT = Path(__file__).resolve().parent
FEED_JSON_URL = "https://footycap.com/data/feed/clubs.json"
CLUB_JSON_URL = "https://footycap.com/data/clubs/{club_id}.json"
USER_AGENT = "ModoCarreira/1.0 (+https://footycap.com/data-feed/)"


def fetch_json(url: str, timeout: float = 20) -> dict:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object at {url}")
    return payload


def import_snapshot(output: Path, timeout: float = 20) -> int:
    feed = fetch_json(FEED_JSON_URL, timeout)
    if feed.get("url") != FOOTYCAP_FEED_URL:
        raise ValueError("The feed does not identify the expected Footy Cap source.")
    rows = feed.get("clubs")
    if not isinstance(rows, list):
        raise ValueError("Footy Cap feed does not contain a club list.")
    brazilian_serie_a = [
        row
        for row in rows
        if isinstance(row, dict)
        and row.get("country") == "Brazil"
        and row.get("league") == "Brasileirão"
    ]
    if not brazilian_serie_a:
        raise ValueError("No Brazilian Série A clubs were found in the feed.")

    records = []
    for row in brazilian_serie_a:
        club_id = row.get("club_id")
        if not isinstance(club_id, str) or not re.fullmatch(r"[a-z0-9-]+", club_id):
            raise ValueError("Footy Cap feed contains an invalid club ID.")
        record = fetch_json(CLUB_JSON_URL.format(club_id=club_id), timeout)
        if record.get("id") != club_id:
            raise ValueError(f"Footy Cap returned a mismatched record for {club_id}.")
        records.append(normalize_club_record(record, row.get("page")))

    snapshot = build_snapshot(feed, records)
    snapshot["metadata"]["last_checked"] = (
        datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(snapshot, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
        os.replace(temporary_path, output)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
    return len(snapshot["clubs"])


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Importa dados financeiros citados da Footy Cap para a Série A."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "data" / "footycap_finances.json",
        help="Arquivo JSON local a atualizar.",
    )
    parser.add_argument("--timeout", type=float, default=20)
    args = parser.parse_args()
    count = import_snapshot(args.output, args.timeout)
    print(f"Importados {count} perfis financeiros para {args.output}.")


if __name__ == "__main__":
    main()
