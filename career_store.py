from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Generator

from match_engine import MatchEngine
from coach_model import (
    develop_coach_skills,
    simulated_coach_profile,
    simulated_coach_reputation,
    simulated_coach_successor,
    neutral_coach_profile,
    should_replace_ai_coach,
)
from world_catalog import verified_rating_from_source
from academy_model import (
    SCOUTING_DAYS,
    SCOUTING_LIMIT_PER_INTAKE,
    generate_youth_intake,
    scout_youth_prospect,
)


PASSWORD_ITERATIONS = 310_000
SESSION_LIFETIME_SECONDS = 60 * 60 * 24 * 30
SLOT_COUNT = 8
RULES_VERSION = "1"
class StoreError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class CareerStore:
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
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    csrf_token TEXT NOT NULL,
                    expires_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS saves (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    slot INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 8),
                    club_id TEXT NOT NULL,
                    catalog_season_id TEXT,
                    career_name TEXT NOT NULL,
                    season_start INTEGER NOT NULL,
                    current_day INTEGER NOT NULL DEFAULT 1,
                    simulation_seed TEXT NOT NULL,
                    rules_version TEXT NOT NULL DEFAULT '1',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, slot)
                );

                CREATE TABLE IF NOT EXISTS career_events (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    actor_id TEXT,
                    payload_json TEXT NOT NULL,
                    reason_codes_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE,
                    UNIQUE (user_id, slot, idempotency_key)
                );

                CREATE TABLE IF NOT EXISTS scheduled_events (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    event_key TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    reason_codes_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (
                        status IN ('scheduled', 'processed', 'cancelled')
                    ),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE,
                    UNIQUE (user_id, slot, event_key)
                );

                CREATE INDEX IF NOT EXISTS idx_scheduled_events_due
                    ON scheduled_events(user_id, slot, status, due_date);

                CREATE TABLE IF NOT EXISTS clock_advances (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    days INTEGER NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE,
                    PRIMARY KEY (user_id, slot, idempotency_key)
                );

                CREATE TABLE IF NOT EXISTS career_player_conditions (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    player_id TEXT NOT NULL,
                    fitness REAL NOT NULL DEFAULT 100 CHECK (
                        fitness >= 0 AND fitness <= 100
                    ),
                    stamina_rating INTEGER NOT NULL CHECK (
                        stamina_rating >= 1 AND stamina_rating <= 100
                    ),
                    rating_origin TEXT NOT NULL CHECK (
                        rating_origin IN ('REAL', 'ESTIMATED', 'SIMULATED')
                    ),
                    rating_source TEXT NOT NULL,
                    rating_license TEXT,
                    rating_confidence REAL CHECK (
                        rating_confidence IS NULL OR (
                            rating_confidence >= 0 AND rating_confidence <= 1
                        )
                    ),
                    last_played_date TEXT,
                    matches_played INTEGER NOT NULL DEFAULT 0,
                    total_minutes INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, slot, player_id),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_lineups (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    player_ids_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, slot),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_b_team_lineups (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    player_ids_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, slot),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_player_roles (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    player_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (
                        role IN ('balanced', 'playmaker', 'finisher', 'runner', 'anchor')
                    ),
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, slot, player_id),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_tactics (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    formation TEXT NOT NULL CHECK (
                        formation IN ('4-4-2', '4-3-3', '4-2-3-1')
                    ),
                    style TEXT NOT NULL CHECK (
                        style IN ('balanced', 'possession', 'pressing', 'counter', 'direct')
                    ),
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, slot),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_club_coaches (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    club_id TEXT NOT NULL,
                    coach_id TEXT NOT NULL,
                    origin TEXT NOT NULL CHECK (origin = 'SIMULATED'),
                    skills_json TEXT NOT NULL,
                    experience INTEGER NOT NULL DEFAULT 0,
                    reputation INTEGER NOT NULL DEFAULT 50,
                    loss_streak INTEGER NOT NULL DEFAULT 0,
                    matches_managed INTEGER NOT NULL DEFAULT 0,
                    wins INTEGER NOT NULL DEFAULT 0,
                    draws INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, slot, club_id),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_coach_history (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    club_id TEXT NOT NULL,
                    coach_id TEXT NOT NULL,
                    origin TEXT NOT NULL CHECK (origin = 'SIMULATED'),
                    skills_json TEXT NOT NULL,
                    experience INTEGER NOT NULL DEFAULT 0,
                    reputation INTEGER NOT NULL DEFAULT 50,
                    loss_streak INTEGER NOT NULL DEFAULT 0,
                    matches_managed INTEGER NOT NULL DEFAULT 0,
                    wins INTEGER NOT NULL DEFAULT 0,
                    draws INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0,
                    appointed_at TEXT NOT NULL,
                    released_at TEXT,
                    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                    PRIMARY KEY (user_id, slot, club_id, coach_id),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_market_shortlists (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    player_id TEXT NOT NULL,
                    player_name TEXT NOT NULL,
                    club_id TEXT NOT NULL,
                    club_name TEXT NOT NULL,
                    position TEXT,
                    contract_start_date TEXT,
                    contract_end_date TEXT,
                    source TEXT NOT NULL,
                    license TEXT NOT NULL,
                    source_date TEXT NOT NULL,
                    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, slot, player_id),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS career_youth_scouting (
                    user_id TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    intake_year INTEGER NOT NULL,
                    prospect_id TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    report_json TEXT,
                    PRIMARY KEY (user_id, slot, intake_year, prospect_id),
                    FOREIGN KEY (user_id, slot)
                        REFERENCES saves(user_id, slot) ON DELETE CASCADE
                );

                """
            )
            shortlist_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(career_market_shortlists)"
                ).fetchall()
            }
            if "contract_start_date" not in shortlist_columns:
                connection.execute(
                    "ALTER TABLE career_market_shortlists ADD COLUMN contract_start_date TEXT"
                )
            if "contract_end_date" not in shortlist_columns:
                connection.execute(
                    "ALTER TABLE career_market_shortlists ADD COLUMN contract_end_date TEXT"
                )
            save_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(saves)").fetchall()
            }
            if "simulation_seed" not in save_columns:
                connection.execute(
                    "ALTER TABLE saves ADD COLUMN simulation_seed TEXT NOT NULL DEFAULT ''"
                )
            if "catalog_season_id" not in save_columns:
                connection.execute(
                    "ALTER TABLE saves ADD COLUMN catalog_season_id TEXT"
                )
            if "rules_version" not in save_columns:
                connection.execute(
                    "ALTER TABLE saves ADD COLUMN rules_version TEXT NOT NULL DEFAULT '1'"
                )
            coach_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(career_club_coaches)"
                ).fetchall()
            }
            if "experience" not in coach_columns:
                connection.execute(
                    "ALTER TABLE career_club_coaches ADD COLUMN experience INTEGER NOT NULL DEFAULT 0"
                )
            if "reputation" not in coach_columns:
                connection.execute(
                    "ALTER TABLE career_club_coaches ADD COLUMN reputation INTEGER NOT NULL DEFAULT 50"
                )
            if "loss_streak" not in coach_columns:
                connection.execute(
                    "ALTER TABLE career_club_coaches ADD COLUMN loss_streak INTEGER NOT NULL DEFAULT 0"
                )
            history_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(career_coach_history)"
                ).fetchall()
            }
            if "loss_streak" not in history_columns:
                connection.execute(
                    "ALTER TABLE career_coach_history ADD COLUMN loss_streak INTEGER NOT NULL DEFAULT 0"
                )
            connection.execute(
                """
                INSERT OR IGNORE INTO career_coach_history (
                    user_id, slot, club_id, coach_id, origin, skills_json,
                    experience, reputation, loss_streak, matches_managed,
                    wins, draws, losses, appointed_at, active
                )
                SELECT user_id, slot, club_id, coach_id, origin, skills_json,
                    experience, reputation, loss_streak, matches_managed,
                    wins, draws, losses, created_at, 1
                FROM career_club_coaches
                """
            )

    @staticmethod
    def _password_hash(password: str, salt: bytes | None = None) -> str:
        password_salt = salt or secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), password_salt, PASSWORD_ITERATIONS
        )
        return (
            f"pbkdf2_sha256${PASSWORD_ITERATIONS}"
            f"${password_salt.hex()}${digest.hex()}"
        )

    @staticmethod
    def _verify_password(password: str, encoded_hash: str) -> bool:
        try:
            algorithm, iterations, salt_hex, expected_hex = encoded_hash.split("$")
            if algorithm != "pbkdf2_sha256":
                return False
            actual_hash = CareerStore._password_hash(
                password, bytes.fromhex(salt_hex)
            ).split("$")[-1]
            return hmac.compare_digest(actual_hash, expected_hex) and int(
                iterations
            ) == PASSWORD_ITERATIONS
        except (ValueError, TypeError):
            return False

    def register(self, email: str, display_name: str, password: str) -> dict[str, str]:
        normalized_email = email.strip().lower()
        name = display_name.strip()
        if (
            len(normalized_email) > 254
            or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized_email)
        ):
            raise StoreError(400, "Informe um e-mail válido.")
        if not name or len(name) > 60:
            raise StoreError(400, "O nome deve ter entre 1 e 60 caracteres.")
        if len(password) < 10 or len(password) > 128:
            raise StoreError(400, "A senha deve ter entre 10 e 128 caracteres.")

        user_id = str(uuid.uuid4())
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO users (id, email, display_name, password_hash)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        normalized_email,
                        name,
                        self._password_hash(password),
                    ),
                )
        except sqlite3.IntegrityError as error:
            raise StoreError(409, "Já existe uma conta com este e-mail.") from error
        return {"id": user_id, "email": normalized_email, "display_name": name}

    def authenticate(self, email: str, password: str) -> dict[str, str]:
        normalized_email = email.strip().lower()
        with self._connect() as connection:
            user = connection.execute(
                "SELECT id, email, display_name, password_hash FROM users WHERE email = ?",
                (normalized_email,),
            ).fetchone()
        if user is None or not self._verify_password(password, user["password_hash"]):
            raise StoreError(401, "E-mail ou senha incorretos.")
        return {
            "id": user["id"],
            "email": user["email"],
            "display_name": user["display_name"],
        }

    def create_session(self, user_id: str) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        expires_at = int(time.time()) + SESSION_LIFETIME_SECONDS
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM sessions WHERE expires_at <= ?", (int(time.time()),)
            )
            connection.execute(
                """
                INSERT INTO sessions (token_hash, user_id, csrf_token, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (hashlib.sha256(token.encode()).hexdigest(), user_id, csrf_token, expires_at),
            )
        return token, csrf_token

    def get_session(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with self._connect() as connection:
            session = connection.execute(
                """
                SELECT users.id, users.email, users.display_name, sessions.csrf_token
                FROM sessions
                JOIN users ON users.id = sessions.user_id
                WHERE sessions.token_hash = ? AND sessions.expires_at > ?
                """,
                (token_hash, int(time.time())),
            ).fetchone()
            if session is None:
                return None
            save_rows = connection.execute(
                """
                SELECT slot, club_id, catalog_season_id, career_name, season_start,
                    current_day, created_at
                FROM saves WHERE user_id = ? ORDER BY slot
                """,
                (session["id"],),
            ).fetchall()
            saves = [dict(save) for save in save_rows]
            for save in saves:
                save["current_date"] = self._date_for_day(
                    save["season_start"], save["current_day"]
                ).isoformat()
        return {
            "user": {
                "id": session["id"],
                "email": session["email"],
                "display_name": session["display_name"],
            },
            "csrf_token": session["csrf_token"],
            "saves": [dict(save) for save in saves],
        }

    def delete_session(self, token: str | None) -> None:
        if not token:
            return
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM sessions WHERE token_hash = ?",
                (hashlib.sha256(token.encode()).hexdigest(),),
            )

    def create_save(
        self,
        user_id: str,
        slot: int,
        club_id: str,
        career_name: str,
        season_start: int,
        catalog_season_id: str | None = None,
        calendar_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Escolha um slot entre 1 e 8.")
        if not career_name.strip() or len(career_name.strip()) > 60:
            raise StoreError(400, "O nome do save deve ter entre 1 e 60 caracteres.")
        if not 1900 <= season_start <= 2200:
            raise StoreError(400, "A temporada informada é inválida.")
        if catalog_season_id is not None and not catalog_season_id.strip():
            raise StoreError(400, "A temporada importada é inválida.")

        initial_date = date(season_start, 1, 1)
        serialized_events: list[tuple[str, str, str, str, str]] = []
        seen_event_keys: set[str] = set()
        if calendar_events is not None and not isinstance(calendar_events, list):
            raise StoreError(400, "A agenda inicial possui formato inválido.")
        for event in calendar_events or []:
            if not isinstance(event, dict):
                raise StoreError(400, "A agenda inicial possui formato inválido.")
            encoded = self._encode_scheduled_event(
                event.get("event_key"),
                event.get("event_type"),
                event.get("due_date"),
                event.get("payload"),
                event.get("reason_codes"),
            )
            event_key, _, event_date, _, _ = encoded
            if event_date < initial_date.isoformat():
                raise StoreError(400, "A agenda inicial contém evento no passado.")
            if event_key in seen_event_keys:
                raise StoreError(400, "A agenda inicial contém eventos duplicados.")
            seen_event_keys.add(event_key)
            serialized_events.append(encoded)

        save = {
            "slot": slot,
            "club_id": club_id,
            "catalog_season_id": catalog_season_id,
            "career_name": career_name.strip(),
            "season_start": season_start,
            "current_day": 1,
            "current_date": date(season_start, 1, 1).isoformat(),
            "simulation_seed": secrets.token_hex(16),
            "rules_version": RULES_VERSION,
        }
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO saves (
                        user_id, slot, club_id, catalog_season_id, career_name, season_start,
                        simulation_seed, rules_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        save["slot"],
                        save["club_id"],
                        save["catalog_season_id"],
                        save["career_name"],
                        save["season_start"],
                        save["simulation_seed"],
                        save["rules_version"],
                    ),
                )
                for event_key, event_type, due_date, payload_json, reasons_json in serialized_events:
                    connection.execute(
                        """
                        INSERT INTO scheduled_events (
                            id, user_id, slot, event_key, event_type, due_date,
                            payload_json, reason_codes_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            user_id,
                            slot,
                            event_key,
                            event_type,
                            due_date,
                            payload_json,
                            reasons_json,
                        ),
                    )
        except sqlite3.IntegrityError as error:
            if "saves.user_id, saves.slot" in str(error):
                raise StoreError(409, "Este slot já está ocupado.") from error
            raise
        return {
            key: value
            for key, value in save.items()
            if key not in {"simulation_seed", "rules_version"}
        }

    def get_lineup_context(self, user_id: str, slot: int) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                """
                SELECT club_id, catalog_season_id, season_start, current_day
                FROM saves WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            lineup = connection.execute(
                """
                SELECT player_ids_json, updated_at
                FROM career_lineups WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            roles = connection.execute(
                """
                SELECT player_id, role FROM career_player_roles
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchall()
        return {
            "club_id": save["club_id"],
            "catalog_season_id": save["catalog_season_id"],
            "current_date": self._date_for_day(
                save["season_start"], save["current_day"]
            ).isoformat(),
            "player_ids": json.loads(lineup["player_ids_json"]) if lineup else [],
            "roles": {row["player_id"]: row["role"] for row in roles},
            "updated_at": lineup["updated_at"] if lineup else None,
        }

    def get_player_tactical_profile(
        self, user_id: str, slot: int, player_id: str, as_of_date: str
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not isinstance(player_id, str) or not player_id:
            raise StoreError(400, "Jogador inválido.")
        with self._connect() as connection:
            save = connection.execute(
                """
                SELECT simulation_seed FROM saves
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            role_row = connection.execute(
                """
                SELECT role FROM career_player_roles
                WHERE user_id = ? AND slot = ? AND player_id = ?
                """,
                (user_id, slot, player_id),
            ).fetchone()
            technical_ratings, technical_origins = self._technical_ratings(
                connection, player_id, save["simulation_seed"], as_of_date
            )
        player = {
            "role": role_row["role"] if role_row else "balanced",
            "technical_ratings": technical_ratings,
        }
        origins = set(technical_origins.values())
        rating_basis = (
            "VERIFIED"
            if origins == {"REAL"}
            else "SIMULATED"
            if origins == {"SIMULATED"}
            else "MIXED"
        )
        return {
            **player,
            "technical_origins": technical_origins,
            "role_fit": MatchEngine.role_fit(player, player["role"]),
            "rating_basis": rating_basis,
        }

    def set_lineup(
        self,
        user_id: str,
        slot: int,
        player_ids: Any,
        available_player_ids: list[str],
        expected_date: str,
        roles: Any = None,
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if (
            not isinstance(player_ids, list)
            or len(player_ids) != MatchEngine.STARTING_PLAYERS
            or any(not isinstance(player_id, str) or not player_id for player_id in player_ids)
            or len(set(player_ids)) != len(player_ids)
        ):
            raise StoreError(400, "Selecione exatamente 11 jogadores diferentes.")
        available_ids = set(available_player_ids)
        if not set(player_ids) <= available_ids:
            raise StoreError(400, "A escalação inclui jogador fora do elenco ativo.")
        if not isinstance(expected_date, str):
            raise StoreError(400, "Data da escalação inválida.")
        if roles is not None and (
            not isinstance(roles, dict)
            or not set(roles) <= available_ids
            or any(
                not isinstance(player_id, str)
                or not isinstance(role, str)
                or role not in MatchEngine.ROLE_SKILLS
                for player_id, role in roles.items()
            )
        ):
            raise StoreError(400, "Funções individuais inválidas.")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                """
                SELECT catalog_season_id, season_start, current_day
                FROM saves WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            if not save["catalog_season_id"]:
                raise StoreError(400, "Este save não possui elenco importado.")
            current_date = self._date_for_day(
                save["season_start"], save["current_day"]
            ).isoformat()
            if current_date != expected_date:
                raise StoreError(409, "O calendário avançou; recarregue o elenco.")
            connection.execute(
                """
                INSERT INTO career_lineups (user_id, slot, player_ids_json)
                VALUES (?, ?, ?)
                ON CONFLICT (user_id, slot) DO UPDATE SET
                    player_ids_json = excluded.player_ids_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, slot, json.dumps(player_ids, ensure_ascii=False)),
            )
            if roles is not None:
                for player_id, role in roles.items():
                    connection.execute(
                        """
                        INSERT INTO career_player_roles (
                            user_id, slot, player_id, role
                        ) VALUES (?, ?, ?, ?)
                        ON CONFLICT (user_id, slot, player_id) DO UPDATE SET
                            role = excluded.role,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (user_id, slot, player_id, role),
                    )
            updated_at = connection.execute(
                """
                SELECT updated_at FROM career_lineups
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()["updated_at"]
            saved_roles = connection.execute(
                """
                SELECT player_id, role FROM career_player_roles
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchall()
        return {
            "player_ids": player_ids,
            "roles": {row["player_id"]: row["role"] for row in saved_roles},
            "updated_at": updated_at,
        }

    def get_b_team_lineup(self, user_id: str, slot: int) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            lineup = connection.execute(
                """
                SELECT player_ids_json, updated_at
                FROM career_b_team_lineups WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
        return (
            {
                "player_ids": json.loads(lineup["player_ids_json"]),
                "updated_at": lineup["updated_at"],
            }
            if lineup
            else {"player_ids": [], "updated_at": None}
        )

    def set_b_team_lineup(
        self,
        user_id: str,
        slot: int,
        player_ids: Any,
        available_player_ids: list[str],
        expected_date: str,
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if (
            not isinstance(player_ids, list)
            or len(player_ids) != MatchEngine.STARTING_PLAYERS
            or any(not isinstance(player_id, str) or not player_id for player_id in player_ids)
            or len(set(player_ids)) != len(player_ids)
        ):
            raise StoreError(400, "Selecione exatamente 11 jogadores diferentes para o Time B.")
        available_ids = set(available_player_ids)
        if not set(player_ids) <= available_ids:
            raise StoreError(400, "O Time B inclui jogador fora do elenco ativo.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                """
                SELECT catalog_season_id, season_start, current_day
                FROM saves WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            if not save["catalog_season_id"]:
                raise StoreError(400, "Este save não possui elenco importado.")
            current_date = self._date_for_day(
                save["season_start"], save["current_day"]
            ).isoformat()
            if current_date != expected_date:
                raise StoreError(409, "O calendário avançou; recarregue o elenco.")
            first_team = connection.execute(
                """
                SELECT player_ids_json FROM career_lineups
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if first_team is None:
                raise StoreError(409, "Defina primeiro os titulares do Time A.")
            first_team_ids = set(json.loads(first_team["player_ids_json"]))
            if (
                len(first_team_ids) != MatchEngine.STARTING_PLAYERS
                or not first_team_ids <= available_ids
            ):
                raise StoreError(
                    409,
                    "Defina primeiro 11 titulares ativos para o Time A.",
                )
            if first_team_ids & set(player_ids):
                raise StoreError(400, "Os times A e B não podem escalar os mesmos atletas.")
            connection.execute(
                """
                INSERT INTO career_b_team_lineups (user_id, slot, player_ids_json)
                VALUES (?, ?, ?)
                ON CONFLICT (user_id, slot) DO UPDATE SET
                    player_ids_json = excluded.player_ids_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, slot, json.dumps(player_ids, ensure_ascii=False)),
            )
            updated_at = connection.execute(
                """
                SELECT updated_at FROM career_b_team_lineups
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()["updated_at"]
        return {"player_ids": player_ids, "updated_at": updated_at}

    def get_tactics(self, user_id: str, slot: int) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            tactics = connection.execute(
                """
                SELECT formation, style, updated_at
                FROM career_tactics WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
        return (
            dict(tactics)
            if tactics
            else {"formation": "4-4-2", "style": "balanced", "updated_at": None}
        )

    @staticmethod
    def _ensure_club_coach(
        connection: sqlite3.Connection,
        user_id: str,
        slot: int,
        club_id: str,
        simulation_seed: str,
    ) -> dict[str, Any]:
        profile = simulated_coach_profile(simulation_seed, club_id)
        reputation = simulated_coach_reputation(
            simulation_seed, club_id, profile["coach_id"]
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO career_club_coaches (
                user_id, slot, club_id, coach_id, origin, skills_json,
                reputation
            ) VALUES (?, ?, ?, ?, 'SIMULATED', ?, ?)
            """,
            (
                user_id,
                slot,
                club_id,
                profile["coach_id"],
                json.dumps(profile["skills"], sort_keys=True),
                reputation,
            ),
        )
        row = connection.execute(
            """
            SELECT coach_id, origin, skills_json, experience, reputation,
                loss_streak, matches_managed, wins, draws, losses
            FROM career_club_coaches
            WHERE user_id = ? AND slot = ? AND club_id = ?
            """,
            (user_id, slot, club_id),
        ).fetchone()
        coach = {
            "coach_id": row["coach_id"],
            "origin": row["origin"],
            "skills": json.loads(row["skills_json"]),
            "experience": row["experience"],
            "reputation": row["reputation"],
            "loss_streak": row["loss_streak"],
            "matches_managed": row["matches_managed"],
            "record": {
                "wins": row["wins"],
                "draws": row["draws"],
                "losses": row["losses"],
            },
        }
        connection.execute(
            """
            INSERT OR IGNORE INTO career_coach_history (
                user_id, slot, club_id, coach_id, origin, skills_json,
                experience, reputation, loss_streak, matches_managed, wins,
                draws, losses, appointed_at, active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 1)
            """,
            (
                user_id,
                slot,
                club_id,
                coach["coach_id"],
                coach["origin"],
                json.dumps(coach["skills"], sort_keys=True),
                coach["experience"],
                coach["reputation"],
                coach["loss_streak"],
                coach["matches_managed"],
                coach["record"]["wins"],
                coach["record"]["draws"],
                coach["record"]["losses"],
            ),
        )
        return coach

    def get_club_coach(self, user_id: str, slot: int) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
        return {
            "coach_id": None,
            "origin": "USER_CONTROLLED",
            "skills": None,
            "experience": None,
            "reputation": None,
            "matches_managed": None,
            "record": None,
            "candidates": [],
            "history": [],
        }

    def appoint_club_coach(
        self, user_id: str, slot: int, coach_id: str
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not isinstance(coach_id, str) or not coach_id.strip() or len(coach_id) > 160:
            raise StoreError(400, "Selecione um treinador disponível.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
        raise StoreError(
            409,
            "Você é o técnico deste clube; a nomeação de staff é reservada à IA.",
        )

    @staticmethod
    def _record_coach_match(
        connection: sqlite3.Connection,
        user_id: str,
        slot: int,
        club_id: str,
        simulation_seed: str,
        goals_for: int,
        goals_against: int,
    ) -> dict[str, Any]:
        row = connection.execute(
            """
            SELECT coach_id, skills_json, experience, reputation,
                loss_streak, matches_managed, wins, draws, losses
            FROM career_club_coaches
            WHERE user_id = ? AND slot = ? AND club_id = ?
            """,
            (user_id, slot, club_id),
        ).fetchone()
        experience = row["experience"] + 1
        reputation_change = (
            1 if goals_for > goals_against else -1 if goals_for < goals_against else 0
        )
        reputation = max(0, min(100, row["reputation"] + reputation_change))
        loss_streak = row["loss_streak"] + 1 if goals_for < goals_against else 0
        skills = develop_coach_skills(
            json.loads(row["skills_json"]),
            simulation_seed,
            row["coach_id"],
            experience,
        )
        connection.execute(
            """
            UPDATE career_club_coaches
            SET experience = ?, reputation = ?, loss_streak = ?, skills_json = ?,
                matches_managed = matches_managed + 1,
                wins = wins + ?, draws = draws + ?, losses = losses + ?
            WHERE user_id = ? AND slot = ? AND club_id = ?
            """,
            (
                experience,
                reputation,
                loss_streak,
                json.dumps(skills, sort_keys=True),
                int(goals_for > goals_against),
                int(goals_for == goals_against),
                int(goals_for < goals_against),
                user_id,
                slot,
                club_id,
            ),
        )
        connection.execute(
            """
            UPDATE career_coach_history
            SET experience = ?, reputation = ?, loss_streak = ?, skills_json = ?,
                matches_managed = matches_managed + 1,
                wins = wins + ?, draws = draws + ?, losses = losses + ?
            WHERE user_id = ? AND slot = ? AND club_id = ?
                AND coach_id = ? AND active = 1
            """,
            (
                experience,
                reputation,
                loss_streak,
                json.dumps(skills, sort_keys=True),
                int(goals_for > goals_against),
                int(goals_for == goals_against),
                int(goals_for < goals_against),
                user_id,
                slot,
                club_id,
                row["coach_id"],
            ),
        )
        return {
            "coach_id": row["coach_id"],
            "origin": "SIMULATED",
            "experience": experience,
            "reputation": reputation,
            "loss_streak": loss_streak,
            "matches_managed": row["matches_managed"] + 1,
            "record": {
                "wins": row["wins"] + int(goals_for > goals_against),
                "draws": row["draws"] + int(goals_for == goals_against),
                "losses": row["losses"] + int(goals_for < goals_against),
            },
        }

    @staticmethod
    def _review_ai_coach(
        connection: sqlite3.Connection,
        user_id: str,
        slot: int,
        club_id: str,
        controlled_club_id: str,
        simulation_seed: str,
        occurred_on: str,
        match_record: dict[str, Any],
    ) -> dict[str, Any] | None:
        if club_id == controlled_club_id or not should_replace_ai_coach(
            match_record["loss_streak"], match_record["record"]
        ):
            return None
        current = connection.execute(
            """
            SELECT coach_id FROM career_club_coaches
            WHERE user_id = ? AND slot = ? AND club_id = ?
            """,
            (user_id, slot, club_id),
        ).fetchone()
        if current is None or current["coach_id"] != match_record["coach_id"]:
            return None

        appointment_number = connection.execute(
            """
            SELECT COUNT(*) AS count FROM career_coach_history
            WHERE user_id = ? AND slot = ? AND club_id = ?
            """,
            (user_id, slot, club_id),
        ).fetchone()["count"] + 1
        successor = simulated_coach_successor(
            simulation_seed, club_id, appointment_number
        )
        connection.execute(
            """
            UPDATE career_coach_history
            SET active = 0, released_at = ?
            WHERE user_id = ? AND slot = ? AND club_id = ?
                AND coach_id = ? AND active = 1
            """,
            (
                occurred_on,
                user_id,
                slot,
                club_id,
                current["coach_id"],
            ),
        )
        connection.execute(
            """
            UPDATE career_club_coaches
            SET coach_id = ?, origin = 'SIMULATED', skills_json = ?,
                experience = 0, reputation = ?, loss_streak = 0,
                matches_managed = 0, wins = 0, draws = 0, losses = 0,
                created_at = CURRENT_TIMESTAMP
            WHERE user_id = ? AND slot = ? AND club_id = ?
            """,
            (
                successor["coach_id"],
                json.dumps(successor["skills"], sort_keys=True),
                successor["reputation"],
                user_id,
                slot,
                club_id,
            ),
        )
        connection.execute(
            """
            INSERT INTO career_coach_history (
                user_id, slot, club_id, coach_id, origin, skills_json,
                experience, reputation, loss_streak, matches_managed, wins,
                draws, losses, appointed_at, active
            ) VALUES (?, ?, ?, ?, 'SIMULATED', ?, 0, ?, 0, 0, 0, 0, 0, ?, 1)
            """,
            (
                user_id,
                slot,
                club_id,
                successor["coach_id"],
                json.dumps(successor["skills"], sort_keys=True),
                successor["reputation"],
                occurred_on,
            ),
        )
        connection.execute(
            """
            INSERT INTO career_events (
                id, user_id, slot, idempotency_key, event_type, occurred_at,
                actor_id, payload_json, reason_codes_json
            ) VALUES (?, ?, ?, ?, 'AI_COACH_REPLACED', ?, ?, ?, ?)
            ON CONFLICT (user_id, slot, idempotency_key) DO NOTHING
            """,
            (
                str(uuid.uuid4()),
                user_id,
                slot,
                f"ai-coach-review:{club_id}:{successor['coach_id']}",
                f"{occurred_on}T23:59:59Z",
                club_id,
                json.dumps(
                    {
                        "club_id": club_id,
                        "previous_coach_id": current["coach_id"],
                        "coach_id": successor["coach_id"],
                        "reason": "FIVE_LOSSES_AND_OVERALL_NEGATIVE_RECORD",
                        "form": {
                            "loss_streak": match_record["loss_streak"],
                            **match_record["record"],
                        },
                        "origin": "SIMULATED",
                    },
                    sort_keys=True,
                ),
                json.dumps(
                    [
                        "AI_CLUB_DECISION",
                        "FIVE_CONSECUTIVE_LOSSES",
                        "OVERALL_NEGATIVE_RECORD",
                        "SIMULATED_COACH",
                    ]
                ),
            ),
        )
        return {
            "club_id": club_id,
            "previous_coach_id": current["coach_id"],
            "coach_id": successor["coach_id"],
            "origin": "SIMULATED",
            "reason": "FIVE_LOSSES_AND_OVERALL_NEGATIVE_RECORD",
        }

    def get_market_simulation_seed(self, user_id: str, slot: int) -> str:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                """
                SELECT simulation_seed FROM saves
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
        if save is None:
            raise StoreError(404, "Save não encontrado.")
        return save["simulation_seed"]

    def get_market_squad_profile(
        self,
        user_id: str,
        slot: int,
        player_ids: list[str],
        as_of_date: str,
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if (
            not isinstance(player_ids, list)
            or len(player_ids) > 500
            or any(not isinstance(player_id, str) or not player_id for player_id in player_ids)
            or len(player_ids) != len(set(player_ids))
        ):
            raise StoreError(400, "Elenco inválido para avaliação de mercado.")
        try:
            date.fromisoformat(as_of_date)
        except (TypeError, ValueError) as error:
            raise StoreError(400, "Data da avaliação de mercado inválida.") from error
        if date.fromisoformat(as_of_date).isoformat() != as_of_date:
            raise StoreError(400, "Data da avaliação de mercado inválida.")
        with self._connect() as connection:
            save = connection.execute(
                """
                SELECT simulation_seed FROM saves
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            if not player_ids:
                return {
                    "technical_profile_mean": None,
                    "rating_basis": "UNAVAILABLE",
                    "player_count": 0,
                }
            player_scores: list[float] = []
            origins: set[str] = set()
            for player_id in player_ids:
                ratings, player_origins = self._technical_ratings(
                    connection, player_id, save["simulation_seed"], as_of_date
                )
                player_scores.append(
                    sum(ratings.values()) / len(MatchEngine.TECHNICAL_SKILLS)
                )
                origins.update(player_origins.values())
        rating_basis = (
            "VERIFIED"
            if origins == {"REAL"}
            else "SIMULATED"
            if origins == {"SIMULATED"}
            else "MIXED"
        )
        return {
            "technical_profile_mean": round(
                sum(player_scores) / len(player_scores), 2
            ),
            "rating_basis": rating_basis,
            "player_count": len(player_scores),
        }

    def set_tactics(
        self, user_id: str, slot: int, formation: Any, style: Any
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not isinstance(formation, str) or formation not in MatchEngine.FORMATION_EFFECTS:
            raise StoreError(400, "Formação tática inválida.")
        if not isinstance(style, str) or style not in MatchEngine.STYLE_EFFECTS:
            raise StoreError(400, "Estilo tático inválido.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            connection.execute(
                """
                INSERT INTO career_tactics (user_id, slot, formation, style)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (user_id, slot) DO UPDATE SET
                    formation = excluded.formation,
                    style = excluded.style,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, slot, formation, style),
            )
            updated_at = connection.execute(
                """
                SELECT updated_at FROM career_tactics
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()["updated_at"]
        return {
            "formation": formation,
            "style": style,
            "updated_at": updated_at,
        }

    @staticmethod
    def _market_shortlist_rows(
        connection: sqlite3.Connection, user_id: str, slot: int
    ) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in connection.execute(
                """
                SELECT player_id, player_name, club_id, club_name, position,
                    contract_start_date, contract_end_date,
                    source, license, source_date, added_at
                FROM career_market_shortlists
                WHERE user_id = ? AND slot = ?
                ORDER BY added_at, player_name
                """,
                (user_id, slot),
            ).fetchall()
        ]

    def get_market_shortlist_targets(
        self, user_id: str, slot: int
    ) -> list[dict[str, Any]]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            return self._market_shortlist_rows(connection, user_id, slot)

    def get_market_shortlist(self, user_id: str, slot: int) -> list[str]:
        return [
            target["player_id"]
            for target in self.get_market_shortlist_targets(user_id, slot)
        ]

    def get_youth_academy(self, user_id: str, slot: int) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                """
                SELECT club_id, season_start, current_day, simulation_seed
                FROM saves WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            current_date = self._date_for_day(
                save["season_start"], save["current_day"]
            )
            intake_year = current_date.year
            records = connection.execute(
                """
                SELECT intake_year, prospect_id, requested_at, due_date, report_json
                FROM career_youth_scouting
                WHERE user_id = ? AND slot = ?
                ORDER BY intake_year DESC, requested_at DESC
                """,
                (user_id, slot),
            ).fetchall()
            records_by_id = {
                (row["intake_year"], row["prospect_id"]): row for row in records
            }
            updated_records: dict[tuple[int, str], dict[str, Any]] = {}
            for row in records:
                record = dict(row)
                key = (record["intake_year"], record["prospect_id"])
                if record["report_json"] is None and date.fromisoformat(
                    record["due_date"]
                ) <= current_date:
                    intake = generate_youth_intake(
                        save["simulation_seed"],
                        save["club_id"],
                        record["intake_year"],
                    )
                    prospect = next(
                        (
                            item
                            for item in intake
                            if item["prospect_id"] == record["prospect_id"]
                        ),
                        None,
                    )
                    if prospect is None:
                        raise StoreError(500, "Prospecto observado não encontrado.")
                    report = scout_youth_prospect(
                        save["simulation_seed"], prospect
                    )
                    record["report_json"] = json.dumps(
                        report, ensure_ascii=False, sort_keys=True
                    )
                    connection.execute(
                        """
                        UPDATE career_youth_scouting SET report_json = ?
                        WHERE user_id = ? AND slot = ? AND intake_year = ?
                            AND prospect_id = ?
                        """,
                        (
                            record["report_json"],
                            user_id,
                            slot,
                            record["intake_year"],
                            record["prospect_id"],
                        ),
                    )
                updated_records[key] = record

            current_intake = generate_youth_intake(
                save["simulation_seed"], save["club_id"], intake_year
            )
            prospects = []
            for prospect in current_intake:
                record = records_by_id.get((intake_year, prospect["prospect_id"]))
                if record is None:
                    status = "AVAILABLE"
                    due_date = None
                    report = None
                else:
                    current_record = updated_records[
                        (intake_year, prospect["prospect_id"])
                    ]
                    status = (
                        "REPORTED"
                        if current_record["report_json"] is not None
                        else "SCOUTING"
                    )
                    due_date = current_record["due_date"]
                    report = (
                        json.loads(current_record["report_json"])
                        if current_record["report_json"] is not None
                        else None
                    )
                prospects.append(
                    {
                        key: value
                        for key, value in prospect.items()
                        if key != "potential"
                    }
                    | {
                        "status": status,
                        "report_due_date": due_date,
                        "scouting_report": report,
                    }
                )

            history = []
            for row in records:
                record = updated_records[(row["intake_year"], row["prospect_id"])]
                intake = generate_youth_intake(
                    save["simulation_seed"], save["club_id"], row["intake_year"]
                )
                prospect = next(
                    item
                    for item in intake
                    if item["prospect_id"] == row["prospect_id"]
                )
                history.append(
                    {
                        "prospect_id": prospect["prospect_id"],
                        "name": prospect["name"],
                        "intake_year": row["intake_year"],
                        "origin": prospect["origin"],
                        "status": (
                            "REPORTED"
                            if record["report_json"] is not None
                            else "SCOUTING"
                        ),
                        "report_due_date": record["due_date"],
                        "scouting_report": (
                            json.loads(record["report_json"])
                            if record["report_json"] is not None
                            else None
                        ),
                    }
                )
            used = sum(
                1 for row in records if row["intake_year"] == intake_year
            )
            return {
                "intake_year": intake_year,
                "prospects": prospects,
                "scouting_history": history,
                "scouting_slots_used": used,
                "scouting_slots_total": SCOUTING_LIMIT_PER_INTAKE,
                "scouting_days": SCOUTING_DAYS,
                "origin": "SIMULATED",
                "disclaimer": (
                    "Prospectos e avaliações são simulados; não são registros "
                    "biográficos de atletas reais. Potencial não é garantia."
                ),
            }

    def scout_youth_prospect(
        self, user_id: str, slot: int, prospect_id: str
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not isinstance(prospect_id, str) or not prospect_id:
            raise StoreError(400, "Prospecto inválido.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                """
                SELECT club_id, season_start, current_day, simulation_seed
                FROM saves WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            current_date = self._date_for_day(
                save["season_start"], save["current_day"]
            )
            intake_year = current_date.year
            prospects = generate_youth_intake(
                save["simulation_seed"], save["club_id"], intake_year
            )
            if prospect_id not in {item["prospect_id"] for item in prospects}:
                raise StoreError(400, "Prospecto não pertence à base deste save.")
            existing = connection.execute(
                """
                SELECT 1 FROM career_youth_scouting
                WHERE user_id = ? AND slot = ? AND intake_year = ?
                    AND prospect_id = ?
                """,
                (user_id, slot, intake_year, prospect_id),
            ).fetchone()
            if existing is None:
                used = connection.execute(
                    """
                    SELECT COUNT(*) AS count FROM career_youth_scouting
                    WHERE user_id = ? AND slot = ? AND intake_year = ?
                    """,
                    (user_id, slot, intake_year),
                ).fetchone()["count"]
                if used >= SCOUTING_LIMIT_PER_INTAKE:
                    raise StoreError(
                        409,
                        "Limite de observações desta temporada da base atingido.",
                    )
                due_date = current_date + timedelta(days=SCOUTING_DAYS)
                connection.execute(
                    """
                    INSERT INTO career_youth_scouting (
                        user_id, slot, intake_year, prospect_id,
                        requested_at, due_date
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        slot,
                        intake_year,
                        prospect_id,
                        current_date.isoformat(),
                        due_date.isoformat(),
                    ),
                )
        return self.get_youth_academy(user_id, slot)

    def add_market_target(
        self, user_id: str, slot: int, candidate: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not isinstance(candidate, dict):
            raise StoreError(400, "Dados do atleta inválidos.")
        required_fields = (
            "player_id",
            "player_name",
            "club_id",
            "club_name",
            "source",
            "license",
            "source_date",
        )
        if any(
            not isinstance(candidate.get(field), str)
            or not candidate[field].strip()
            for field in required_fields
        ) or len(candidate["player_id"]) > 160:
            raise StoreError(400, "ID de atleta inválido.")
        if candidate.get("position") is not None and not isinstance(
            candidate["position"], str
        ):
            raise StoreError(400, "Posição do atleta inválida.")
        for field in ("contract_start_date", "contract_end_date"):
            value = candidate.get(field)
            if value is not None:
                try:
                    is_valid_date = date.fromisoformat(value).isoformat() == value
                except (TypeError, ValueError):
                    is_valid_date = False
                if not is_valid_date:
                    raise StoreError(400, "Data contratual do atleta inválida.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            connection.execute(
                """
                INSERT INTO career_market_shortlists (
                    user_id, slot, player_id, player_name, club_id, club_name,
                    position, contract_start_date, contract_end_date,
                    source, license, source_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id, slot, player_id) DO UPDATE SET
                    player_name = excluded.player_name,
                    club_id = excluded.club_id,
                    club_name = excluded.club_name,
                    position = excluded.position,
                    contract_start_date = excluded.contract_start_date,
                    contract_end_date = excluded.contract_end_date,
                    source = excluded.source,
                    license = excluded.license,
                    source_date = excluded.source_date,
                    added_at = CURRENT_TIMESTAMP
                """,
                (
                    user_id,
                    slot,
                    candidate["player_id"],
                    candidate["player_name"],
                    candidate["club_id"],
                    candidate["club_name"],
                    candidate.get("position"),
                    candidate.get("contract_start_date"),
                    candidate.get("contract_end_date"),
                    candidate["source"],
                    candidate["license"],
                    candidate["source_date"],
                ),
            )
            return self._market_shortlist_rows(connection, user_id, slot)

    def remove_market_target(
        self, user_id: str, slot: int, player_id: str
    ) -> list[dict[str, Any]]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not isinstance(player_id, str) or not player_id.strip() or len(player_id) > 160:
            raise StoreError(400, "ID de atleta inválido.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            connection.execute(
                """
                DELETE FROM career_market_shortlists
                WHERE user_id = ? AND slot = ? AND player_id = ?
                """,
                (user_id, slot, player_id),
            )
            return self._market_shortlist_rows(connection, user_id, slot)

    @staticmethod
    def _date_for_day(season_start: int, current_day: int) -> date:
        if current_day < 1:
            raise StoreError(500, "O dia atual do save está inválido.")
        try:
            return date(season_start, 1, 1) + timedelta(days=current_day - 1)
        except (OverflowError, ValueError) as error:
            raise StoreError(400, "A data da carreira excede o calendário suportado.") from error

    @staticmethod
    def _encode_scheduled_event(
        event_key: Any,
        event_type: Any,
        due_date: Any,
        payload: Any,
        reason_codes: Any,
    ) -> tuple[str, str, str, str, str]:
        if not isinstance(event_key, str) or not event_key.strip() or len(event_key) > 160:
            raise StoreError(400, "A chave do evento é obrigatória.")
        if not isinstance(event_type, str) or not re.fullmatch(
            r"[A-Z][A-Z0-9_]{0,59}", event_type
        ):
            raise StoreError(400, "Tipo de evento inválido.")
        if not isinstance(payload, dict) or (
            reason_codes is not None
            and (
                not isinstance(reason_codes, list)
                or any(
                    not isinstance(code, str) or not code.strip()
                    for code in reason_codes
                )
            )
        ):
            raise StoreError(400, "Payload e códigos de motivo possuem formato inválido.")
        if event_type in {"FIXTURE", "FRIENDLY"} and (
            not isinstance(payload.get("fixture_id"), str)
            or not payload["fixture_id"]
            or not isinstance(payload.get("home_club_id"), str)
            or not isinstance(payload.get("away_club_id"), str)
            or payload["home_club_id"] == payload["away_club_id"]
        ):
            raise StoreError(400, "Partida agendada precisa identificar seus dois clubes.")
        if event_type in {"FIXTURE", "FRIENDLY"}:
            for key in ("home_player_ids", "away_player_ids"):
                player_ids = payload.get(key, [])
                if (
                    not isinstance(player_ids, list)
                    or any(not isinstance(player_id, str) or not player_id for player_id in player_ids)
                    or len(player_ids) != len(set(player_ids))
                ):
                    raise StoreError(400, "IDs de jogadores da partida inválidos.")
        try:
            parsed_date = date.fromisoformat(due_date)
            if parsed_date.isoformat() != due_date:
                raise ValueError
            payload_json = json.dumps(
                payload, ensure_ascii=False, allow_nan=False, sort_keys=True
            )
            reason_codes_json = json.dumps(
                reason_codes or [], ensure_ascii=False, allow_nan=False
            )
        except (TypeError, ValueError) as error:
            raise StoreError(400, "Data ou conteúdo do evento inválido.") from error
        return (
            event_key,
            event_type,
            parsed_date.isoformat(),
            payload_json,
            reason_codes_json,
        )

    def schedule_event(
        self,
        user_id: str,
        slot: int,
        event_key: str,
        event_type: str,
        due_date: str,
        payload: dict[str, Any],
        reason_codes: list[str] | None = None,
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        encoded = self._encode_scheduled_event(
            event_key, event_type, due_date, payload, reason_codes
        )
        event_key, event_type, due_date, payload_json, reason_codes_json = encoded
        due = date.fromisoformat(due_date)

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                """
                SELECT season_start, current_day FROM saves
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            existing = connection.execute(
                """
                SELECT id, event_type, due_date, payload_json, reason_codes_json
                FROM scheduled_events
                WHERE user_id = ? AND slot = ? AND event_key = ?
                """,
                (user_id, slot, event_key),
            ).fetchone()
            if existing:
                if (
                    existing["event_type"] != event_type
                    or existing["due_date"] != due_date
                    or existing["payload_json"] != payload_json
                    or existing["reason_codes_json"] != reason_codes_json
                ):
                    raise StoreError(409, "A chave já foi usada por outro evento.")
                return {
                    "id": existing["id"],
                    "event_key": event_key,
                    "event_type": existing["event_type"],
                    "due_date": existing["due_date"],
                    "payload": json.loads(existing["payload_json"]),
                    "reason_codes": json.loads(existing["reason_codes_json"]),
                    "duplicate": True,
                }
            if event_type in {"FIXTURE", "FRIENDLY"}:
                conflict = connection.execute(
                    """
                    SELECT event_type FROM scheduled_events
                    WHERE user_id = ? AND slot = ? AND due_date = ?
                        AND status = 'scheduled'
                        AND event_type IN ('FIXTURE', 'FRIENDLY')
                    LIMIT 1
                    """,
                    (user_id, slot, due_date),
                ).fetchone()
                if conflict is not None:
                    raise StoreError(
                        409,
                        "Já existe uma partida agendada para o clube nessa data.",
                    )
            current_date = self._date_for_day(save["season_start"], save["current_day"])
            if due < current_date:
                raise StoreError(400, "O evento não pode ser agendado no passado.")
            event_id = str(uuid.uuid4())
            connection.execute(
                """
                INSERT INTO scheduled_events (
                    id, user_id, slot, event_key, event_type, due_date,
                    payload_json, reason_codes_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    user_id,
                    slot,
                    event_key,
                    event_type,
                    due_date,
                    payload_json,
                    reason_codes_json,
                ),
            )
        return {
            "id": event_id,
            "event_key": event_key,
            "event_type": event_type,
            "due_date":             due_date,
            "payload": json.loads(payload_json),
            "reason_codes": json.loads(reason_codes_json),
            "duplicate": False,
        }

    def advance_days(
        self, user_id: str, slot: int, days: int, idempotency_key: str
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 31:
            raise StoreError(400, "Avance entre 1 e 31 dias por vez.")
        if not idempotency_key.strip() or len(idempotency_key) > 160:
            raise StoreError(400, "A chave de avanço é obrigatória.")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            save = connection.execute(
                """
                SELECT season_start, current_day, simulation_seed, club_id FROM saves
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            saved_lineup = connection.execute(
                """
                SELECT player_ids_json FROM career_lineups
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            preferred_lineup_ids = (
                json.loads(saved_lineup["player_ids_json"]) if saved_lineup else []
            )
            saved_tactics = connection.execute(
                """
                SELECT formation, style FROM career_tactics
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            user_tactics = (
                dict(saved_tactics)
                if saved_tactics
                else {"formation": "4-4-2", "style": "balanced"}
            )
            previous = connection.execute(
                """
                SELECT days, result_json FROM clock_advances
                WHERE user_id = ? AND slot = ? AND idempotency_key = ?
                """,
                (user_id, slot, idempotency_key),
            ).fetchone()
            if previous:
                if previous["days"] != days:
                    raise StoreError(409, "A chave já foi usada para outro avanço.")
                return {**json.loads(previous["result_json"]), "duplicate": True}

            first_day = save["current_day"]
            processed_events = 0
            for day_number in range(first_day, first_day + days):
                event_date = self._date_for_day(save["season_start"], day_number)
                iso_date = event_date.isoformat()
                connection.execute(
                    """
                    UPDATE career_player_conditions
                    SET fitness = MIN(100.0, fitness + 5.0 + stamina_rating * 0.03)
                    WHERE user_id = ? AND slot = ?
                    """,
                    (user_id, slot),
                )
                scheduled = connection.execute(
                    """
                    SELECT id, event_key, event_type, payload_json, reason_codes_json
                    FROM scheduled_events
                    WHERE user_id = ? AND slot = ? AND status = 'scheduled'
                        AND due_date = ?
                    ORDER BY event_key
                    """,
                    (user_id, slot, iso_date),
                ).fetchall()
                for event in scheduled:
                    connection.execute(
                        """
                        INSERT INTO career_events (
                            id, user_id, slot, idempotency_key, event_type,
                            occurred_at, payload_json, reason_codes_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (user_id, slot, idempotency_key) DO NOTHING
                        """,
                        (
                            str(uuid.uuid4()),
                            user_id,
                            slot,
                            f"schedule:{event['event_key']}",
                            event["event_type"],
                            f"{iso_date}T00:00:00Z",
                            event["payload_json"],
                            event["reason_codes_json"],
                        ),
                    )
                    if event["event_type"] in {"FIXTURE", "FRIENDLY"}:
                        fixture_payload = json.loads(event["payload_json"])
                        home_player_ids = fixture_payload.get("home_player_ids", [])
                        away_player_ids = fixture_payload.get("away_player_ids", [])
                        home_players: list[dict[str, Any]] = []
                        away_players: list[dict[str, Any]] = []
                        if len(home_player_ids) >= MatchEngine.STARTING_PLAYERS and len(
                            away_player_ids
                        ) >= MatchEngine.STARTING_PLAYERS:
                            home_players = self._load_match_roster(
                                connection,
                                user_id,
                                slot,
                                home_player_ids,
                                save["simulation_seed"],
                                iso_date,
                            )
                            away_players = self._load_match_roster(
                                connection,
                                user_id,
                                slot,
                                away_player_ids,
                                save["simulation_seed"],
                                iso_date,
                            )
                        preferred_home_lineup_ids = (
                            preferred_lineup_ids
                            if save["club_id"] == fixture_payload["home_club_id"]
                            else []
                        )
                        preferred_away_lineup_ids = (
                            preferred_lineup_ids
                            if save["club_id"] == fixture_payload["away_club_id"]
                            else []
                        )
                        home_tactics = (
                            user_tactics
                            if save["club_id"] == fixture_payload["home_club_id"]
                            else None
                        )
                        away_tactics = (
                            user_tactics
                            if save["club_id"] == fixture_payload["away_club_id"]
                            else None
                        )
                        home_coach = (
                            neutral_coach_profile()
                            if save["club_id"] == fixture_payload["home_club_id"]
                            else self._ensure_club_coach(
                                connection,
                                user_id,
                                slot,
                                fixture_payload["home_club_id"],
                                save["simulation_seed"],
                            )
                        )
                        away_coach = (
                            neutral_coach_profile()
                            if save["club_id"] == fixture_payload["away_club_id"]
                            else self._ensure_club_coach(
                                connection,
                                user_id,
                                slot,
                                fixture_payload["away_club_id"],
                                save["simulation_seed"],
                            )
                        )
                        match_result = MatchEngine.simulate(
                            fixture_payload["home_club_id"],
                            fixture_payload["away_club_id"],
                            save["simulation_seed"],
                            fixture_payload["fixture_id"],
                            home_players,
                            away_players,
                            preferred_home_lineup_ids,
                            preferred_away_lineup_ids,
                            home_tactics,
                            away_tactics,
                            home_coach,
                            away_coach,
                        )
                        coach_records: dict[str, dict[str, Any]] = {}
                        for side, club_id, goals_for, goals_against in (
                            (
                                "home",
                                fixture_payload["home_club_id"],
                                match_result["home_goals"],
                                match_result["away_goals"],
                            ),
                            (
                                "away",
                                fixture_payload["away_club_id"],
                                match_result["away_goals"],
                                match_result["home_goals"],
                            ),
                        ):
                            if club_id == save["club_id"]:
                                coach_records[side] = {
                                    "coach_id": None,
                                    "origin": "USER_CONTROLLED",
                                }
                                continue
                            if event["event_type"] == "FRIENDLY":
                                coach_records[side] = {
                                    "coach_id": None,
                                    "origin": "SIMULATED_NOT_COUNTED",
                                }
                                continue
                            self._ensure_club_coach(
                                connection,
                                user_id,
                                slot,
                                club_id,
                                save["simulation_seed"],
                            )
                            coach_records[side] = self._record_coach_match(
                                connection,
                                user_id,
                                slot,
                                club_id,
                                save["simulation_seed"],
                                goals_for,
                                goals_against,
                            )
                        match_result["coach_records"] = coach_records
                        for player_update in match_result["player_updates"]:
                            connection.execute(
                                """
                                UPDATE career_player_conditions
                                SET fitness = ?, last_played_date = ?,
                                    matches_played = matches_played + 1,
                                    total_minutes = total_minutes + ?
                                WHERE user_id = ? AND slot = ? AND player_id = ?
                                """,
                                (
                                    player_update["fitness_after"],
                                    iso_date,
                                    player_update["minutes_played"],
                                    user_id,
                                    slot,
                                    player_update["player_id"],
                                ),
                            )
                        match_payload = {
                            **match_result,
                            "title": fixture_payload.get("title"),
                            "scheduled_at": fixture_payload.get("scheduled_at"),
                            "source_event_type": event["event_type"],
                            "revenue_estimate": fixture_payload.get(
                                "revenue_estimate"
                            ),
                        }
                        connection.execute(
                            """
                            INSERT INTO career_events (
                                id, user_id, slot, idempotency_key, event_type,
                                occurred_at, payload_json, reason_codes_json
                            ) VALUES (?, ?, ?, ?, 'MATCH_RESULT', ?, ?, ?)
                            ON CONFLICT (user_id, slot, idempotency_key) DO NOTHING
                            """,
                            (
                                str(uuid.uuid4()),
                                user_id,
                                slot,
                                f"match-result:{fixture_payload['fixture_id']}",
                                f"{iso_date}T23:59:58Z",
                                json.dumps(match_payload, ensure_ascii=False),
                                json.dumps(
                                    [
                                        "SIMULATED_MATCH",
                                        f"{match_result['rating_basis']}_RATING_BASIS",
                                        f"FITNESS_{match_result['fitness_coverage']}",
                                        "COACH_QUALITY_SIMULATED",
                                    ]
                                ),
                            ),
                        )
                        for side, club_id in (
                            ("home", fixture_payload["home_club_id"]),
                            ("away", fixture_payload["away_club_id"]),
                        ):
                            match_record = coach_records[side]
                            if (
                                event["event_type"] == "FRIENDLY"
                                or match_record["origin"] != "SIMULATED"
                            ):
                                continue
                            self._review_ai_coach(
                                connection,
                                user_id,
                                slot,
                                club_id,
                                save["club_id"],
                                save["simulation_seed"],
                                iso_date,
                                match_record,
                            )
                    connection.execute(
                        "UPDATE scheduled_events SET status = 'processed' WHERE id = ?",
                        (event["id"],),
                    )
                    processed_events += 1

                connection.execute(
                    """
                    INSERT INTO career_events (
                        id, user_id, slot, idempotency_key, event_type,
                        occurred_at, payload_json, reason_codes_json
                    ) VALUES (?, ?, ?, ?, 'DAY_PROCESSED', ?, ?, ?)
                    ON CONFLICT (user_id, slot, idempotency_key) DO NOTHING
                    """,
                    (
                        str(uuid.uuid4()),
                        user_id,
                        slot,
                        f"clock:{iso_date}",
                        f"{iso_date}T23:59:59Z",
                        json.dumps(
                            {"day": day_number, "date": iso_date},
                            ensure_ascii=False,
                        ),
                        json.dumps(["CLOCK_ADVANCE"]),
                    ),
                )

            new_day = first_day + days
            current_date = self._date_for_day(save["season_start"], new_day).isoformat()
            connection.execute(
                "UPDATE saves SET current_day = ? WHERE user_id = ? AND slot = ?",
                (new_day, user_id, slot),
            )
            result = {
                "current_day": new_day,
                "current_date": current_date,
                "advanced_days": days,
                "processed_events": processed_events,
            }
            connection.execute(
                """
                INSERT INTO clock_advances (
                    user_id, slot, idempotency_key, days, result_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    slot,
                    idempotency_key,
                    days,
                    json.dumps(result, ensure_ascii=False),
                ),
            )
        return {**result, "duplicate": False}

    @staticmethod
    def _verified_stamina_rating(
        connection: sqlite3.Connection, player_id: str, as_of_date: str
    ) -> dict[str, Any] | None:
        return CareerStore._verified_player_rating(
            connection, player_id, "stamina_rating", as_of_date
        )

    @staticmethod
    def _verified_player_rating(
        connection: sqlite3.Connection,
        player_id: str,
        field: str,
        as_of_date: str,
    ) -> dict[str, Any] | None:
        existing_tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if not {"entity_values", "data_sources", "world_entities"} <= existing_tables:
            return None
        rows = connection.execute(
            """
            SELECT entity_values.value_json, entity_values.origin,
                entity_values.confidence, entity_values.source_date,
                entity_values.last_checked, entity_values.valid_from,
                entity_values.valid_to, data_sources.name AS source,
                data_sources.url AS source_url, data_sources.license
            FROM entity_values
            JOIN world_entities ON world_entities.id = entity_values.entity_id
            JOIN data_sources ON data_sources.id = entity_values.source_id
            WHERE entity_values.entity_id = ?
                AND entity_values.field = ?
                AND world_entities.kind = 'player'
                AND entity_values.valid_from <= ?
                AND (entity_values.valid_to IS NULL OR entity_values.valid_to >= ?)
                AND entity_values.source_date <= ?
            ORDER BY entity_values.confidence DESC,
                entity_values.valid_from DESC, entity_values.source_date DESC
            """,
            (player_id, field, as_of_date, as_of_date, as_of_date),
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

    @staticmethod
    def _technical_ratings(
        connection: sqlite3.Connection,
        player_id: str,
        save_seed: str,
        as_of_date: str,
    ) -> tuple[dict[str, int], dict[str, str]]:
        ratings: dict[str, int] = {}
        origins: dict[str, str] = {}
        for skill in MatchEngine.TECHNICAL_SKILLS:
            verified = CareerStore._verified_player_rating(
                connection, player_id, f"{skill}_rating", as_of_date
            )
            if verified is not None:
                ratings[skill] = verified["value"]
                origins[skill] = "REAL"
                continue
            digest = hashlib.sha256(
                f"{save_seed}:{player_id}:technical-profile-v1:{skill}".encode("utf-8")
            ).digest()
            ratings[skill] = 35 + int.from_bytes(digest[:4], "big") % 56
            origins[skill] = "SIMULATED"
        return ratings, origins

    def _load_match_roster(
        self,
        connection: sqlite3.Connection,
        user_id: str,
        slot: int,
        player_ids: list[str],
        save_seed: str,
        as_of_date: str,
    ) -> list[dict[str, Any]]:
        roster: list[dict[str, Any]] = []
        for player_id in player_ids:
            state = connection.execute(
                """
                SELECT player_id, fitness, stamina_rating, rating_origin,
                    rating_source, rating_license, rating_confidence
                FROM career_player_conditions
                WHERE user_id = ? AND slot = ? AND player_id = ?
                """,
                (user_id, slot, player_id),
            ).fetchone()
            if state is None:
                verified_rating = self._verified_stamina_rating(
                    connection, player_id, as_of_date
                )
                if verified_rating is None:
                    digest = hashlib.sha256(
                        f"{save_seed}:{player_id}:stamina-profile-v1".encode("utf-8")
                    ).digest()
                    stamina_rating = 45 + int.from_bytes(digest[:4], "big") % 41
                    rating_origin = "SIMULATED"
                    rating_source = "Perfil físico simulado da carreira"
                    rating_license = None
                    rating_confidence = None
                else:
                    stamina_rating = verified_rating["value"]
                    rating_origin = verified_rating["origin"]
                    rating_source = verified_rating["source"]
                    rating_license = verified_rating["license"]
                    rating_confidence = verified_rating["confidence"]
                connection.execute(
                    """
                    INSERT INTO career_player_conditions (
                        user_id, slot, player_id, fitness, stamina_rating,
                        rating_origin, rating_source, rating_license,
                        rating_confidence
                    ) VALUES (?, ?, ?, 100, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        slot,
                        player_id,
                        stamina_rating,
                        rating_origin,
                        rating_source,
                        rating_license,
                        rating_confidence,
                    ),
                )
                state = {
                    "player_id": player_id,
                    "fitness": 100.0,
                    "stamina_rating": stamina_rating,
                    "rating_origin": rating_origin,
                    "rating_source": rating_source,
                    "rating_license": rating_license,
                    "rating_confidence": rating_confidence,
                }
            role_row = connection.execute(
                """
                SELECT role FROM career_player_roles
                WHERE user_id = ? AND slot = ? AND player_id = ?
                """,
                (user_id, slot, player_id),
            ).fetchone()
            technical_ratings, technical_origins = self._technical_ratings(
                connection, player_id, save_seed, as_of_date
            )
            roster.append(
                {
                    **dict(state),
                    "role": role_row["role"] if role_row else "balanced",
                    "technical_ratings": technical_ratings,
                    "technical_origins": technical_origins,
                }
            )
        return roster

    def get_calendar(self, user_id: str, slot: int) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                """
                SELECT season_start, current_day, club_id, catalog_season_id FROM saves
                WHERE user_id = ? AND slot = ?
                """,
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            current_date = self._date_for_day(
                save["season_start"], save["current_day"]
            ).isoformat()
            upcoming = connection.execute(
                """
                SELECT event_key, event_type, due_date, payload_json
                FROM scheduled_events
                WHERE user_id = ? AND slot = ? AND status = 'scheduled'
                    AND due_date >= ?
                ORDER BY due_date, event_key
                LIMIT 50
                """,
                (user_id, slot, current_date),
            ).fetchall()
            fixture_count = connection.execute(
                """
                SELECT COUNT(*) FROM scheduled_events
                WHERE user_id = ? AND slot = ?
                    AND event_type IN ('FIXTURE', 'FRIENDLY')
                """,
                (user_id, slot),
            ).fetchone()[0]
            recent = connection.execute(
                """
                SELECT id, event_type, occurred_at, payload_json, reason_codes_json
                FROM career_events
                WHERE user_id = ? AND slot = ?
                ORDER BY occurred_at DESC, rowid DESC
                LIMIT 20
                """,
                (user_id, slot),
            ).fetchall()
            player_conditions: list[dict[str, Any]] = []
            if save["catalog_season_id"]:
                player_conditions = [
                    dict(row)
                    for row in connection.execute(
                        """
                        SELECT DISTINCT world_entities.id AS player_id,
                            world_entities.name, career_player_conditions.fitness,
                            career_player_conditions.rating_origin,
                            career_player_conditions.last_played_date,
                            career_player_conditions.matches_played,
                            career_player_conditions.total_minutes
                        FROM career_player_conditions
                        JOIN world_entities
                            ON world_entities.id = career_player_conditions.player_id
                        JOIN squad_memberships
                            ON squad_memberships.player_id = world_entities.id
                        WHERE career_player_conditions.user_id = ?
                            AND career_player_conditions.slot = ?
                            AND squad_memberships.season_id = ?
                            AND squad_memberships.club_id = ?
                        ORDER BY career_player_conditions.fitness, world_entities.name
                        """,
                        (
                            user_id,
                            slot,
                            save["catalog_season_id"],
                            save["club_id"],
                        ),
                    ).fetchall()
                ]
        return {
            "current_day": save["current_day"],
            "current_date": current_date,
            "has_fixture_events": fixture_count > 0,
            "upcoming_events": [
                {
                    "event_key": event["event_key"],
                    "event_type": event["event_type"],
                    "due_date": event["due_date"],
                    "payload": json.loads(event["payload_json"]),
                }
                for event in upcoming
            ],
            "recent_events": [
                {
                    "id": event["id"],
                    "event_type": event["event_type"],
                    "occurred_at": event["occurred_at"],
                    "payload": json.loads(event["payload_json"]),
                    "reason_codes": json.loads(event["reason_codes_json"]),
                }
                for event in reversed(recent)
            ],
            "player_conditions": player_conditions,
        }

    def append_event(
        self,
        user_id: str,
        slot: int,
        idempotency_key: str,
        event_type: str,
        occurred_at: str,
        payload: dict[str, Any],
        reason_codes: list[str] | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        if not idempotency_key.strip() or len(idempotency_key) > 160:
            raise StoreError(400, "A chave de idempotência é obrigatória.")
        if not event_type.strip() or not occurred_at.strip():
            raise StoreError(400, "Tipo e data do evento são obrigatórios.")
        if not isinstance(payload, dict) or (
            reason_codes is not None
            and any(not isinstance(code, str) or not code.strip() for code in reason_codes)
        ):
            raise StoreError(400, "Payload e códigos de motivo possuem formato inválido.")
        try:
            payload_json = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            reason_codes_json = json.dumps(reason_codes or [], ensure_ascii=False)
        except (TypeError, ValueError) as error:
            raise StoreError(400, "O conteúdo do evento não pode ser serializado.") from error

        with self._connect() as connection:
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            event_id = str(uuid.uuid4())
            result = connection.execute(
                """
                INSERT INTO career_events (
                    id, user_id, slot, idempotency_key, event_type,
                    occurred_at, actor_id, payload_json, reason_codes_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id, slot, idempotency_key) DO NOTHING
                """,
                (
                    event_id,
                    user_id,
                    slot,
                    idempotency_key,
                    event_type.strip(),
                    occurred_at,
                    actor_id,
                    payload_json,
                    reason_codes_json,
                ),
            )
            event = connection.execute(
                """
                SELECT id, idempotency_key, event_type, occurred_at, actor_id,
                    payload_json, reason_codes_json, created_at
                FROM career_events
                WHERE user_id = ? AND slot = ? AND idempotency_key = ?
                """,
                (user_id, slot, idempotency_key),
            ).fetchone()
        return {
            "id": event["id"],
            "idempotency_key": event["idempotency_key"],
            "event_type": event["event_type"],
            "occurred_at": event["occurred_at"],
            "actor_id": event["actor_id"],
            "payload": json.loads(event["payload_json"]),
            "reason_codes": json.loads(event["reason_codes_json"]),
            "created_at": event["created_at"],
            "duplicate": result.rowcount == 0,
        }

    def list_events(self, user_id: str, slot: int) -> list[dict[str, Any]]:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            save = connection.execute(
                "SELECT 1 FROM saves WHERE user_id = ? AND slot = ?",
                (user_id, slot),
            ).fetchone()
            if save is None:
                raise StoreError(404, "Save não encontrado.")
            events = connection.execute(
                """
                SELECT id, idempotency_key, event_type, occurred_at, actor_id,
                    payload_json, reason_codes_json, created_at
                FROM career_events
                WHERE user_id = ? AND slot = ?
                ORDER BY created_at, rowid
                """,
                (user_id, slot),
            ).fetchall()
        return [
            {
                "id": event["id"],
                "idempotency_key": event["idempotency_key"],
                "event_type": event["event_type"],
                "occurred_at": event["occurred_at"],
                "actor_id": event["actor_id"],
                "payload": json.loads(event["payload_json"]),
                "reason_codes": json.loads(event["reason_codes_json"]),
                "created_at": event["created_at"],
            }
            for event in events
        ]

    def delete_save(self, user_id: str, slot: int) -> None:
        if not 1 <= slot <= SLOT_COUNT:
            raise StoreError(400, "Slot inválido.")
        with self._connect() as connection:
            result = connection.execute(
                "DELETE FROM saves WHERE user_id = ? AND slot = ?", (user_id, slot)
            )
            if result.rowcount == 0:
                raise StoreError(404, "Este slot já está vazio.")
