from __future__ import annotations

import json
import math
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator


ORIGINS = {"REAL", "ESTIMATED", "SIMULATED"}
ENTITY_KINDS = {"club", "player", "competition"}
MIN_VERIFIED_RATING_CONFIDENCE = 0.9
UNUSABLE_LICENSE_MARKERS = (
    "all rights reserved",
    "no licence",
    "no license",
    "not licensed",
    "not licenced",
    "unlicensed",
    "unlicenced",
    "unknown",
    "unspecified",
    "pending",
)


class CatalogError(Exception):
    pass


def verified_rating_from_source(
    field: str,
    value_json: str,
    origin: str,
    confidence: float | None,
    source: str,
    source_url: str,
    license_name: str,
    source_date: str,
    last_checked: str,
) -> dict[str, Any] | None:
    if (
        not field.endswith("_rating")
        or origin != "REAL"
        or confidence is None
        or isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not math.isfinite(confidence)
        or confidence < MIN_VERIFIED_RATING_CONFIDENCE
        or not isinstance(source, str)
        or not source.strip()
        or not isinstance(source_url, str)
        or not source_url.strip()
        or not isinstance(license_name, str)
        or not license_name.strip()
        or any(
            marker in license_name.casefold()
            for marker in UNUSABLE_LICENSE_MARKERS
        )
        or not isinstance(source_date, str)
        or not source_date.strip()
        or not isinstance(last_checked, str)
        or not last_checked.strip()
        or not _is_iso_date(source_date)
        or not _is_iso_date(last_checked)
    ):
        return None
    try:
        value = json.loads(value_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 100:
        return None
    return {
        "field": field,
        "value": value,
        "origin": origin,
        "confidence": confidence,
        "source": source,
        "source_url": source_url,
        "license": license_name,
        "source_date": source_date,
        "last_checked": last_checked,
    }


def _is_iso_date(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).date().isoformat() == value
    except ValueError:
        return False


def _normalize_search_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(
        character
        for character in decomposed
        if not unicodedata.combining(character)
    )


class WorldCatalogStore:
    """Stores provider-neutral football entities and field-level provenance."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS data_sources (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    license TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS world_entities (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK (kind IN ('club', 'player', 'competition')),
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS external_ids (
                    provider TEXT NOT NULL,
                    entity_kind TEXT NOT NULL CHECK (
                        entity_kind IN ('club', 'player', 'competition')
                    ),
                    external_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL REFERENCES world_entities(id) ON DELETE CASCADE,
                    PRIMARY KEY (provider, entity_kind, external_id),
                    UNIQUE (provider, entity_kind, entity_id)
                );

                CREATE TABLE IF NOT EXISTS entity_values (
                    entity_id TEXT NOT NULL REFERENCES world_entities(id) ON DELETE CASCADE,
                    field TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    currency TEXT,
                    valid_from TEXT NOT NULL,
                    valid_to TEXT,
                    origin TEXT NOT NULL CHECK (
                        origin IN ('REAL', 'ESTIMATED', 'SIMULATED')
                    ),
                    confidence REAL CHECK (
                        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)
                    ),
                    source_id TEXT NOT NULL REFERENCES data_sources(id),
                    source_date TEXT NOT NULL,
                    last_checked TEXT NOT NULL,
                    PRIMARY KEY (entity_id, field, valid_from, source_id)
                );

                CREATE TABLE IF NOT EXISTS seasons (
                    id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    competition_id TEXT NOT NULL REFERENCES world_entities(id),
                    source_id TEXT NOT NULL REFERENCES data_sources(id),
                    source_date TEXT NOT NULL,
                    name TEXT NOT NULL,
                    start_year INTEGER NOT NULL,
                    end_year INTEGER NOT NULL,
                    import_status TEXT NOT NULL DEFAULT 'ready' CHECK (
                        import_status IN ('importing', 'ready', 'failed')
                    ),
                    UNIQUE (provider, external_id)
                );

                CREATE TABLE IF NOT EXISTS season_clubs (
                    season_id TEXT NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
                    club_id TEXT NOT NULL REFERENCES world_entities(id),
                    source_id TEXT NOT NULL REFERENCES data_sources(id),
                    source_date TEXT NOT NULL,
                    PRIMARY KEY (season_id, club_id, source_id)
                );

                CREATE TABLE IF NOT EXISTS squad_memberships (
                    season_id TEXT NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
                    club_id TEXT NOT NULL REFERENCES world_entities(id),
                    player_id TEXT NOT NULL REFERENCES world_entities(id),
                    source_id TEXT NOT NULL REFERENCES data_sources(id),
                    source_date TEXT NOT NULL,
                    position TEXT,
                    shirt_number INTEGER,
                    valid_from TEXT NOT NULL,
                    valid_to TEXT,
                    contract_start_date TEXT,
                    contract_end_date TEXT,
                    PRIMARY KEY (season_id, club_id, player_id, source_id, valid_from)
                );

                CREATE TABLE IF NOT EXISTS fixtures (
                    id TEXT PRIMARY KEY,
                    season_id TEXT NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
                    provider TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    home_club_id TEXT NOT NULL REFERENCES world_entities(id),
                    away_club_id TEXT NOT NULL REFERENCES world_entities(id),
                    starting_at TEXT NOT NULL,
                    round_external_id TEXT,
                    source_id TEXT NOT NULL REFERENCES data_sources(id),
                    source_date TEXT NOT NULL,
                    CHECK (home_club_id != away_club_id),
                    UNIQUE (provider, external_id)
                );
                CREATE INDEX IF NOT EXISTS idx_fixtures_season_date
                    ON fixtures(season_id, starting_at);
                """
            )
            source_indexes = {
                row["name"]: row["unique"]
                for row in connection.execute("PRAGMA index_list(data_sources)")
            }
            if source_indexes.get("idx_data_sources_name_url"):
                if source_indexes["idx_data_sources_name_url"]:
                    connection.execute("DROP INDEX idx_data_sources_name_url")
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_data_sources_name_url
                ON data_sources(name, url)
                """
            )
            season_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(seasons)").fetchall()
            }
            if "import_status" not in season_columns:
                connection.execute(
                    """
                    ALTER TABLE seasons ADD COLUMN import_status
                    TEXT NOT NULL DEFAULT 'ready'
                    """
                )
            if "source_id" not in season_columns:
                connection.execute(
                    "ALTER TABLE seasons ADD COLUMN source_id TEXT REFERENCES data_sources(id)"
                )
            if "source_date" not in season_columns:
                connection.execute(
                    "ALTER TABLE seasons ADD COLUMN source_date TEXT NOT NULL DEFAULT ''"
                )
            season_club_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(season_clubs)").fetchall()
            }
            if "source_date" not in season_club_columns:
                connection.execute(
                    "ALTER TABLE season_clubs ADD COLUMN source_date TEXT NOT NULL DEFAULT ''"
                )
            squad_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(squad_memberships)").fetchall()
            }
            if "source_date" not in squad_columns:
                connection.execute(
                    "ALTER TABLE squad_memberships ADD COLUMN source_date TEXT NOT NULL DEFAULT ''"
                )
            if "contract_start_date" not in squad_columns:
                connection.execute(
                    "ALTER TABLE squad_memberships ADD COLUMN contract_start_date TEXT"
                )
            if "contract_end_date" not in squad_columns:
                connection.execute(
                    "ALTER TABLE squad_memberships ADD COLUMN contract_end_date TEXT"
                )
            connection.execute(
                """
                UPDATE squad_memberships
                SET contract_start_date = valid_from,
                    contract_end_date = valid_to
                WHERE source_id IN (
                    SELECT id FROM data_sources
                    WHERE name = 'Sportmonks Football API'
                )
                    AND contract_start_date IS NULL
                """
            )

    def register_source(self, name: str, url: str, license_name: str) -> str:
        clean_name = name.strip()
        clean_url = url.strip()
        clean_license = license_name.strip()
        if not clean_name or not clean_url or not clean_license:
            raise CatalogError("Fonte, URL e licença precisam ser identificadas.")
        source_id = str(uuid.uuid4())
        with self._connect() as connection:
            existing = connection.execute(
                """
                SELECT id FROM data_sources
                WHERE name = ? AND url = ? AND license = ?
                """,
                (clean_name, clean_url, clean_license),
            ).fetchone()
            if existing:
                return existing["id"]
            connection.execute(
                """
                INSERT INTO data_sources (id, name, url, license)
                VALUES (?, ?, ?, ?)
                """,
                (source_id, clean_name, clean_url, clean_license),
            )
        return source_id

    def upsert_entity(
        self, provider: str, kind: str, external_id: str, name: str
    ) -> str:
        if kind not in ENTITY_KINDS:
            raise CatalogError("Tipo de entidade não suportado.")
        if not provider.strip() or not external_id.strip() or not name.strip():
            raise CatalogError("Provedor, ID externo e nome são obrigatórios.")

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT world_entities.id
                FROM external_ids
                JOIN world_entities ON world_entities.id = external_ids.entity_id
                WHERE external_ids.provider = ?
                    AND external_ids.entity_kind = ?
                    AND external_ids.external_id = ?
                """,
                (provider, kind, external_id),
            ).fetchone()
            if row:
                entity_id = row["id"]
                connection.execute(
                    "UPDATE world_entities SET name = ? WHERE id = ?",
                    (name.strip(), entity_id),
                )
                return entity_id

            entity_id = str(uuid.uuid4())
            connection.execute(
                "INSERT INTO world_entities (id, kind, name) VALUES (?, ?, ?)",
                (entity_id, kind, name.strip()),
            )
            connection.execute(
                """
                INSERT INTO external_ids (provider, entity_kind, external_id, entity_id)
                VALUES (?, ?, ?, ?)
                """,
                (provider, kind, external_id, entity_id),
            )
        return entity_id

    def attach_external_id(
        self, entity_id: str, provider: str, kind: str, external_id: str
    ) -> None:
        self._validate_entity(entity_id, kind)
        if not provider.strip() or not external_id.strip():
            raise CatalogError("Provedor e ID externo são obrigatórios.")
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO external_ids (provider, entity_kind, external_id, entity_id)
                    VALUES (?, ?, ?, ?)
                    """,
                    (provider, kind, external_id, entity_id),
                )
        except sqlite3.IntegrityError as error:
            raise CatalogError(
                "Este ID externo já está associado a outra entidade."
            ) from error

    def record_field(
        self,
        entity_id: str,
        field: str,
        value: Any,
        valid_from: str,
        origin: str,
        source_id: str,
        source_date: str,
        last_checked: str,
        confidence: float | None = None,
        currency: str | None = None,
        valid_to: str | None = None,
    ) -> None:
        if origin not in ORIGINS:
            raise CatalogError("Origem deve ser REAL, ESTIMATED ou SIMULATED.")
        if not field.strip() or not valid_from.strip():
            raise CatalogError("Campo e início de validade são obrigatórios.")
        if confidence is not None and (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
        ):
            raise CatalogError("Confiança deve ficar entre 0 e 1.")
        if field.strip().endswith("_rating"):
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not 1 <= value <= 100
                or confidence is None
            ):
                raise CatalogError(
                    "Ratings exigem valor inteiro de 1 a 100 e confiança explícita."
                )
            if not source_date.strip() or not last_checked.strip():
                raise CatalogError("Ratings exigem datas de fonte e verificação.")
            if any(
                not _is_iso_date(value)
                for value in (valid_from, valid_to, source_date, last_checked)
                if value is not None
            ):
                raise CatalogError("Datas de rating devem estar no formato AAAA-MM-DD.")
            if not self.has_entity(entity_id, "player"):
                raise CatalogError("Ratings só podem ser associados a jogadores.")
        try:
            value_json = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise CatalogError("Valor do campo não pode ser serializado em JSON.") from error

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO entity_values (
                    entity_id, field, value_json, currency, valid_from, valid_to,
                    origin, confidence, source_id, source_date, last_checked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (entity_id, field, valid_from, source_id) DO UPDATE SET
                    value_json = excluded.value_json,
                    currency = excluded.currency,
                    valid_to = excluded.valid_to,
                    origin = excluded.origin,
                    confidence = excluded.confidence,
                    source_date = excluded.source_date,
                    last_checked = excluded.last_checked
                """,
                (
                    entity_id,
                    field.strip(),
                    value_json,
                    currency,
                    valid_from,
                    valid_to,
                    origin,
                    confidence,
                    source_id,
                    source_date,
                    last_checked,
                ),
            )

    def get_verified_player_rating(
        self, player_id: str, field: str, as_of_date: str | None = None
    ) -> dict[str, Any] | None:
        if not field.endswith("_rating"):
            raise CatalogError("Campo de rating inválido.")
        if as_of_date is not None:
            if not _is_iso_date(as_of_date):
                raise CatalogError("Data de consulta do rating inválida.")
            parsed_date = as_of_date
        else:
            parsed_date = None
        with self._connect() as connection:
            player = connection.execute(
                "SELECT 1 FROM world_entities WHERE id = ? AND kind = 'player'",
                (player_id,),
            ).fetchone()
            if player is None:
                raise CatalogError("Jogador não encontrado.")
            date_filter = (
                "AND entity_values.valid_from <= ? "
                "AND (entity_values.valid_to IS NULL OR entity_values.valid_to >= ?) "
                "AND entity_values.source_date <= ?"
                if parsed_date
                else ""
            )
            parameters: tuple[str, ...] = (player_id, field)
            if parsed_date:
                parameters += (parsed_date, parsed_date, parsed_date)
            rows = connection.execute(
                f"""
                SELECT entity_values.value_json, entity_values.origin,
                    entity_values.confidence, entity_values.source_date,
                    entity_values.last_checked, data_sources.name AS source,
                    data_sources.url AS source_url, data_sources.license
                FROM entity_values
                JOIN data_sources ON data_sources.id = entity_values.source_id
                WHERE entity_values.entity_id = ? AND entity_values.field = ?
                    {date_filter}
                ORDER BY entity_values.confidence DESC,
                    entity_values.valid_from DESC, entity_values.source_date DESC
                """,
                parameters,
            ).fetchall()
        for row in rows:
            verified = verified_rating_from_source(
                field,
                row["value_json"],
                row["origin"],
                row["confidence"],
                row["source"],
                row["source_url"],
                row["license"],
                row["source_date"],
                row["last_checked"],
            )
            if verified is not None:
                return verified
        return None

    def upsert_season(
        self,
        provider: str,
        external_id: str,
        competition_id: str,
        name: str,
        start_year: int,
        end_year: int,
        source_id: str,
        source_date: str,
        import_status: str = "ready",
    ) -> str:
        if start_year < 1800 or end_year < start_year or end_year > 2200:
            raise CatalogError("Intervalo da temporada inválido.")
        if (
            not provider.strip()
            or not external_id.strip()
            or not name.strip()
            or not source_date.strip()
        ):
            raise CatalogError("Provedor, ID externo e nome da temporada são obrigatórios.")
        if import_status not in {"importing", "ready", "failed"}:
            raise CatalogError("Estado de importação inválido.")
        with self._connect() as connection:
            competition = connection.execute(
                "SELECT kind FROM world_entities WHERE id = ?", (competition_id,)
            ).fetchone()
            if competition is None or competition["kind"] != "competition":
                raise CatalogError("A temporada precisa apontar para uma competição.")
            row = connection.execute(
                "SELECT id FROM seasons WHERE provider = ? AND external_id = ?",
                (provider, external_id),
            ).fetchone()
            if row:
                season_id = row["id"]
                connection.execute(
                    """
                    UPDATE seasons
                    SET competition_id = ?, source_id = ?, source_date = ?,
                        name = ?, start_year = ?, end_year = ?, import_status = ?
                    WHERE id = ?
                    """,
                    (
                        competition_id,
                        source_id,
                        source_date,
                        name,
                        start_year,
                        end_year,
                        import_status,
                        season_id,
                    ),
                )
                return season_id

            season_id = str(uuid.uuid4())
            connection.execute(
                """
                INSERT INTO seasons (
                    id, provider, external_id, competition_id, source_id,
                    source_date, name, start_year, end_year, import_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    season_id,
                    provider,
                    external_id,
                    competition_id,
                    source_id,
                    source_date,
                    name,
                    start_year,
                    end_year,
                    import_status,
                ),
            )
        return season_id

    def find_season_id(self, provider: str, external_id: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id FROM seasons WHERE provider = ? AND external_id = ?",
                (provider, external_id),
            ).fetchone()
        return row["id"] if row else None

    def set_season_import_status(self, season_id: str, status: str) -> None:
        if status not in {"importing", "ready", "failed"}:
            raise CatalogError("Estado de importação inválido.")
        with self._connect() as connection:
            result = connection.execute(
                "UPDATE seasons SET import_status = ? WHERE id = ?",
                (status, season_id),
            )
            if result.rowcount == 0:
                raise CatalogError("Temporada não encontrada.")

    def clear_season_memberships(self, season_id: str, source_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM fixtures WHERE season_id = ? AND source_id = ?",
                (season_id, source_id),
            )
            connection.execute(
                """
                DELETE FROM squad_memberships
                WHERE season_id = ? AND source_id = ?
                """,
                (season_id, source_id),
            )
            connection.execute(
                "DELETE FROM season_clubs WHERE season_id = ? AND source_id = ?",
                (season_id, source_id),
            )

    def add_club_to_season(
        self, season_id: str, club_id: str, source_id: str, source_date: str
    ) -> None:
        self._validate_entity(club_id, "club")
        if not source_date.strip():
            raise CatalogError("A data de importação do clube é obrigatória.")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO season_clubs (season_id, club_id, source_id, source_date)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (season_id, club_id, source_id)
                DO UPDATE SET source_date = excluded.source_date
                """,
                (season_id, club_id, source_id, source_date),
            )

    def add_squad_member(
        self,
        season_id: str,
        club_id: str,
        player_id: str,
        source_id: str,
        source_date: str,
        valid_from: str,
        position: str | None = None,
        shirt_number: int | None = None,
        valid_to: str | None = None,
        contract_start_date: str | None = None,
        contract_end_date: str | None = None,
    ) -> None:
        self._validate_entity(club_id, "club")
        self._validate_entity(player_id, "player")
        if not valid_from.strip() or not source_date.strip():
            raise CatalogError("O início do vínculo e a data da fonte são obrigatórios.")
        if any(
            value is not None and not _is_iso_date(value)
            for value in (contract_start_date, contract_end_date)
        ):
            raise CatalogError("Datas contratuais devem estar no formato AAAA-MM-DD.")
        if (
            contract_start_date is not None
            and contract_end_date is not None
            and contract_end_date < contract_start_date
        ):
            raise CatalogError("O fim do contrato não pode anteceder o início.")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO squad_memberships (
                    season_id, club_id, player_id, source_id, source_date, position,
                    shirt_number, valid_from, valid_to, contract_start_date,
                    contract_end_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (
                    season_id, club_id, player_id, source_id, valid_from
                ) DO UPDATE SET
                    source_date = excluded.source_date,
                    position = excluded.position,
                    shirt_number = excluded.shirt_number,
                    valid_to = excluded.valid_to,
                    contract_start_date = excluded.contract_start_date,
                    contract_end_date = excluded.contract_end_date
                """,
                (
                    season_id,
                    club_id,
                    player_id,
                    source_id,
                    source_date,
                    position,
                    shirt_number,
                    valid_from,
                    valid_to,
                    contract_start_date,
                    contract_end_date,
                ),
            )

    def add_fixture(
        self,
        season_id: str,
        provider: str,
        external_id: str,
        home_club_id: str,
        away_club_id: str,
        starting_at: str,
        round_external_id: str | None,
        source_id: str,
        source_date: str,
    ) -> str:
        if (
            not provider.strip()
            or not external_id.strip()
            or not starting_at.strip()
            or not source_date.strip()
            or home_club_id == away_club_id
        ):
            raise CatalogError("Dados da partida incompletos.")
        try:
            kickoff = datetime.fromisoformat(starting_at.replace("Z", "+00:00"))
        except ValueError as error:
            raise CatalogError("Horário de partida inválido.") from error
        if kickoff.tzinfo is None:
            kickoff = kickoff.replace(tzinfo=timezone.utc)
        normalized_start = (
            kickoff.astimezone(timezone.utc).isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )

        with self._connect() as connection:
            season = connection.execute(
                "SELECT 1 FROM seasons WHERE id = ?", (season_id,)
            ).fetchone()
            if season is None:
                raise CatalogError("Temporada da partida não encontrada.")
            for club_id in (home_club_id, away_club_id):
                club = connection.execute(
                    """
                    SELECT 1 FROM season_clubs
                    WHERE season_id = ? AND club_id = ? AND source_id = ?
                    """,
                    (season_id, club_id, source_id),
                ).fetchone()
                if club is None:
                    raise CatalogError("Clube da partida não pertence à temporada.")

            existing = connection.execute(
                "SELECT id FROM fixtures WHERE provider = ? AND external_id = ?",
                (provider, external_id),
            ).fetchone()
            fixture_id = existing["id"] if existing else str(uuid.uuid4())
            connection.execute(
                """
                INSERT INTO fixtures (
                    id, season_id, provider, external_id, home_club_id,
                    away_club_id, starting_at, round_external_id, source_id,
                    source_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider, external_id) DO UPDATE SET
                    season_id = excluded.season_id,
                    home_club_id = excluded.home_club_id,
                    away_club_id = excluded.away_club_id,
                    starting_at = excluded.starting_at,
                    round_external_id = excluded.round_external_id,
                    source_id = excluded.source_id,
                    source_date = excluded.source_date
                """,
                (
                    fixture_id,
                    season_id,
                    provider,
                    external_id,
                    home_club_id,
                    away_club_id,
                    normalized_start,
                    round_external_id,
                    source_id,
                    source_date,
                ),
            )
        return fixture_id

    def get_entity(self, entity_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            entity = connection.execute(
                "SELECT id, kind, name FROM world_entities WHERE id = ?",
                (entity_id,),
            ).fetchone()
            if entity is None:
                return None
            external_ids = connection.execute(
                """
                SELECT provider, external_id
                FROM external_ids WHERE entity_id = ?
                ORDER BY provider
                """,
                (entity_id,),
            ).fetchall()
            fields = connection.execute(
                """
                SELECT entity_values.field, entity_values.value_json,
                    entity_values.currency, entity_values.valid_from,
                    entity_values.valid_to, entity_values.origin,
                    entity_values.confidence, entity_values.source_date,
                    entity_values.last_checked, data_sources.name AS source,
                    data_sources.url AS source_url, data_sources.license
                FROM entity_values
                JOIN data_sources ON data_sources.id = entity_values.source_id
                WHERE entity_values.entity_id = ?
                ORDER BY entity_values.field, entity_values.valid_from
                """,
                (entity_id,),
            ).fetchall()
        return {
            "id": entity["id"],
            "kind": entity["kind"],
            "name": entity["name"],
            "external_ids": [dict(row) for row in external_ids],
            "fields": [
                {**dict(row), "value": json.loads(row["value_json"])}
                for row in fields
            ],
        }

    def list_season_clubs(self, season_id: str) -> list[dict[str, str]]:
        with self._connect() as connection:
            season = connection.execute(
                "SELECT 1 FROM seasons WHERE id = ? AND import_status = 'ready'",
                (season_id,),
            ).fetchone()
            if season is None:
                raise CatalogError("Temporada não encontrada.")
            rows = connection.execute(
                """
                SELECT DISTINCT world_entities.id, world_entities.name,
                    data_sources.name AS source, data_sources.license,
                    season_clubs.source_date
                FROM season_clubs
                JOIN world_entities ON world_entities.id = season_clubs.club_id
                JOIN data_sources ON data_sources.id = season_clubs.source_id
                WHERE season_clubs.season_id = ?
                ORDER BY world_entities.name
                """,
                (season_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_seasons(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT seasons.id, seasons.name, seasons.start_year, seasons.end_year,
                    seasons.source_date, world_entities.name AS competition,
                    data_sources.name AS source, data_sources.license
                FROM seasons
                JOIN world_entities ON world_entities.id = seasons.competition_id
                JOIN data_sources ON data_sources.id = seasons.source_id
                WHERE seasons.import_status = 'ready'
                ORDER BY seasons.start_year DESC, world_entities.name
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def list_fixtures(
        self, season_id: str, club_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            season = connection.execute(
                "SELECT 1 FROM seasons WHERE id = ? AND import_status = 'ready'",
                (season_id,),
            ).fetchone()
            if season is None:
                raise CatalogError("Temporada não encontrada.")
            if club_id is not None:
                club = connection.execute(
                    """
                    SELECT 1 FROM season_clubs
                    WHERE season_id = ? AND club_id = ?
                    """,
                    (season_id, club_id),
                ).fetchone()
                if club is None:
                    raise CatalogError("Clube não encontrado nesta temporada.")
            rows = connection.execute(
                """
                SELECT fixtures.id, fixtures.external_id, fixtures.starting_at,
                    fixtures.round_external_id, fixtures.home_club_id,
                    home.name AS home_club, fixtures.away_club_id,
                    away.name AS away_club, fixtures.source_date,
                    data_sources.name AS source, data_sources.license
                FROM fixtures
                JOIN world_entities AS home ON home.id = fixtures.home_club_id
                JOIN world_entities AS away ON away.id = fixtures.away_club_id
                JOIN data_sources ON data_sources.id = fixtures.source_id
                WHERE fixtures.season_id = ?
                    AND (? IS NULL OR fixtures.home_club_id = ?
                        OR fixtures.away_club_id = ?)
                ORDER BY fixtures.starting_at, fixtures.external_id
                """,
                (season_id, club_id, club_id, club_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_season(self, season_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT seasons.id, seasons.name, seasons.start_year, seasons.end_year,
                    seasons.provider, seasons.external_id, seasons.source_date,
                    world_entities.name AS competition
                FROM seasons
                JOIN world_entities ON world_entities.id = seasons.competition_id
                WHERE seasons.id = ? AND seasons.import_status = 'ready'
                """,
                (season_id,),
            ).fetchone()
        return dict(row) if row else None

    def has_club_in_season(self, season_id: str, club_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM season_clubs
                WHERE season_id = ? AND club_id = ?
                LIMIT 1
                """,
                (season_id, club_id),
            ).fetchone()
        return row is not None

    def list_squad(
        self, season_id: str, club_id: str, as_of_date: str | None = None
    ) -> list[dict[str, Any]]:
        membership_filter = ""
        parameters: tuple[str, ...] = (season_id, club_id)
        if as_of_date is not None:
            if not _is_iso_date(as_of_date):
                raise CatalogError("Data de consulta do elenco inválida.")
            membership_filter = (
                "AND squad_memberships.valid_from <= ? "
                "AND (squad_memberships.valid_to IS NULL "
                "OR squad_memberships.valid_to >= ?)"
            )
            parameters += (as_of_date, as_of_date)
        with self._connect() as connection:
            season = connection.execute(
                "SELECT 1 FROM seasons WHERE id = ? AND import_status = 'ready'",
                (season_id,),
            ).fetchone()
            if season is None:
                raise CatalogError("Temporada não encontrada.")
            club = connection.execute(
                """
                SELECT 1 FROM season_clubs
                WHERE season_id = ? AND club_id = ?
                """,
                (season_id, club_id),
            ).fetchone()
            if club is None:
                raise CatalogError("Clube não encontrado nesta temporada.")
            rows = connection.execute(
                f"""
                SELECT world_entities.id, world_entities.name,
                    squad_memberships.position, squad_memberships.shirt_number,
                    squad_memberships.valid_from, squad_memberships.valid_to,
                    squad_memberships.contract_start_date,
                    squad_memberships.contract_end_date,
                    data_sources.name AS source, data_sources.license,
                    squad_memberships.source_date
                FROM squad_memberships
                JOIN world_entities ON world_entities.id = squad_memberships.player_id
                JOIN data_sources ON data_sources.id = squad_memberships.source_id
                WHERE squad_memberships.season_id = ?
                    AND squad_memberships.club_id = ?
                    {membership_filter}
                ORDER BY squad_memberships.position, world_entities.name
                """,
                parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def list_market_candidates(
        self,
        season_id: str,
        excluded_club_id: str,
        as_of_date: str,
        query: str = "",
        limit: int = 50,
        player_id: str | None = None,
    ) -> dict[str, Any]:
        if not _is_iso_date(as_of_date):
            raise CatalogError("Data de consulta do mercado inválida.")
        if not 1 <= limit <= 100:
            raise CatalogError("Limite de atletas do mercado inválido.")
        if player_id is not None and (
            not isinstance(player_id, str) or not player_id.strip()
        ):
            raise CatalogError("ID de atleta inválido.")
        if not isinstance(query, str) or len(query) > 80:
            raise CatalogError("Busca do mercado deve ter até 80 caracteres.")
        with self._connect() as connection:
            season = connection.execute(
                "SELECT 1 FROM seasons WHERE id = ? AND import_status = 'ready'",
                (season_id,),
            ).fetchone()
            if season is None:
                raise CatalogError("Temporada não encontrada.")
            club = connection.execute(
                """
                SELECT 1 FROM season_clubs
                WHERE season_id = ? AND club_id = ?
                """,
                (season_id, excluded_club_id),
            ).fetchone()
            if club is None:
                raise CatalogError("Clube não encontrado nesta temporada.")
            rows = connection.execute(
                """
                SELECT squad_memberships.player_id, player.name AS player_name,
                    squad_memberships.club_id, club.name AS club_name,
                    squad_memberships.position, squad_memberships.shirt_number,
                    squad_memberships.contract_start_date,
                    squad_memberships.contract_end_date,
                    squad_memberships.source_date, data_sources.name AS source,
                    data_sources.license
                FROM squad_memberships
                JOIN world_entities AS player
                    ON player.id = squad_memberships.player_id
                JOIN world_entities AS club
                    ON club.id = squad_memberships.club_id
                JOIN data_sources ON data_sources.id = squad_memberships.source_id
                WHERE squad_memberships.season_id = ?
                    AND squad_memberships.club_id != ?
                    AND squad_memberships.valid_from <= ?
                    AND (
                        squad_memberships.valid_to IS NULL
                        OR squad_memberships.valid_to >= ?
                    )
                    AND (? IS NULL OR squad_memberships.player_id = ?)
                    AND NOT EXISTS (
                        SELECT 1 FROM squad_memberships AS own_membership
                        WHERE own_membership.season_id = squad_memberships.season_id
                            AND own_membership.club_id = ?
                            AND own_membership.player_id = squad_memberships.player_id
                            AND own_membership.valid_from <= ?
                            AND (
                                own_membership.valid_to IS NULL
                                OR own_membership.valid_to >= ?
                            )
                    )
                ORDER BY player.name, squad_memberships.source_date DESC,
                    club.name
                """,
                (
                    season_id,
                    excluded_club_id,
                    as_of_date,
                    as_of_date,
                    player_id,
                    player_id,
                    excluded_club_id,
                    as_of_date,
                    as_of_date,
                ),
            ).fetchall()

        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(row["player_id"], []).append(dict(row))
        normalized_query = _normalize_search_text(query.strip())
        results: list[dict[str, Any]] = []
        for memberships in grouped.values():
            club_ids = {membership["club_id"] for membership in memberships}
            if len(club_ids) != 1:
                continue
            membership = memberships[0]
            searchable = _normalize_search_text(
                " ".join(
                    (
                        membership["player_name"],
                        membership["club_name"],
                        membership["position"] or "",
                    )
                )
            )
            if normalized_query and normalized_query not in searchable:
                continue
            results.append(membership)
        results.sort(key=lambda player: (
            player["player_name"].casefold(),
            player["club_name"].casefold(),
        ))
        return {
            "players": results[:limit],
            "total": len(results),
            "limit": limit,
        }

    def list_squad_player_ids(
        self, season_id: str, club_id: str, as_of_date: str
    ) -> list[str]:
        if not _is_iso_date(as_of_date):
            raise CatalogError("Data de consulta do elenco inválida.")
        parsed_date = as_of_date
        with self._connect() as connection:
            season = connection.execute(
                "SELECT 1 FROM seasons WHERE id = ? AND import_status = 'ready'",
                (season_id,),
            ).fetchone()
            if season is None:
                raise CatalogError("Temporada não encontrada.")
            club = connection.execute(
                """
                SELECT 1 FROM season_clubs
                WHERE season_id = ? AND club_id = ?
                """,
                (season_id, club_id),
            ).fetchone()
            if club is None:
                raise CatalogError("Clube não encontrado nesta temporada.")
            rows = connection.execute(
                """
                SELECT DISTINCT player_id
                FROM squad_memberships
                WHERE season_id = ? AND club_id = ?
                    AND valid_from <= ?
                    AND (valid_to IS NULL OR valid_to >= ?)
                ORDER BY player_id
                """,
                (season_id, club_id, parsed_date, parsed_date),
            ).fetchall()
        return [row["player_id"] for row in rows]

    def has_entity(self, entity_id: str, kind: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM world_entities WHERE id = ? AND kind = ?",
                (entity_id, kind),
            ).fetchone()
        return row is not None

    def _validate_entity(self, entity_id: str, kind: str) -> None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT kind FROM world_entities WHERE id = ?", (entity_id,)
            ).fetchone()
        if row is None or row["kind"] != kind:
            raise CatalogError(f"Entidade {kind} inexistente.")
