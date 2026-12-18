from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "auction.db"


def get_db_path() -> Path:
    env_path = os.getenv("AUCTION_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.create_function(
        "py_lower",
        1,
        lambda value: str(value).casefold() if value is not None else None,
    )
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS players (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                balance INTEGER NOT NULL DEFAULT 1000 CHECK (balance >= 0),
                reserved INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS lots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'Общее',
                starting_price INTEGER NOT NULL CHECK (starting_price > 0),
                min_step INTEGER NOT NULL DEFAULT 10 CHECK (min_step > 0),
                buyout_price INTEGER CHECK (buyout_price IS NULL OR buyout_price >= starting_price),
                current_price INTEGER NOT NULL DEFAULT 0 CHECK (current_price >= 0),
                leader_id INTEGER REFERENCES players(id) ON DELETE SET NULL,
                winner_id INTEGER REFERENCES players(id) ON DELETE SET NULL,
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'sold', 'cancelled')),
                ends_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                closed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS bids (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lot_id INTEGER NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
                player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
                amount INTEGER NOT NULL CHECK (amount > 0),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS point_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
                lot_id INTEGER REFERENCES lots(id) ON DELETE SET NULL,
                tx_type TEXT NOT NULL CHECK (
                    tx_type IN (
                        'initial',
                        'bonus',
                        'penalty',
                        'bid_hold',
                        'bid_release',
                        'lot_win',
                        'refund'
                    )
                ),
                amount INTEGER NOT NULL,
                balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
                description TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_lots_status ON lots(status);
            CREATE INDEX IF NOT EXISTS idx_bids_lot_id ON bids(lot_id);
            CREATE INDEX IF NOT EXISTS idx_tx_player_id ON point_transactions(player_id);
            """
        )
