from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import date, datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from typing import Any, Callable

from world_catalog import CatalogError, WorldCatalogStore


BASE_URL = "https://api.sportmonks.com/v3/football"
PROVIDER = "sportmonks"
PROVIDER_URL = "https://api.sportmonks.com/v3/football"
DIVISIONS = ("A", "B", "C")


class SportmonksError(Exception):
    pass


class SportmonksClient:
    def __init__(
        self,
        api_token: str,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        if not api_token.strip():
            raise SportmonksError("Configure SPORTMONKS_API_TOKEN no servidor.")
        self._api_token = api_token.strip()
        self._opener = opener

    def get_json(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        query = urlencode(params or {})
        url = f"{BASE_URL}/{path.lstrip('/')}"
        if query:
            url = f"{url}?{query}"
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "Authorization": self._api_token,
                "User-Agent": "ModoCarreira/1.0",
            },
        )
        try:
            with self._opener(request, timeout=25) as response:
                payload = json.loads(response.read())
        except HTTPError as error:
            raise SportmonksError(
                f"Sportmonks respondeu HTTP {error.code}."
            ) from error
        except (URLError, TimeoutError) as error:
            raise SportmonksError("Não foi possível conectar à API Sportmonks.") from error
        except json.JSONDecodeError as error:
            raise SportmonksError("Sportmonks retornou JSON inválido.") from error
        if not isinstance(payload, dict) or "data" not in payload:
            raise SportmonksError("Resposta Sportmonks sem o campo data.")
        return payload

    def get_object(self, path: str) -> dict[str, Any]:
        data = self.get_json(path).get("data")
        if not isinstance(data, dict):
            raise SportmonksError(f"Resposta inválida ao consultar {path}.")
        return data

    def get_all(
        self, path: str, params: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for page in range(1, 101):
            payload = self.get_json(
                path,
                {**(params or {}), "page": str(page), "per_page": "50"},
            )
            data = payload["data"]
            if isinstance(data, dict):
                return [data]
            if not isinstance(data, list) or any(
                not isinstance(item, dict) for item in data
            ):
                raise SportmonksError(f"Lista inválida ao consultar {path}.")
            rows.extend(data)
            pagination = payload.get("pagination")
            if not isinstance(pagination, dict) or not pagination.get("has_more"):
                return rows
        raise SportmonksError(f"Paginação excedeu o limite ao consultar {path}.")


class SportmonksImporter:
    def __init__(
        self,
        client: SportmonksClient,
        catalog: WorldCatalogStore,
        license_name: str,
    ) -> None:
        if not license_name.strip():
            raise SportmonksError(
                "Informe o nome/licença dos dados em SPORTMONKS_DATA_LICENSE."
            )
        self.client = client
        self.catalog = catalog
        self.source_id = catalog.register_source(
            "Sportmonks Football API", PROVIDER_URL, license_name
        )
        self.source_date = datetime.now(timezone.utc).date().isoformat()

    def import_brazilian_seasons(
        self, country_id: str, year: int
    ) -> list[dict[str, Any]]:
        leagues = self.client.get_all(f"leagues/countries/{country_id}")
        seasons = self.client.get_all(f"seasons/search/{year}")
        selections: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

        for division in DIVISIONS:
            league = self._find_league(leagues, division)
            season = self._find_season(seasons, league["id"], year, division)
            selections.append((division, league, season))

        imported: list[dict[str, Any]] = []
        importing_ids: list[str] = []
        try:
            for division, league, season in selections:
                season_id = str(season["id"])
                existing_id = self.catalog.find_season_id(PROVIDER, season_id)
                if existing_id and self.catalog.get_season(existing_id):
                    raise SportmonksError(
                        f"Série {division} {year} já foi importada; saves existentes "
                        "não serão sobrescritos."
                    )
                result = self._import_season(
                    division, league, season, year
                )
                importing_ids.append(result["season_id"])
                imported.append(result)
            for season_id in importing_ids:
                self.catalog.set_season_import_status(season_id, "ready")
        except (CatalogError, SportmonksError, sqlite3.Error):
            for season_id in importing_ids:
                self.catalog.set_season_import_status(season_id, "failed")
            raise
        return imported

    def _import_season(
        self,
        division: str,
        league: dict[str, Any],
        season_summary: dict[str, Any],
        year: int,
    ) -> dict[str, Any]:
        season_external_id = str(season_summary["id"])
        season = self.client.get_object(f"seasons/{season_external_id}")
        if str(season.get("league_id")) != str(league["id"]):
            raise SportmonksError(f"Série {division}: temporada ligada à liga errada.")
        if not str(season.get("starting_at", "")).startswith(str(year)):
            raise SportmonksError(f"Série {division}: ano da temporada não confere.")

        competition_name = str(league.get("name") or f"Brasileirão Série {division}")
        competition_id = self.catalog.upsert_entity(
            PROVIDER, "competition", str(league["id"]), competition_name
        )
        start = str(season.get("starting_at") or year)
        self._record_field(competition_id, "name", competition_name, start)
        season_id = self.catalog.upsert_season(
            PROVIDER,
            season_external_id,
            competition_id,
            str(season.get("name") or year),
            year,
            year,
            self.source_id,
            self.source_date,
            "importing",
        )
        try:
            self.catalog.clear_season_memberships(season_id, self.source_id)
            return self._populate_season(division, season, year, season_id)
        except (CatalogError, SportmonksError, sqlite3.Error):
            self.catalog.set_season_import_status(season_id, "failed")
            raise

    def _populate_season(
        self,
        division: str,
        season: dict[str, Any],
        year: int,
        season_id: str,
    ) -> dict[str, Any]:
        season_external_id = str(season["id"])
        start = str(season.get("starting_at") or year)
        teams = self.client.get_all(f"teams/seasons/{season_external_id}")
        if not teams:
            raise SportmonksError(f"Série {division} {year}: nenhum clube retornado.")

        player_count = 0
        club_ids_by_external_id: dict[str, str] = {}
        for team in teams:
            team_external_id = team.get("id")
            team_name = team.get("name")
            if team_external_id is None or not isinstance(team_name, str) or not team_name:
                raise SportmonksError(f"Série {division}: resposta de clube incompleta.")
            club_id = self.catalog.upsert_entity(
                PROVIDER, "club", str(team_external_id), team_name
            )
            club_ids_by_external_id[str(team_external_id)] = club_id
            self._record_field(club_id, "name", team_name, start)
            self._record_field(club_id, "short_code", team.get("short_code"), start)
            self._record_field(
                club_id,
                "founded",
                team.get("founded"),
                str(team.get("founded") or start),
            )
            self.catalog.add_club_to_season(
                season_id, club_id, self.source_id, self.source_date
            )

            memberships = self.client.get_all(
                f"squads/teams/{team_external_id}",
                {"include": "player.nationality;position"},
            )
            team_player_count = self._import_squad(
                memberships, season, year, season_id, club_id
            )
            if team_player_count == 0:
                raise SportmonksError(
                    f"{team_name}: a API não retornou atletas vinculados à temporada."
                )
            player_count += team_player_count

        fixtures = self.client.get_all(
            "fixtures",
            {
                "filters": f"fixtureSeasons:{season_external_id}",
                "include": "participants",
            },
        )
        fixture_count, ignored_fixture_count = self._import_fixtures(
            fixtures,
            season_external_id,
            season_id,
            club_ids_by_external_id,
        )
        if fixture_count == 0:
            raise SportmonksError(
                f"Série {division} {year}: nenhum jogo com data e participantes disponível."
            )

        return {
            "division": division,
            "season_id": season_id,
            "season_name": str(season.get("name") or year),
            "clubs": len(teams),
            "squad_memberships": player_count,
            "fixtures": fixture_count,
            "ignored_fixtures": ignored_fixture_count,
        }

    def _import_fixtures(
        self,
        fixtures: list[dict[str, Any]],
        season_external_id: str,
        season_id: str,
        club_ids_by_external_id: dict[str, str],
    ) -> tuple[int, int]:
        imported = 0
        ignored = 0
        for fixture in fixtures:
            if fixture.get("placeholder") is True:
                ignored += 1
                continue
            fixture_external_id = fixture.get("id")
            fixture_season_id = fixture.get("season_id")
            if fixture_external_id is None or (
                fixture_season_id is not None
                and str(fixture_season_id) != season_external_id
            ):
                raise SportmonksError("Partida com ID ou temporada inválida.")
            starting_at = fixture.get("starting_at")
            if not isinstance(starting_at, str) or not starting_at:
                ignored += 1
                continue
            participants = fixture.get("participants")
            if (
                not isinstance(participants, list)
                or len(participants) != 2
                or any(not isinstance(item, dict) for item in participants)
            ):
                raise SportmonksError(
                    f"Partida {fixture_external_id}: participantes incompletos."
                )
            clubs_by_location: dict[str, str] = {}
            for participant in participants:
                meta = participant.get("meta")
                location = meta.get("location") if isinstance(meta, dict) else None
                external_club_id = participant.get("id")
                if (
                    location not in {"home", "away"}
                    or external_club_id is None
                    or location in clubs_by_location
                ):
                    raise SportmonksError(
                        f"Partida {fixture_external_id}: mandante/visitante inválido."
                    )
                club_id = club_ids_by_external_id.get(str(external_club_id))
                if club_id is None:
                    raise SportmonksError(
                        f"Partida {fixture_external_id}: clube não pertence ao elenco importado."
                    )
                clubs_by_location[location] = club_id

            round_id = fixture.get("round_id")
            self.catalog.add_fixture(
                season_id,
                PROVIDER,
                str(fixture_external_id),
                clubs_by_location["home"],
                clubs_by_location["away"],
                self._normalize_kickoff(starting_at),
                str(round_id) if round_id is not None else None,
                self.source_id,
                self.source_date,
            )
            imported += 1
        return imported, ignored

    @staticmethod
    def _normalize_kickoff(value: str) -> str:
        try:
            kickoff = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise SportmonksError("Partida com horário inválido.") from error
        if kickoff.tzinfo is None:
            kickoff = kickoff.replace(tzinfo=timezone.utc)
        return (
            kickoff.astimezone(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )

    def _import_squad(
        self,
        memberships: list[dict[str, Any]],
        season: dict[str, Any],
        year: int,
        season_id: str,
        club_id: str,
    ) -> int:
        season_start = str(season.get("starting_at") or year)
        season_end = str(season.get("ending_at") or "")
        imported = 0
        for membership in memberships:
            player_data = membership.get("player")
            player_external_id = membership.get("player_id")
            if player_external_id is None and isinstance(player_data, dict):
                player_external_id = player_data.get("id")
            if player_external_id is None:
                raise SportmonksError("Vínculo de elenco sem ID de atleta.")
            player_external_id = str(player_external_id)
            if not isinstance(player_data, dict):
                player_data = self.client.get_object(f"players/{player_external_id}")

            valid_from = membership.get("start")
            valid_to = membership.get("end")
            if not isinstance(valid_from, str) or not valid_from:
                continue
            try:
                valid_from = date.fromisoformat(valid_from).isoformat()
            except ValueError as error:
                raise SportmonksError("Data inicial de contrato inválida.") from error
            if valid_to == "":
                valid_to = None
            if valid_to is not None:
                if not isinstance(valid_to, str):
                    raise SportmonksError("Data final de contrato inválida.")
                try:
                    valid_to = date.fromisoformat(valid_to).isoformat()
                except ValueError as error:
                    raise SportmonksError(
                        "Data final de contrato inválida."
                    ) from error
            if valid_to and valid_to < season_start:
                continue
            if season_end and valid_from > season_end:
                continue

            player_name = player_data.get("display_name") or player_data.get("name")
            entity_name = (
                player_name if isinstance(player_name, str) and player_name else "Não disponível"
            )
            player_id = self.catalog.upsert_entity(
                PROVIDER, "player", player_external_id, entity_name
            )
            if player_name:
                self._record_field(player_id, "name", player_name, season_start)
            birth_date = player_data.get("date_of_birth")
            self._record_field(
                player_id,
                "date_of_birth",
                birth_date,
                str(birth_date or season_start),
            )
            nationality = player_data.get("nationality")
            nationality_id = player_data.get("nationality_id")
            nationality_name = None
            if isinstance(nationality, dict):
                nationality_id = nationality.get("id", nationality_id)
                nationality_name = nationality.get("name")
            elif isinstance(nationality, str):
                nationality_name = nationality
            if isinstance(nationality_id, int) and not isinstance(nationality_id, bool):
                self._record_field(
                    player_id, "nationality_id", nationality_id, season_start
                )
            if isinstance(nationality_name, str) and nationality_name.strip():
                self._record_field(
                    player_id, "nationality", nationality_name, season_start
                )
            self._record_field(player_id, "height", player_data.get("height"), self.source_date)
            self._record_field(player_id, "weight", player_data.get("weight"), self.source_date)

            position = membership.get("position")
            if isinstance(position, dict):
                position = position.get("name")
            elif position is not None:
                position = str(position)
            shirt_number = membership.get("jersey_number")
            if not isinstance(shirt_number, int):
                shirt_number = None
            self.catalog.add_squad_member(
                season_id,
                club_id,
                player_id,
                self.source_id,
                self.source_date,
                valid_from,
                position=position if isinstance(position, str) else None,
                shirt_number=shirt_number,
                valid_to=valid_to if isinstance(valid_to, str) else None,
                contract_start_date=valid_from,
                contract_end_date=valid_to if isinstance(valid_to, str) else None,
            )
            imported += 1
        return imported

    def _record_field(
        self, entity_id: str, field: str, value: Any, valid_from: str
    ) -> None:
        if value is None or not valid_from:
            return
        self.catalog.record_field(
            entity_id,
            field,
            value,
            valid_from,
            "REAL",
            self.source_id,
            self.source_date,
            self.source_date,
        )

    @staticmethod
    def _normalize(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value)
        return normalized.encode("ascii", "ignore").decode("ascii").lower()

    @classmethod
    def _find_league(
        cls, leagues: list[dict[str, Any]], division: str
    ) -> dict[str, Any]:
        pattern = re.compile(rf"\bserie\s*{division.lower()}\b")
        matches = [
            league
            for league in leagues
            if isinstance(league.get("name"), str)
            and pattern.search(cls._normalize(league["name"]))
            and not any(
                label in cls._normalize(league["name"])
                for label in ("women", "feminino", "feminina")
            )
        ]
        if len(matches) != 1:
            names = ", ".join(str(item.get("name", "?")) for item in matches) or "nenhuma"
            raise SportmonksError(
                f"Série {division}: esperado um campeonato, encontrados {len(matches)} ({names})."
            )
        return matches[0]

    @classmethod
    def _find_season(
        cls,
        seasons: list[dict[str, Any]],
        league_id: Any,
        year: int,
        division: str,
    ) -> dict[str, Any]:
        matches = [
            season
            for season in seasons
            if str(season.get("league_id")) == str(league_id)
            and (
                str(season.get("starting_at", "")).startswith(str(year))
                or cls._normalize(str(season.get("name", ""))) == str(year)
            )
        ]
        if len(matches) != 1:
            raise SportmonksError(
                f"Série {division} {year}: temporada não encontrada de forma única."
            )
        return matches[0]
