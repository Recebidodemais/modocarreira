from __future__ import annotations

import random
from typing import Any

from coach_model import COACH_SKILLS, neutral_coach_profile


class MatchEngine:
    MODEL_VERSION = "possession-fitness-tactics-roles-coach-conditions-v6"
    MINUTES = 90
    SHOT_PROBABILITY_PER_POSSESSION = 0.22
    STARTING_PLAYERS = 11
    SUBSTITUTION_MINUTES = (65, 75, 85)
    TECHNICAL_SKILLS = (
        "passing",
        "creativity",
        "finishing",
        "defending",
        "pace",
    )
    ROLE_SKILLS = {
        "balanced": TECHNICAL_SKILLS,
        "playmaker": ("passing", "creativity"),
        "finisher": ("finishing",),
        "runner": ("pace",),
        "anchor": ("defending", "passing"),
    }
    FORMATION_EFFECTS = {
        "4-4-2": {"control": 0.0, "shots": 1.0},
        "4-3-3": {"control": -0.01, "shots": 1.03},
        "4-2-3-1": {"control": 0.015, "shots": 1.0},
    }
    STYLE_EFFECTS = {
        "balanced": {"control": 0.0, "shots": 1.0, "xg": 1.0, "effort": 1.0},
        "possession": {"control": 0.04, "shots": 0.92, "xg": 0.98, "effort": 0.95},
        "pressing": {"control": 0.03, "shots": 1.04, "xg": 1.0, "effort": 1.25},
        "counter": {"control": -0.03, "shots": 1.07, "xg": 1.04, "effort": 1.05},
        "direct": {"control": -0.015, "shots": 1.1, "xg": 0.96, "effort": 1.0},
    }
    WEATHER_CONDITIONS = {"CLEAR", "RAIN", "WIND", "HEAT"}
    PITCH_CONDITIONS = {"GOOD", "UNEVEN", "HEAVY"}

    @staticmethod
    def simulated_conditions(save_seed: str, fixture_id: str) -> dict[str, str]:
        if not save_seed or not fixture_id:
            raise ValueError("A partida e a seed são obrigatórias.")
        generator = random.Random(
            f"{save_seed}:{fixture_id}:simulated-conditions-v1"
        )
        return {
            "weather": generator.choices(
                ("CLEAR", "RAIN", "WIND", "HEAT"),
                weights=(0.60, 0.20, 0.10, 0.10),
                k=1,
            )[0],
            "pitch": generator.choices(
                ("GOOD", "UNEVEN", "HEAVY"),
                weights=(0.70, 0.20, 0.10),
                k=1,
            )[0],
            "origin": "SIMULATED",
        }

    @classmethod
    def _validate_conditions(
        cls, conditions: dict[str, str]
    ) -> dict[str, str]:
        if (
            not isinstance(conditions, dict)
            or conditions.get("weather") not in cls.WEATHER_CONDITIONS
            or conditions.get("pitch") not in cls.PITCH_CONDITIONS
            or conditions.get("origin") != "SIMULATED"
        ):
            raise ValueError("Condições da partida inválidas.")
        return {
            "weather": conditions["weather"],
            "pitch": conditions["pitch"],
            "origin": "SIMULATED",
        }

    @staticmethod
    def _condition_effects(conditions: dict[str, str]) -> dict[str, float]:
        shots = 1.0
        effort = 1.0
        if conditions["weather"] in {"RAIN", "WIND"}:
            shots *= 0.97
        if conditions["weather"] == "HEAT":
            effort *= 1.06
        if conditions["pitch"] == "UNEVEN":
            shots *= 0.97
        elif conditions["pitch"] == "HEAVY":
            shots *= 0.95
            effort *= 1.08
        return {"shots": shots, "effort": effort}

    @classmethod
    def simulate(
        cls,
        home_club_id: str,
        away_club_id: str,
        save_seed: str,
        fixture_id: str,
        home_players: list[dict[str, Any]] | None = None,
        away_players: list[dict[str, Any]] | None = None,
        preferred_home_lineup_ids: list[str] | None = None,
        preferred_away_lineup_ids: list[str] | None = None,
        home_tactics: dict[str, str] | None = None,
        away_tactics: dict[str, str] | None = None,
        home_coach: dict[str, Any] | None = None,
        away_coach: dict[str, Any] | None = None,
        conditions: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if (
            not home_club_id
            or not away_club_id
            or home_club_id == away_club_id
            or not save_seed
            or not fixture_id
        ):
            raise ValueError("Partida precisa de dois clubes distintos e uma seed.")

        generator = random.Random(
            f"{save_seed}:{fixture_id}:{cls.MODEL_VERSION}"
        )
        home_roster = cls._validate_roster(home_players or [])
        away_roster = cls._validate_roster(away_players or [])
        preferred_home_lineup = cls._validate_lineup_ids(
            preferred_home_lineup_ids or []
        )
        preferred_away_lineup = cls._validate_lineup_ids(
            preferred_away_lineup_ids or []
        )
        selected_tactics = {
            "home": cls._validate_tactics(home_tactics),
            "away": cls._validate_tactics(away_tactics),
        }
        selected_coaches = {
            "home": cls._validate_coach(home_coach),
            "away": cls._validate_coach(away_coach),
        }
        selected_conditions = cls._validate_conditions(
            conditions
            if conditions is not None
            else cls.simulated_conditions(save_seed, fixture_id)
        )
        condition_effects = cls._condition_effects(selected_conditions)
        tactical_effects = {
            side: cls._tactical_effects(tactics)
            for side, tactics in selected_tactics.items()
        }
        coach_effects = {
            side: cls._coach_effects(coach)
            for side, coach in selected_coaches.items()
        }
        fitness_available = (
            len(home_roster) >= cls.STARTING_PLAYERS
            and len(away_roster) >= cls.STARTING_PLAYERS
        )
        home_lineup, home_bench, home_lineup_source = (
            cls._select_lineup(home_roster, generator, preferred_home_lineup)
            if fitness_available
            else ([], [], "UNAVAILABLE")
        )
        away_lineup, away_bench, away_lineup_source = (
            cls._select_lineup(away_roster, generator, preferred_away_lineup)
            if fitness_available
            else ([], [], "UNAVAILABLE")
        )
        club_ids = {"home": home_club_id, "away": away_club_id}
        lineups = {"home": home_lineup, "away": away_lineup}
        starting_lineups = {
            "home": [player["player_id"] for player in home_lineup],
            "away": [player["player_id"] for player in away_lineup],
        }
        home_player_ids = {player["player_id"] for player in home_roster}
        possessions = {"home": 0, "away": 0}
        shots = {"home": 0, "away": 0}
        expected_goals = {"home": 0.0, "away": 0.0}
        goals = {"home": 0, "away": 0}
        goal_events: list[dict[str, Any]] = []
        substitution_events: list[dict[str, Any]] = []
        minutes_played = {
            player["player_id"]: 0
            for player in home_roster + away_roster
        } if fitness_available else {}
        players_by_id = {
            player["player_id"]: player
            for player in home_roster + away_roster
        }

        for minute in range(1, cls.MINUTES + 1):
            if fitness_available and minute in cls.SUBSTITUTION_MINUTES:
                for side, lineup, bench in (
                    ("home", home_lineup, home_bench),
                    ("away", away_lineup, away_bench),
                ):
                    if not bench:
                        continue
                    outgoing = min(
                        lineup,
                        key=lambda player: cls._current_fitness(
                            player,
                            minutes_played[player["player_id"]],
                            tactical_effects[side]["effort"]
                            * coach_effects[side]["fatigue_multiplier"]
                            * condition_effects["effort"],
                        ),
                    )
                    incoming = max(
                        bench,
                        key=lambda player: player["fitness"],
                    )
                    lineup.remove(outgoing)
                    bench.remove(incoming)
                    lineup.append(incoming)
                    substitution_events.append(
                        {
                            "minute": minute,
                            "club_id": club_ids[side],
                            "player_out_id": outgoing["player_id"],
                            "player_in_id": incoming["player_id"],
                        }
                    )
            role_effects = {
                side: cls._team_role_effects(lineup)
                for side, lineup in lineups.items()
            }
            if fitness_available:
                home_fitness = cls._team_fitness(
                    home_lineup,
                    minutes_played,
                    tactical_effects["home"]["effort"]
                    * coach_effects["home"]["fatigue_multiplier"]
                    * condition_effects["effort"],
                )
                away_fitness = cls._team_fitness(
                    away_lineup,
                    minutes_played,
                    tactical_effects["away"]["effort"]
                    * coach_effects["away"]["fatigue_multiplier"]
                    * condition_effects["effort"],
                )
                home_control = max(
                    0.35,
                    min(
                        0.65,
                        0.5
                        + (home_fitness - away_fitness) / 500
                        + tactical_effects["home"]["control"]
                        - tactical_effects["away"]["control"]
                        + coach_effects["home"]["control"]
                        - coach_effects["away"]["control"]
                        + role_effects["home"]["control"]
                        - role_effects["away"]["control"],
                    ),
                )
                side = "home" if generator.random() < home_control else "away"
                attacker = generator.choice(lineups[side])
                current_fitness = cls._current_fitness(
                    attacker,
                    minutes_played[attacker["player_id"]],
                    tactical_effects[side]["effort"]
                    * coach_effects[side]["fatigue_multiplier"]
                    * condition_effects["effort"],
                )
                performance_factor = 0.7 + 0.3 * current_fitness / 100
            else:
                home_control = max(
                    0.35,
                    min(
                        0.65,
                        0.5
                        + tactical_effects["home"]["control"]
                        - tactical_effects["away"]["control"]
                        + coach_effects["home"]["control"]
                        - coach_effects["away"]["control"]
                        + role_effects["home"]["control"]
                        - role_effects["away"]["control"],
                    ),
                )
                side = "home" if generator.random() < home_control else "away"
                attacker = None
                performance_factor = 1.0
            performance_factor *= tactical_effects[side]["shots"]
            performance_factor *= coach_effects[side]["shots"]
            performance_factor *= condition_effects["shots"]
            opponent_side = "away" if side == "home" else "home"
            possessions[side] += 1
            shot_probability = min(
                1.0,
                cls.SHOT_PROBABILITY_PER_POSSESSION
                * performance_factor
                * (1 + role_effects[side]["attack"]),
            )
            if generator.random() < shot_probability:
                shots[side] += 1
                xg = min(
                    1.0,
                    (0.03 + 0.32 * generator.random() ** 2)
                    * performance_factor
                    * tactical_effects[side]["xg"]
                    * (1 + role_effects[side]["attack"])
                    * (1 - role_effects[opponent_side]["defense"]),
                )
                expected_goals[side] += xg
                if generator.random() < xg:
                    goals[side] += 1
                    goal_events.append(
                        {
                            "minute": minute,
                            "club_id": club_ids[side],
                            "xg": round(xg, 3),
                            "player_id": attacker["player_id"] if attacker else None,
                        }
                    )
            if fitness_available:
                for lineup in lineups.values():
                    for player in lineup:
                        minutes_played[player["player_id"]] += 1

        player_updates = [
            cls._player_update(
                player,
                minutes_played[player_id],
                tactical_effects[
                    "home" if player_id in home_player_ids else "away"
                ]["effort"]
                * coach_effects[
                    "home" if player_id in home_player_ids else "away"
                ]["fatigue_multiplier"]
                * condition_effects["effort"],
            )
            for player_id, player in players_by_id.items()
            if minutes_played.get(player_id, 0) > 0
        ]
        rating_origins = {player["rating_origin"] for player in player_updates}
        if not fitness_available:
            rating_basis = "NEUTRAL"
        elif rating_origins == {"REAL"}:
            rating_basis = "VERIFIED"
        elif rating_origins == {"SIMULATED"}:
            rating_basis = "SIMULATED"
        else:
            rating_basis = "MIXED"

        return {
            "home_club_id": home_club_id,
            "away_club_id": away_club_id,
            "home_goals": goals["home"],
            "away_goals": goals["away"],
            "home_shots": shots["home"],
            "away_shots": shots["away"],
            "home_possessions": possessions["home"],
            "away_possessions": possessions["away"],
            "home_xg": round(expected_goals["home"], 3),
            "away_xg": round(expected_goals["away"], 3),
            "goal_events": goal_events,
            "substitution_events": substitution_events,
            "player_updates": player_updates,
            "starting_lineups": starting_lineups,
            "lineup_sources": {
                "home": home_lineup_source,
                "away": away_lineup_source,
            },
            "tactics_used": selected_tactics,
            "tactical_effects_calibrated": False,
            "coaches_used": selected_coaches,
            "coach_effects": coach_effects,
            "coach_effects_calibrated": False,
            "conditions": selected_conditions,
            "condition_effects": condition_effects,
            "condition_effects_calibrated": False,
            "role_effects": role_effects,
            "role_effects_calibrated": False,
            "fitness_coverage": "COMPLETE" if fitness_available else "UNAVAILABLE",
            "origin": "SIMULATED",
            "rating_basis": rating_basis,
            "calibrated": False,
            "model_version": cls.MODEL_VERSION,
        }

    @staticmethod
    def _validate_roster(players: list[dict[str, Any]]) -> list[dict[str, Any]]:
        validated: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for player in players:
            if not isinstance(player, dict):
                raise ValueError("Dados físicos do elenco inválidos.")
            player_id = player.get("player_id")
            fitness = player.get("fitness")
            stamina_rating = player.get("stamina_rating")
            rating_origin = player.get("rating_origin")
            technical_ratings = player.get("technical_ratings", {})
            technical_origins = player.get("technical_origins", {})
            role = player.get("role", "balanced")
            if (
                not isinstance(player_id, str)
                or not player_id
                or player_id in seen_ids
                or isinstance(fitness, bool)
                or not isinstance(fitness, (int, float))
                or not 0 <= fitness <= 100
                or isinstance(stamina_rating, bool)
                or not isinstance(stamina_rating, int)
                or not 1 <= stamina_rating <= 100
                or rating_origin not in {"REAL", "ESTIMATED", "SIMULATED"}
                or not isinstance(technical_ratings, dict)
                or not isinstance(technical_origins, dict)
                or not isinstance(role, str)
                or role not in MatchEngine.ROLE_SKILLS
            ):
                raise ValueError("Dados físicos do elenco inválidos.")
            normalized_ratings: dict[str, int] = {}
            normalized_origins: dict[str, str] = {}
            for skill in MatchEngine.TECHNICAL_SKILLS:
                rating = technical_ratings.get(skill, 50)
                origin = technical_origins.get(skill, "SIMULATED")
                if (
                    isinstance(rating, bool)
                    or not isinstance(rating, int)
                    or not 1 <= rating <= 100
                    or origin not in {"REAL", "ESTIMATED", "SIMULATED"}
                ):
                    raise ValueError("Dados técnicos do elenco inválidos.")
                normalized_ratings[skill] = rating
                normalized_origins[skill] = origin
            seen_ids.add(player_id)
            validated.append(
                {
                    **player,
                    "fitness": float(fitness),
                    "technical_ratings": normalized_ratings,
                    "technical_origins": normalized_origins,
                    "role": role,
                }
            )
        return validated

    @staticmethod
    def _full_match_fitness_loss(
        player: dict[str, Any], effort_multiplier: float = 1.0
    ) -> float:
        return (10 + (100 - player["stamina_rating"]) * 0.18) * effort_multiplier

    @classmethod
    def _select_lineup(
        cls,
        roster: list[dict[str, Any]],
        generator: random.Random,
        preferred_ids: list[str],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
        players_by_id = {player["player_id"]: player for player in roster}
        lineup = [
            players_by_id[player_id]
            for player_id in preferred_ids
            if player_id in players_by_id
        ][: cls.STARTING_PLAYERS]
        selected_ids = {player["player_id"] for player in lineup}
        remaining = [
            player for player in roster if player["player_id"] not in selected_ids
        ]
        if len(lineup) < cls.STARTING_PLAYERS:
            lineup.extend(
                generator.sample(remaining, cls.STARTING_PLAYERS - len(lineup))
            )
        if len(preferred_ids) == cls.STARTING_PLAYERS and len(lineup) == cls.STARTING_PLAYERS:
            source = "USER" if all(
                player_id in players_by_id for player_id in preferred_ids
            ) else "MIXED"
        else:
            source = "MIXED" if lineup and preferred_ids else "AUTO"
        starting_ids = {player["player_id"] for player in lineup}
        bench = [
            player for player in roster if player["player_id"] not in starting_ids
        ]
        return lineup, bench, source

    @staticmethod
    def _validate_lineup_ids(player_ids: list[str]) -> list[str]:
        if (
            not isinstance(player_ids, list)
            or any(not isinstance(player_id, str) or not player_id for player_id in player_ids)
            or len(player_ids) != len(set(player_ids))
        ):
            raise ValueError("IDs da escalação inválidos.")
        return player_ids

    @classmethod
    def _validate_tactics(cls, tactics: dict[str, str] | None) -> dict[str, str]:
        if tactics is not None and not isinstance(tactics, dict):
            raise ValueError("Configuração tática inválida.")
        settings = tactics or {}
        formation = settings.get("formation", "4-4-2")
        style = settings.get("style", "balanced")
        if (
            not isinstance(formation, str)
            or formation not in cls.FORMATION_EFFECTS
            or not isinstance(style, str)
            or style not in cls.STYLE_EFFECTS
        ):
            raise ValueError("Configuração tática inválida.")
        return {"formation": formation, "style": style}

    @staticmethod
    def _validate_coach(coach: dict[str, Any] | None) -> dict[str, Any]:
        selected = neutral_coach_profile() if coach is None else coach
        skills = selected.get("skills") if isinstance(selected, dict) else None
        origin = selected.get("origin") if isinstance(selected, dict) else None
        if (
            not isinstance(selected, dict)
            or origin not in {"SIMULATED", "USER_CONTROLLED"}
            or (
                selected.get("coach_id") is not None
                and (
                    not isinstance(selected["coach_id"], str)
                    or not selected["coach_id"]
                )
            )
            or not isinstance(skills, dict)
            or any(
                isinstance(skills.get(skill), bool)
                or not isinstance(skills.get(skill), int)
                or not 1 <= skills[skill] <= 100
                for skill in COACH_SKILLS
            )
        ):
            raise ValueError("Perfil do treinador inválido.")
        if origin == "USER_CONTROLLED" and any(
            skills[skill] != 50 for skill in COACH_SKILLS
        ):
            raise ValueError("Perfil controlado pelo usuário não possui bônus de staff.")
        return {
            "coach_id": selected.get("coach_id"),
            "origin": origin,
            "skills": {skill: skills[skill] for skill in COACH_SKILLS},
        }

    @staticmethod
    def _coach_effects(coach: dict[str, Any]) -> dict[str, float]:
        skills = coach["skills"]
        return {
            "control": (skills["tactical"] - 50) * 0.0008,
            "shots": 1.0 + (skills["attacking"] - 50) * 0.004,
            "fatigue_multiplier": 1.0 - (
                skills["conditioning"] - 50
            ) * 0.003,
        }

    @classmethod
    def _tactical_effects(cls, tactics: dict[str, str]) -> dict[str, float]:
        formation = cls.FORMATION_EFFECTS[tactics["formation"]]
        style = cls.STYLE_EFFECTS[tactics["style"]]
        return {
            "control": formation["control"] + style["control"],
            "shots": formation["shots"] * style["shots"],
            "xg": style["xg"],
            "effort": style["effort"],
        }

    @classmethod
    def role_fit(cls, player: dict[str, Any], role: str) -> int:
        skills = cls.ROLE_SKILLS[role]
        ratings = player.get("technical_ratings", {})
        return round(sum(ratings.get(skill, 50) for skill in skills) / len(skills))

    @classmethod
    def _team_role_effects(cls, lineup: list[dict[str, Any]]) -> dict[str, float]:
        role_fits = {
            role: [
                cls.role_fit(player, role) / 100
                for player in lineup
                if player["role"] == role
            ]
            for role in ("playmaker", "finisher", "runner", "anchor")
        }
        creators = role_fits["playmaker"]
        attackers = role_fits["finisher"] + role_fits["runner"]
        anchors = role_fits["anchor"]
        return {
            "control": (sum(creators) / len(creators) - 0.5) * 0.04 if creators else 0.0,
            "attack": (sum(attackers) / len(attackers) - 0.5) * 0.08 if attackers else 0.0,
            "defense": (sum(anchors) / len(anchors) - 0.5) * 0.06 if anchors else 0.0,
        }

    @classmethod
    def _current_fitness(
        cls,
        player: dict[str, Any],
        minutes_played: int,
        effort_multiplier: float = 1.0,
    ) -> float:
        return max(
            0.0,
            player["fitness"]
            - cls._full_match_fitness_loss(player, effort_multiplier)
            * minutes_played
            / cls.MINUTES,
        )

    @classmethod
    def _team_fitness(
        cls,
        lineup: list[dict[str, Any]],
        minutes_played: dict[str, int],
        effort_multiplier: float,
    ) -> float:
        if not lineup:
            return 100.0
        return sum(
            cls._current_fitness(
                player, minutes_played[player["player_id"]], effort_multiplier
            )
            for player in lineup
        ) / len(lineup)

    @classmethod
    def _player_update(
        cls,
        player: dict[str, Any],
        minutes_played: int,
        effort_multiplier: float,
    ) -> dict[str, Any]:
        loss = (
            cls._full_match_fitness_loss(player, effort_multiplier)
            * minutes_played
            / cls.MINUTES
        )
        fitness_after = max(0.0, player["fitness"] - loss)
        return {
            "player_id": player["player_id"],
            "fitness_before": round(player["fitness"], 1),
            "fitness_after": round(fitness_after, 1),
            "fatigue_points": round(player["fitness"] - fitness_after, 1),
            "minutes_played": minutes_played,
            "stamina_rating": player["stamina_rating"],
            "rating_origin": player["rating_origin"],
            "role": player["role"],
            "role_fit": cls.role_fit(player, player["role"]),
            "technical_rating_basis": cls._technical_rating_basis(player),
        }

    @staticmethod
    def _technical_rating_basis(player: dict[str, Any]) -> str:
        origins = set(player["technical_origins"].values())
        if origins == {"REAL"}:
            return "VERIFIED"
        if origins == {"SIMULATED"}:
            return "SIMULATED"
        return "MIXED"
