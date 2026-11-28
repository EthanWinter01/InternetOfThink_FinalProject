"""Schema lifted directly from Scehema+workflow.pdf — column names match
the Thai schema doc 1:1 (ค่าปรับ -> fine) so the two stay easy to cross-
reference. book_status: 'available' | 'checkout'. borrow_status: 'open' | 'close'.
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS book (
    bookid          TEXT PRIMARY KEY,
    side_barcode    TEXT,
    name            TEXT,
    thickness       REAL,
    weight          REAL,          -- dropped sensor; stays NULL for now
    registered_date TEXT NOT NULL,
    book_status     TEXT NOT NULL CHECK (book_status IN ('available', 'checkout'))
);

CREATE TABLE IF NOT EXISTS borrow (
    borrow_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    bookid       TEXT NOT NULL REFERENCES book(bookid),
    borrowdate   TEXT NOT NULL,
    duedate      TEXT NOT NULL,
    name_borrow  TEXT,
    fine         REAL NOT NULL DEFAULT 0,
    borrow_status TEXT NOT NULL CHECK (borrow_status IN ('open', 'close'))
);

CREATE INDEX IF NOT EXISTS idx_borrow_bookid_status ON borrow(bookid, borrow_status);
"""
