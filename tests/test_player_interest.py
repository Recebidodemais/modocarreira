import unittest

from player_interest import (
    evaluate_player_interest,
    european_career_signal,
    player_market_preferences,
)


class PlayerInterestTests(unittest.TestCase):
    def test_preferences_are_stable_per_save_and_player(self) -> None:
        first = player_market_preferences("save-seed", "player-1")

        self.assertEqual(
            first, player_market_preferences("save-seed", "player-1")
        )
        self.assertNotEqual(
            first, player_market_preferences("another-seed", "player-1")
        )

    def test_brazilian_peak_age_uses_european_ambition_prior(self) -> None:
        ordinary = player_market_preferences(
            "save-seed", "player-1", nationality="Argentina", age=27
        )
        brazilian = player_market_preferences(
            "save-seed", "player-1", nationality="Brasil", age=27
        )

        self.assertGreaterEqual(brazilian["europe_ambition"], 0.65)
        self.assertGreaterEqual(
            brazilian["europe_ambition"],
            ordinary["europe_ambition"],
        )

    def test_european_career_signal_requires_brazilian_peak_age_and_high_level(self) -> None:
        preferences = player_market_preferences(
            "save-seed", "player-1", nationality="Brasil", age=26
        )
        signal = european_career_signal(
            preferences, "Brasil", 26, 78.0, "SIMULATED"
        )

        self.assertIsNotNone(signal)
        self.assertEqual(signal["origin"], "SIMULATED")
        self.assertEqual(signal["confidence"], "BAIXA")
        self.assertIsNone(
            european_career_signal(
                preferences, "Brasil", 26, 71.9, "SIMULATED"
            )
        )
        self.assertIsNone(
            european_career_signal(
                preferences, "Argentina", 26, 78.0, "SIMULATED"
            )
        )
        self.assertIsNone(
            european_career_signal(
                preferences, "Brasil", 30, 78.0, "SIMULATED"
            )
        )

    def test_stronger_project_and_position_opportunity_improve_interest(self) -> None:
        preferences = {
            "ambition": 0.5,
            "stability": 0.3,
            "europe_ambition": 0.5,
            "return_home_affinity": 0.5,
        }
        favorable = evaluate_player_interest(
            preferences, 70, 60, 1, 4
        )
        challenging = evaluate_player_interest(
            {**preferences, "stability": 0.9}, 40, 70, 6, 2
        )

        self.assertEqual(favorable["status"], "FAVORÁVEL")
        self.assertEqual(challenging["status"], "DESAFIADOR")
        self.assertEqual(favorable["confidence"], "BAIXA")
        self.assertTrue(favorable["limitations"])

    def test_brazilian_europe_factor_requires_known_destination_and_age(self) -> None:
        preferences = {
            "ambition": 0.5,
            "stability": 0.5,
            "europe_ambition": 0.8,
            "return_home_affinity": 0.5,
        }
        european = evaluate_player_interest(
            preferences,
            None,
            None,
            None,
            None,
            nationality="Brasileiro",
            age=26,
            destination_region="EU",
        )
        unknown_destination = evaluate_player_interest(
            preferences,
            None,
            None,
            None,
            None,
            nationality="Brasileiro",
            age=26,
        )

        self.assertIn(
            "Ambição europeia simulada pesa mais para este perfil brasileiro no auge.",
            european["factors"],
        )
        self.assertNotEqual(european["factors"], unknown_destination["factors"])
        self.assertTrue(
            any("Região confirmada" in item for item in unknown_destination["limitations"])
        )

    def test_return_home_affinity_only_applies_later_in_a_career_abroad(self) -> None:
        preferences = {
            "ambition": 0.5,
            "stability": 0.5,
            "europe_ambition": 0.8,
            "return_home_affinity": 0.9,
        }
        established = {
            "nationality": "Brasil",
            "current_region": "EU",
            "destination_region": "BR",
            "established_in_europe": True,
        }
        prime_age = evaluate_player_interest(
            preferences, None, None, None, None, age=27, **established
        )
        late_career = evaluate_player_interest(
            preferences, None, None, None, None, age=35, **established
        )

        self.assertIn(
            "A ambição europeia simulada favorece a permanência no auge.",
            prime_age["factors"],
        )
        self.assertIn(
            "A afinidade simulada com o retorno cresce gradualmente no fim da carreira.",
            late_career["factors"],
        )

    def test_long_contract_reduces_interest_but_never_grants_transfer_clearance(self) -> None:
        preferences = {
            "ambition": 0.5,
            "stability": 0.5,
            "europe_ambition": 0.5,
            "return_home_affinity": 0.5,
        }
        short = evaluate_player_interest(
            preferences,
            None,
            None,
            None,
            None,
            contract_end_date="2026-04-01",
            as_of_date="2026-01-01",
        )
        long = evaluate_player_interest(
            preferences,
            None,
            None,
            None,
            None,
            contract_end_date="2028-01-01",
            as_of_date="2026-01-01",
        )

        self.assertIn(
            "O vínculo importado se aproxima do fim; isso não confirma liberdade para negociar.",
            short["factors"],
        )
        self.assertIn(
            "O vínculo atual tem prazo restante longo, aumentando o custo de mudança.",
            long["factors"],
        )
        self.assertTrue(
            any("não substitui confirmação jurídica" in item for item in long["limitations"])
        )


if __name__ == "__main__":
    unittest.main()
