import tempfile
import unittest
from pathlib import Path
from urllib.request import Request

from sportmonks_import import SportmonksClient, SportmonksError, SportmonksImporter
from world_catalog import WorldCatalogStore


class FakeSportmonksClient:
    leagues = [
        {"id": 10, "name": "Campeonato Brasileiro Série A"},
        {"id": 20, "name": "Campeonato Brasileiro Série B"},
        {"id": 30, "name": "Campeonato Brasileiro Série C"},
    ]

    def __init__(self) -> None:
        self.empty_squad_division: str | None = None
        self.empty_fixtures = False
        self.fixture_query: dict[str, str] | None = None
        self.squad_query: dict[str, str] | None = None

    def get_all(self, path: str, params: dict[str, str] | None = None):
        if path == "leagues/countries/5":
            return self.leagues
        if path == "seasons/search/2026":
            return [
                {"id": 110 + index * 10, "league_id": 10 + index * 10,
                 "starting_at": "2026-01-01"}
                for index in range(3)
            ]
        if path.startswith("teams/seasons/"):
            season_id = int(path.rsplit("/", 1)[1])
            division_index = (season_id - 110) // 10
            return [
                {
                    "id": 1000 + division_index * 10 + team_index,
                    "name": f"Clube {division_index}-{team_index}",
                }
                for team_index in range(2)
            ]
        if path.startswith("squads/teams/"):
            self.squad_query = params
            team_id = int(path.rsplit("/", 1)[1])
            division_index = (team_id - 1000) // 10
            team_index = (team_id - 1000) % 10
            division = chr(ord("A") + division_index)
            if division == self.empty_squad_division:
                return []
            return [{
                "player_id": 2000 + team_id,
                "player": {
                    "id": 2000 + team_id,
                    "name": f"Atleta {division}-{team_index}",
                    "date_of_birth": "2000-01-01",
                    "nationality": {"id": 5, "name": "Brazil"},
                },
                "start": "2026-01-01",
                "end": "2026-12-31" if team_index == 0 else None,
                "position": {"name": "Atacante"},
                "jersey_number": 9,
            }]
        if path == "fixtures":
            if self.empty_fixtures:
                return []
            self.fixture_query = params
            season_id = int((params or {})["filters"].split(":")[1])
            division_index = (season_id - 110) // 10
            home_id = 1000 + division_index * 10
            away_id = home_id + 1
            return [{
                "id": 5000 + division_index,
                "season_id": season_id,
                "starting_at": "2026-03-02 19:00:00",
                "round_id": 1,
                "participants": [
                    {"id": home_id, "meta": {"location": "home"}},
                    {"id": away_id, "meta": {"location": "away"}},
                ],
                "scores": [{"score": {"goals": 5}}],
            }]
        raise AssertionError(f"Unexpected list endpoint: {path}")

    def get_object(self, path: str):
        season_id = int(path.rsplit("/", 1)[1])
        division_index = (season_id - 110) // 10
        return {
            "id": season_id,
            "league_id": 10 + division_index * 10,
            "name": "2026",
            "starting_at": "2026-01-01",
            "ending_at": "2026-12-31",
        }


class SportmonksClientTests(unittest.TestCase):
    def test_sends_token_in_authorization_header(self) -> None:
        captured: list[Request] = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b'{"data": {"id": 1}}'

        def opener(request: Request, timeout: int):
            captured.append(request)
            return Response()

        client = SportmonksClient("private-token", opener)
        client.get_json("seasons/2026")

        self.assertEqual(captured[0].get_header("Authorization"), "private-token")
        self.assertNotIn("private-token", captured[0].full_url)

    def test_rejects_missing_api_token(self) -> None:
        with self.assertRaisesRegex(SportmonksError, "SPORTMONKS_API_TOKEN"):
            SportmonksClient("")


class SportmonksImporterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.catalog = WorldCatalogStore(
            Path(self.temporary_directory.name) / "world.sqlite3"
        )
        self.client = FakeSportmonksClient()
        self.importer = SportmonksImporter(
            self.client, self.catalog, "Test license"
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_imports_all_divisions_with_source_provenance(self) -> None:
        imported = self.importer.import_brazilian_seasons("5", 2026)
        seasons = self.catalog.list_seasons()

        self.assertEqual([row["division"] for row in imported], ["A", "B", "C"])
        self.assertTrue(all(row["fixtures"] == 1 for row in imported))
        self.assertEqual(
            self.client.fixture_query,
            {"filters": "fixtureSeasons:130", "include": "participants"},
        )
        self.assertEqual(
            self.client.squad_query,
            {"include": "player.nationality;position"},
        )
        self.assertEqual(len(seasons), 3)
        self.assertTrue(all(row["source"] == "Sportmonks Football API" for row in seasons))
        self.assertTrue(all(row["license"] == "Test license" for row in seasons))
        for season in seasons:
            clubs = self.catalog.list_season_clubs(season["id"])
            self.assertEqual(len(clubs), 2)
            squad = self.catalog.list_squad(season["id"], clubs[0]["id"])
            self.assertEqual(len(squad), 1)
            self.assertEqual(squad[0]["source"], "Sportmonks Football API")
            self.assertEqual(squad[0]["contract_start_date"], "2026-01-01")
            self.assertEqual(squad[0]["contract_end_date"], "2026-12-31")
            squad_with_unknown_end = self.catalog.list_squad(
                season["id"], clubs[1]["id"]
            )
            self.assertIsNone(squad_with_unknown_end[0]["contract_end_date"])
            player_entity = self.catalog.get_entity(squad[0]["id"])
            player_fields = {
                field["field"]: field["value"]
                for field in player_entity["fields"]
            }
            self.assertEqual(player_fields["nationality_id"], 5)
            self.assertEqual(player_fields["nationality"], "Brazil")
            fixtures = self.catalog.list_fixtures(season["id"])
            self.assertEqual(len(fixtures), 1)
            club_names = {club["name"] for club in clubs}
            self.assertIn(fixtures[0]["home_club"], club_names)
            self.assertIn(fixtures[0]["away_club"], club_names)
            self.assertNotIn("scores", fixtures[0])

    def test_failed_import_is_hidden_and_can_be_retried(self) -> None:
        self.client.empty_squad_division = "B"
        with self.assertRaisesRegex(SportmonksError, "não retornou atletas"):
            self.importer.import_brazilian_seasons("5", 2026)
        self.assertEqual(self.catalog.list_seasons(), [])

        self.client.empty_squad_division = None
        imported = self.importer.import_brazilian_seasons("5", 2026)
        self.assertEqual(len(imported), 3)
        self.assertEqual(len(self.catalog.list_seasons()), 3)
        for season in self.catalog.list_seasons():
            self.assertEqual(len(self.catalog.list_season_clubs(season["id"])), 2)

    def test_requires_unambiguous_coverage_before_importing(self) -> None:
        self.client.leagues = self.client.leagues[:2]
        with self.assertRaisesRegex(SportmonksError, "Série C"):
            self.importer.import_brazilian_seasons("5", 2026)
        self.assertEqual(self.catalog.list_seasons(), [])

    def test_refuses_to_publish_season_without_dated_fixtures(self) -> None:
        self.client.empty_fixtures = True
        with self.assertRaisesRegex(SportmonksError, "nenhum jogo"):
            self.importer.import_brazilian_seasons("5", 2026)
        self.assertEqual(self.catalog.list_seasons(), [])


if __name__ == "__main__":
    unittest.main()
