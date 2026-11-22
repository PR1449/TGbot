import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).with_name("uk_info.db")


def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_uk_db():
    with get_connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS uk_company (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                name TEXT NOT NULL,
                address TEXT NOT NULL,
                email TEXT,
                website TEXT
            );

            CREATE TABLE IF NOT EXISTS uk_contacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                phone TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS uk_working_hours (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                day TEXT NOT NULL,
                hours TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS uk_services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT
            );
            """
        )

        company = connection.execute("SELECT id FROM uk_company WHERE id = 1").fetchone()
        if company is None:
            connection.execute(
                "INSERT INTO uk_company (id, name, address, email, website) VALUES (1, ?, ?, ?, ?)",
                (
                    "Управляющая компания «Союз»",
                    "Псков, улица Госпитальная, 9А",
                    "info@soyuzuk.ru",
                    "https://soyuzuk.ru",
                ),
            )

        if connection.execute("SELECT COUNT(*) FROM uk_contacts").fetchone()[0] == 0:
            connection.executemany(
                "INSERT INTO uk_contacts (title, phone) VALUES (?, ?)",
                [
                    ("Офис / диспетчерская", "8-800-550-15-77"),
                ],
            )

        if connection.execute("SELECT COUNT(*) FROM uk_working_hours").fetchone()[0] == 0:
            connection.executemany(
                "INSERT INTO uk_working_hours (day, hours) VALUES (?, ?)",
                [
                    ("Понедельник–пятница", "Уточняйте по телефону"),
                    ("Суббота–воскресенье", "Уточняйте по телефону"),
                ],
            )

        if connection.execute("SELECT COUNT(*) FROM uk_services").fetchone()[0] == 0:
            connection.executemany(
                "INSERT INTO uk_services (title, description) VALUES (?, ?)",
                [
                    ("Приём заявок по содержанию общего имущества", "Демонстрационная запись — уточнить по договору управления"),
                    ("Вопросы по инженерным системам дома", "Демонстрационная запись — уточнить по договору управления"),
                    ("Вопросы по уборке и содержанию территории", "Демонстрационная запись — уточнить по договору управления"),
                ],
            )


def get_uk_info():
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM uk_company WHERE id = 1").fetchone()
        return dict(row) if row else None


def get_uk_contacts():
    with get_connection() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM uk_contacts ORDER BY id")]


def get_uk_hours():
    with get_connection() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM uk_working_hours ORDER BY id")]


def get_uk_services():
    with get_connection() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM uk_services ORDER BY id")]
