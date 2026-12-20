import sqlite3
import tempfile
import unittest
from pathlib import Path

from world_catalog import CatalogError, WorldCatalogStore


class WorldCatalogStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.catalog = WorldCatalogStore(
            Path(self.temporary_directory.name) / "world.sqlite3"
        )
        self.source_id = self.catalog.register_source(
            "Open football source",
            "https://data.example.test",
            "Test license",
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_external_ids_preserve_entity_identity_across_updates(self) -> None:
        first_id = self.catalog.upsert_entity(
            "provider-a", "club", "club-17", "Clube Um"
        )
        updated_id = self.catalog.upsert_entity(
            "provider-a", "club", "club-17", "Clube Um Atualizado"
        )
        self.catalog.attach_external_id(
            first_id, "provider-b", "club", "team-92"
        )
        entity = self.catalog.get_entity(first_id)

        self.assertEqual(first_id, updated_id)
        self.assertEqual(entity["name"], "Clube Um Atualizado")
        self.assertEqual(
            {item["provider"] for item in entity["external_ids"]},
            {"provider-a", "provider-b"},
        )

    def test_field_values_keep_source_origin_and_validity(self) -> None:
        club_id = self.catalog.upsert_entity(
            "provider-a", "club", "club-17", "Clube Um"
        )
        self.catalog.record_field(
            club_id,
            "founded",
            1912,
            "1912-01-01",
            "REAL",
            self.source_id,
            "2026-12-01",
            "2026-12-19",
            confidence=1,
        )
        entity = self.catalog.get_entity(club_id)

        self.assertEqual(len(entity["fields"]), 1)
        self.assertEqual(
            entity["fields"][0],
            {
                "field": "founded",
                "value_json": "1912",
                "currency": None,
                "valid_from": "1912-01-01",
                "valid_to": None,
                "origin": "REAL",
                "confidence": 1.0,
                "source_date": "2026-12-01",
                "last_checked": "2026-12-19",
                "source": "Open football source",
                "source_url": "https://data.example.test",
                "license": "Test license",
                "value": 1912,
            },
        )

    def test_source_license_versions_keep_distinct_provenance(self) -> None:
        with sqlite3.connect(self.catalog.database_path) as connection:
            connection.execute("DROP INDEX idx_data_sources_name_url")
            connection.execute(
                """
                CREATE UNIQUE INDEX idx_data_sources_name_url
                ON data_sources(name, url)
                """
            )
        migrated_catalog = WorldCatalogStore(self.catalog.database_path)
        updated_license_id = migrated_catalog.register_source(
            "Open football source",
            "https://data.example.test",
            "Updated test license",
        )
        repeated_license_id = migrated_catalog.register_source(
            "Open football source",
            "https://data.example.test",
            "Test license",
        )

        self.assertNotEqual(self.source_id, updated_license_id)
        self.assertEqual(self.source_id, repeated_license_id)

    def test_season_squad_links_club_and_player_without_fake_fields(self) -> None:
        competition_id = self.catalog.upsert_entity(
            "provider-a", "competition", "serie-c", "Série C"
        )
        source_date = "2026-12-19"
        season_id = self.catalog.upsert_season(
            "provider-a", "season-2026", competition_id, "2026", 2026, 2026,
            self.source_id, source_date,
        )
        repeated_season_id = self.catalog.upsert_season(
            "provider-a", "season-2026", competition_id, "2026", 2026, 2026,
            self.source_id, source_date,
        )
        club_id = self.catalog.upsert_entity(
            "provider-a", "club", "club-17", "Clube Um"
        )
        player_id = self.catalog.upsert_entity(
            "provider-a", "player", "player-42", "Atleta Um"
        )
        self.catalog.add_club_to_season(
            season_id, club_id, self.source_id, source_date
        )
        self.catalog.add_squad_member(
            season_id,
            club_id,
            player_id,
            self.source_id,
            source_date,
            "2026-01-01",
            position="Atacante",
            shirt_number=9,
        )

        squad = self.catalog.list_squad(season_id, club_id)
        self.assertEqual(season_id, repeated_season_id)
        self.assertEqual([club_id], [club["id"] for club in self.catalog.list_season_clubs(season_id)])
        self.assertEqual(squad[0]["id"], player_id)
        self.assertEqual(squad[0]["shirt_number"], 9)
        self.assertEqual(self.catalog.get_entity(player_id)["fields"], [])

    def test_squad_queries_respect_membership_dates(self) -> None:
        competition_id = self.catalog.upsert_entity(
            "provider-a", "competition", "serie-c", "Série C"
        )
        season_id = self.catalog.upsert_season(
            "provider-a", "season-2026", competition_id, "2026", 2026, 2026,
            self.source_id, "2026-01-01",
        )
        club_id = self.catalog.upsert_entity(
            "provider-a", "club", "club-17", "Clube Um"
        )
        player_id = self.catalog.upsert_entity(
            "provider-a", "player", "player-42", "Atleta Um"
        )
        self.catalog.add_club_to_season(
            season_id, club_id, self.source_id, "2026-01-01"
        )
        self.catalog.add_squad_member(
            season_id,
            club_id,
            player_id,
            self.source_id,
            "2026-01-01",
            "2026-02-01",
            valid_to="2026-12-31",
        )

        self.assertEqual(
            self.catalog.list_squad_player_ids(season_id, club_id, "2026-01-31"),
            [],
        )
        self.assertEqual(
            self.catalog.list_squad_player_ids(season_id, club_id, "2026-02-01"),
            [player_id],
        )

    def test_market_lists_active_players_from_unambiguous_other_clubs(self) -> None:
        competition_id = self.catalog.upsert_entity(
            "provider-a", "competition", "serie-a", "Série A"
        )
        season_id = self.catalog.upsert_season(
            "provider-a", "season-market", competition_id, "2026", 2026, 2026,
            self.source_id, "2026-01-01",
        )
        own_club = self.catalog.upsert_entity(
            "provider-a", "club", "santos", "Santos"
        )
        other_club = self.catalog.upsert_entity(
            "provider-a", "club", "sao-paulo", "São Paulo"
        )
        another_club = self.catalog.upsert_entity(
            "provider-a", "club", "corinthians", "Corinthians"
        )
        for club_id in (own_club, other_club, another_club):
            self.catalog.add_club_to_season(
                season_id, club_id, self.source_id, "2026-01-01"
            )
        target = self.catalog.upsert_entity(
            "provider-a", "player", "target-1", "Atleta Alvo"
        )
        own_player = self.catalog.upsert_entity(
            "provider-a", "player", "own-1", "Atleta do Santos"
        )
        expired_player = self.catalog.upsert_entity(
            "provider-a", "player", "expired-1", "Atleta Antigo"
        )
        ambiguous_player = self.catalog.upsert_entity(
            "provider-a", "player", "ambiguous-1", "Atleta Ambíguo"
        )
        for player_id, club_id, valid_to in (
            (target, other_club, None),
            (own_player, own_club, None),
            (expired_player, other_club, "2026-01-02"),
            (ambiguous_player, other_club, None),
            (ambiguous_player, another_club, None),
        ):
            self.catalog.add_squad_member(
                season_id,
                club_id,
                player_id,
                self.source_id,
                "2026-01-01",
                "2026-01-01",
                position="Atacante",
                valid_to=valid_to,
                contract_start_date="2026-01-01",
                contract_end_date=(
                    "2026-12-31" if player_id == target else valid_to
                ),
            )

        results = self.catalog.list_market_candidates(
            season_id, own_club, "2026-01-03", query="sao paulo"
        )
        all_results = self.catalog.list_market_candidates(
            season_id, own_club, "2026-01-03", limit=100
        )

        self.assertEqual(results["total"], 1)
        self.assertEqual(results["players"][0]["player_id"], target)
        self.assertEqual(results["players"][0]["club_name"], "São Paulo")
        self.assertEqual(results["players"][0]["license"], "Test license")
        self.assertEqual(
            results["players"][0]["contract_end_date"], "2026-12-31"
        )
        self.assertEqual(
            {player["player_id"] for player in all_results["players"]},
            {target},
        )

    def test_ratings_require_bounds_confidence_and_verified_provenance(self) -> None:
        player_id = self.catalog.upsert_entity(
            "provider-a", "player", "player-42", "Atleta Um"
        )
        with self.assertRaisesRegex(CatalogError, "inteiro de 1 a 100"):
            self.catalog.record_field(
                player_id,
                "stamina_rating",
                101,
                "2026-01-01",
                "REAL",
                self.source_id,
                "2026-01-01",
                "2026-01-02",
                confidence=0.95,
            )
        with self.assertRaisesRegex(CatalogError, "confiança explícita"):
            self.catalog.record_field(
                player_id,
                "stamina_rating",
                82,
                "2026-01-01",
                "REAL",
                self.source_id,
                "2026-01-01",
                "2026-01-02",
            )

        self.catalog.record_field(
            player_id,
            "stamina_rating",
            65,
            "2025-01-01",
            "REAL",
            self.source_id,
            "2025-01-01",
            "2025-01-02",
            confidence=0.89,
        )
        self.assertIsNone(
            self.catalog.get_verified_player_rating(
                player_id, "stamina_rating", "2026-01-01"
            )
        )

        self.catalog.record_field(
            player_id,
            "stamina_rating",
            82,
            "2026-01-01",
            "REAL",
            self.source_id,
            "2026-01-01",
            "2026-01-02",
            confidence=0.95,
        )

        rating = self.catalog.get_verified_player_rating(
            player_id, "stamina_rating", "2026-01-02"
        )
        future_rating = self.catalog.get_verified_player_rating(
            player_id, "stamina_rating", "2025-12-31"
        )
        self.assertIsNotNone(rating)
        self.assertEqual(rating["value"], 82)
        self.assertEqual(rating["origin"], "REAL")
        self.assertEqual(rating["license"], "Test license")
        self.assertIsNone(future_rating)

    def test_explicitly_unlicensed_rating_is_never_verified(self) -> None:
        player_id = self.catalog.upsert_entity(
            "provider-a", "player", "player-licensed-check", "Atleta Sem Licença"
        )
        unlicensed_source_id = self.catalog.register_source(
            "Unlicensed source",
            "https://data.example.test/unlicensed",
            "Unlicensed; no license",
        )
        self.catalog.record_field(
            player_id,
            "finishing_rating",
            90,
            "2026-01-01",
            "REAL",
            unlicensed_source_id,
            "2026-01-01",
            "2026-01-02",
            confidence=0.99,
        )

        self.assertIsNone(
            self.catalog.get_verified_player_rating(
                player_id, "finishing_rating", "2026-01-02"
            )
        )

    def test_rejects_unknown_origins_and_conflicting_external_ids(self) -> None:
        club_id = self.catalog.upsert_entity(
            "provider-a", "club", "club-17", "Clube Um"
        )
        other_club_id = self.catalog.upsert_entity(
            "provider-a", "club", "club-18", "Clube Dois"
        )
        with self.assertRaisesRegex(CatalogError, "REAL, ESTIMATED ou SIMULATED"):
            self.catalog.record_field(
                club_id,
                "capacity",
                1000,
                "2026-01-01",
                "VERIFIED",
                self.source_id,
                "2026-01-01",
                "2026-12-19",
            )
        with self.assertRaisesRegex(CatalogError, "já está associado"):
            self.catalog.attach_external_id(
                other_club_id, "provider-a", "club", "club-17"
            )


if __name__ == "__main__":
    unittest.main()
