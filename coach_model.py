from __future__ import annotations

import hashlib
from typing import Any


COACH_SKILLS = ("tactical", "attacking", "conditioning")
AI_COACH_REVIEW_LOSS_STREAK = 5


def should_replace_ai_coach(
    loss_streak: int, record: dict[str, int]
) -> bool:
    return (
        loss_streak >= AI_COACH_REVIEW_LOSS_STREAK
        and record["losses"] > record["wins"] + record["draws"]
    )


def simulated_coach_profile(save_seed: str, club_id: str) -> dict[str, Any]:
    if not save_seed or not club_id:
        raise ValueError("A carreira e o clube são obrigatórios.")
    skills: dict[str, int] = {}
    for skill in COACH_SKILLS:
        digest = hashlib.sha256(
            f"{save_seed}:{club_id}:coach-profile-v1:{skill}".encode("utf-8")
        ).digest()
        skills[skill] = 20 + int.from_bytes(digest[:4], "big") % 61
    return {
        "coach_id": f"simulated:{club_id}",
        "origin": "SIMULATED",
        "skills": skills,
    }


def simulated_coach_reputation(
    save_seed: str, club_id: str, coach_id: str
) -> int:
    if not save_seed or not club_id or not coach_id:
        raise ValueError("A carreira, o clube e o treinador são obrigatórios.")
    digest = hashlib.sha256(
        f"{save_seed}:{club_id}:{coach_id}:coach-reputation-v1".encode("utf-8")
    ).digest()
    return 25 + int.from_bytes(digest[:4], "big") % 51


def simulated_coach_successor(
    save_seed: str, club_id: str, appointment_number: int
) -> dict[str, Any]:
    if not save_seed or not club_id or appointment_number < 2:
        raise ValueError("A nomeação simulada do treinador é inválida.")
    coach_id = f"simulated:{club_id}:replacement:{appointment_number}"
    profile = simulated_coach_profile(
        f"{save_seed}:{club_id}:replacement:{appointment_number}", club_id
    )
    return {
        **profile,
        "coach_id": coach_id,
        "reputation": simulated_coach_reputation(save_seed, club_id, coach_id),
    }


def develop_coach_skills(
    skills: dict[str, int],
    save_seed: str,
    coach_id: str,
    experience: int,
) -> dict[str, int]:
    if experience < 0:
        raise ValueError("A experiência não pode ser negativa.")
    developed = dict(skills)
    if experience == 0 or experience % 8:
        return developed
    digest = hashlib.sha256(
        f"{save_seed}:{coach_id}:development-v1:{experience // 8}".encode("utf-8")
    ).digest()
    skill = COACH_SKILLS[int.from_bytes(digest[:4], "big") % len(COACH_SKILLS)]
    developed[skill] = min(100, developed[skill] + 1)
    return developed


def neutral_coach_profile() -> dict[str, Any]:
    return {
        "coach_id": None,
        "origin": "USER_CONTROLLED",
        "skills": {skill: 50 for skill in COACH_SKILLS},
    }
