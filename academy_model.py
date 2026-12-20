from __future__ import annotations

import hashlib
import random
from typing import Any


YOUTH_INTAKE_SIZE = 5
SCOUTING_LIMIT_PER_INTAKE = 2
SCOUTING_DAYS = 14
POTENTIAL_BANDS = (
    (0.56, 45, 62),
    (0.85, 63, 72),
    (0.97, 73, 81),
    (1.0, 82, 90),
)
POSITIONS = ("Goleiro", "Zagueiro", "Lateral", "Meio-campista", "Atacante")
FIRST_NAMES = (
    "André", "Caio", "Davi", "Enzo", "Gabriel", "Heitor",
    "João", "Lucas", "Mateus", "Miguel", "Rafael", "Vinícius",
)
LAST_NAMES = (
    "Almeida", "Barbosa", "Carvalho", "Costa", "Ferreira", "Lima",
    "Mendes", "Oliveira", "Ribeiro", "Santos", "Silva", "Souza",
)


def _generator(seed: str, club_id: str, intake_year: int) -> random.Random:
    if not seed or not club_id or not 1900 <= intake_year <= 2200:
        raise ValueError("A temporada da base é inválida.")
    digest = hashlib.sha256(
        f"{seed}:{club_id}:{intake_year}:academy-intake-v1".encode("utf-8")
    ).digest()
    return random.Random(int.from_bytes(digest, "big"))


def generate_youth_intake(
    seed: str, club_id: str, intake_year: int
) -> list[dict[str, Any]]:
    generator = _generator(seed, club_id, intake_year)
    prospects: list[dict[str, Any]] = []
    for index in range(YOUTH_INTAKE_SIZE):
        roll = generator.random()
        band = next(
            (minimum, maximum)
            for threshold, minimum, maximum in POTENTIAL_BANDS
            if roll < threshold
        )
        potential = generator.randint(*band)
        prospects.append(
            {
                "prospect_id": f"academy:{club_id}:{intake_year}:{index + 1}",
                "name": (
                    f"{generator.choice(FIRST_NAMES)} "
                    f"{generator.choice(LAST_NAMES)}"
                ),
                "age": generator.randint(15, 18),
                "position": generator.choice(POSITIONS),
                "origin": "SIMULATED",
                "potential": potential,
            }
        )
    return prospects


def scout_youth_prospect(
    seed: str, prospect: dict[str, Any], observation_number: int = 1
) -> dict[str, Any]:
    if not seed or not isinstance(prospect, dict):
        raise ValueError("O relatório de observação é inválido.")
    if not isinstance(observation_number, int) or observation_number < 1:
        raise ValueError("A observação precisa ser válida.")
    potential = prospect.get("potential")
    prospect_id = prospect.get("prospect_id")
    if (
        isinstance(potential, bool)
        or not isinstance(potential, int)
        or not 1 <= potential <= 100
        or not isinstance(prospect_id, str)
        or not prospect_id
    ):
        raise ValueError("O prospecto da base é inválido.")
    digest = hashlib.sha256(
        f"{seed}:{prospect_id}:scouting-report-v1:{observation_number}".encode(
            "utf-8"
        )
    ).digest()
    generator = random.Random(int.from_bytes(digest, "big"))
    uncertainty = max(3, 10 - (observation_number - 1) * 3)
    estimate = max(35, min(95, potential + generator.randint(-uncertainty, uncertainty)))
    return {
        "potential_range": [
            max(35, estimate - uncertainty),
            min(95, estimate + uncertainty),
        ],
        "confidence": "BAIXA" if observation_number == 1 else "MODERADA",
        "observation_number": observation_number,
        "origin": "SIMULATED",
        "disclaimer": (
            "Faixa estimada, não garantia de desenvolvimento. Minutos, treino, "
            "condição e trajetória alteram o potencial realizado."
        ),
    }
