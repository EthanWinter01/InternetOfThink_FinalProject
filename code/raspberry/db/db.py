"""SQLite data access for the Book/Borrow tables. Pure CRUD — the actual
borrow/return/fine flow from Scehema+workflow.pdf lives in decision_engine.py,
which calls these functions."""
from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

import config
from db.models import SCHEMA


def get_connection() -> sqlite3.Connection:
    # isolation_level=None (autocommit) + an explicit BEGIN IMMEDIATE in
    # session() below, so two near-simultaneous scans of the same book
    # can't both read "available" before either writes — the second one
    # blocks on the lock (up to busy_timeout) instead of racing.
    conn = sqlite3.connect(config.SQLITE_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")  # lets the webapp read while the gateway writes
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_db() -> None:
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def session():
    conn = get_connection()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---- Book ----

def get_book(conn: sqlite3.Connection, bookid: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM book WHERE bookid = ?", (bookid,)).fetchone()


def insert_book(conn: sqlite3.Connection, bookid: str, name: str | None,
                 thickness_mm: float | None, side_barcode: str | None = None) -> None:
    conn.execute(
        """INSERT INTO book (bookid, side_barcode, name, thickness, weight,
                              registered_date, book_status)
           VALUES (?, ?, ?, ?, NULL, ?, 'available')""",
        (bookid, side_barcode, name, thickness_mm, datetime.now().isoformat()),
    )


def set_book_status(conn: sqlite3.Connection, bookid: str, status: str) -> None:
    assert status in ("available", "checkout")
    conn.execute("UPDATE book SET book_status = ? WHERE bookid = ?", (status, bookid))


# ---- Borrow ----

def get_open_borrow(conn: sqlite3.Connection, bookid: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM borrow WHERE bookid = ? AND borrow_status = 'open'", (bookid,)
    ).fetchone()


def create_borrow(conn: sqlite3.Connection, bookid: str, name_borrow: str | None) -> int:
    now = datetime.now()
    due = now + timedelta(days=config.LOAN_PERIOD_DAYS)
    cur = conn.execute(
        """INSERT INTO borrow (bookid, borrowdate, duedate, name_borrow, fine, borrow_status)
           VALUES (?, ?, ?, ?, 0, 'open')""",
        (bookid, now.isoformat(), due.isoformat(), name_borrow),
    )
    return cur.lastrowid


def close_borrow(conn: sqlite3.Connection, borrow_id: int, fine_thb: float) -> None:
    conn.execute(
        "UPDATE borrow SET borrow_status = 'close', fine = ? WHERE borrow_id = ?",
        (fine_thb, borrow_id),
    )


def set_borrow_fine(conn: sqlite3.Connection, borrow_id: int, fine_thb: float) -> None:
    """Records the quoted fine on a still-open loan so it's visible (and
    stable) in the dashboard before a librarian confirms payment."""
    conn.execute("UPDATE borrow SET fine = ? WHERE borrow_id = ?", (fine_thb, borrow_id))


def recent_scans(conn: sqlite3.Connection, limit: int = 20) -> list[sqlite3.Row]:
    """For the dashboard's current-status view."""
    return conn.execute(
        """SELECT b.borrow_id, b.bookid, bk.name, b.borrowdate, b.duedate,
                  b.name_borrow, b.fine, b.borrow_status, bk.book_status
           FROM borrow b JOIN book bk ON bk.bookid = b.bookid
           ORDER BY b.borrow_id DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def all_books(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM book ORDER BY registered_date DESC").fetchall()
