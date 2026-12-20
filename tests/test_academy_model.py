import unittest

from academy_model import (
    SCOUTING_LIMIT_PER_INTAKE,
    YOUTH_INTAKE_SIZE,
    generate_youth_intake,
    scout_youth_prospect,
)


class AcademyModelTests(unittest.TestCase):
    def test_intake_is_stable_and_labeled_simulated(self) -> None:
        intake = generate_youth_intake("save-seed", "santos", 2026)

        self.assertEqual(len(intake), YOUTH_INTAKE_SIZE)
        self.assertEqual(
            intake, generate_youth_intake("save-seed", "santos", 2026)
        )
        self.assertEqual(
            {prospect["origin"] for prospect in intake}, {"SIMULATED"}
        )
        self.assertEqual(
            len({prospect["prospect_id"] for prospect in intake}), YOUTH_INTAKE_SIZE
        )
        self.assertTrue(
            all(
                15 <= prospect["age"] <= 18
                and 1 <= prospect["potential"] <= 100
                for prospect in intake
            )
        )

    def test_intake_can_produce_rare_talent_without_guaranteeing_it(self) -> None:
        observed_potentials = [
            prospect["potential"]
            for intake_year in range(2020, 2120)
            for prospect in generate_youth_intake(
                "long-career", "santos", intake_year
            )
        ]

        self.assertGreater(sum(value >= 73 for value in observed_potentials), 0)
        self.assertGreater(sum(value >= 82 for value in observed_potentials), 0)
        self.assertLess(
            sum(value >= 82 for value in observed_potentials),
            len(observed_potentials) // 10,
        )
        self.assertEqual(SCOUTING_LIMIT_PER_INTAKE, 2)

    def test_scout_report_is_uncertain_and_never_reveals_exact_potential(self) -> None:
        prospect = generate_youth_intake("save-seed", "santos", 2026)[0]
        report = scout_youth_prospect("save-seed", prospect)
        repeated = scout_youth_prospect("save-seed", prospect)

        self.assertEqual(report, repeated)
        self.assertNotIn("potential", report)
        self.assertEqual(report["origin"], "SIMULATED")
        self.assertEqual(report["confidence"], "BAIXA")
        self.assertLessEqual(
            report["potential_range"][1] - report["potential_range"][0], 20
        )
        self.assertIn("não garantia", report["disclaimer"])


if __name__ == "__main__":
    unittest.main()
