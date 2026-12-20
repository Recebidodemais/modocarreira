from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone
from pathlib import Path

from career_store import CareerStore
from sportmonks_import import SportmonksClient, SportmonksImporter
from world_catalog import WorldCatalogStore


ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Importa clubes e elencos brasileiros A-C do Sportmonks."
    )
    parser.add_argument(
        "--year",
        type=int,
        default=datetime.now(timezone.utc).year,
        help="Ano da temporada a importar.",
    )
    args = parser.parse_args()

    token = os.environ.get("SPORTMONKS_API_TOKEN", "")
    country_id = os.environ.get("SPORTMONKS_BRAZIL_COUNTRY_ID", "")
    license_name = os.environ.get("SPORTMONKS_DATA_LICENSE", "")
    if not country_id:
        parser.error("Configure SPORTMONKS_BRAZIL_COUNTRY_ID no servidor.")
    if not license_name.strip():
        parser.error(
            "Configure SPORTMONKS_DATA_LICENSE após confirmar os direitos de uso."
        )
    client = SportmonksClient(token)

    database_path = os.environ.get(
        "CAREER_DATABASE", str(ROOT / "data" / "career_mode.sqlite3")
    )
    CareerStore(database_path)
    catalog = WorldCatalogStore(database_path)
    importer = SportmonksImporter(client, catalog, license_name)
    results = importer.import_brazilian_seasons(country_id, args.year)
    for result in results:
        print(
            f"Série {result['division']} {result['season_name']}: "
            f"{result['clubs']} clubes, "
            f"{result['squad_memberships']} vínculos de elenco, "
            f"{result['fixtures']} partidas agendadas, "
            f"{result['ignored_fixtures']} ignoradas (placeholders/sem data)"
        )


if __name__ == "__main__":
    main()
