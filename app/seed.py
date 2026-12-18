import sqlite3

from app import services
from app.schemas import LotCreate, PlayerCreate


def seed_if_empty(conn: sqlite3.Connection) -> None:
    existing = conn.execute("SELECT COUNT(*) AS cnt FROM players").fetchone()
    existing_lots = conn.execute("SELECT COUNT(*) AS cnt FROM lots").fetchone()
    if int(existing["cnt"]) > 0 or int(existing_lots["cnt"]) > 0:
        return

    alice = services.create_player(conn, PlayerCreate(name="Алиса", initial_balance=1500))
    boris = services.create_player(conn, PlayerCreate(name="Борис", initial_balance=1200))
    viktor = services.create_player(conn, PlayerCreate(name="Виктор", initial_balance=1000))
    daria = services.create_player(conn, PlayerCreate(name="Дарья", initial_balance=2000))

    lot_shield = services.create_lot(
        conn,
        LotCreate(
            title="Золотой щит рыцаря",
            description="Редкий коллекционный предмет с бонусом +15% к защите в рейтинговых матчах.",
            category="Экипировка",
            starting_price=150,
            min_step=25,
            buyout_price=500,
        ),
    )
    lot_booster = services.create_lot(
        conn,
        LotCreate(
            title="Бустер двойного опыта ×2 (24 ч)",
            description="Удваивает получение опыта и игровых баллов во всех активностях на сутки.",
            category="Бустеры",
            starting_price=100,
            min_step=20,
            buyout_price=300,
        ),
    )
    lot_frame = services.create_lot(
        conn,
        LotCreate(
            title="Рамка профиля «Неон»",
            description="Анимированная рамка аватара для таблицы лидеров и страницы профиля.",
            category="Косметика",
            starting_price=200,
            min_step=50,
            buyout_price=750,
        ),
    )
    lot_stickers = services.create_lot(
        conn,
        LotCreate(
            title="Набор стикеров «DevOps»",
            description="Эксклюзивный набор из 16 стикеров для игрового чата.",
            category="Привилегии",
            starting_price=120,
            min_step=30,
            buyout_price=350,
        ),
    )

    # История ставок по активным лотам
    services.place_bid(conn, lot_shield.id, alice.id, 150)
    services.place_bid(conn, lot_shield.id, boris.id, 200)
    services.place_bid(conn, lot_frame.id, daria.id, 200)

    # Один завершённый лот для демонстрации статистики и таблицы лидеров
    services.place_bid(conn, lot_stickers.id, viktor.id, 150)
    services.place_bid(conn, lot_stickers.id, alice.id, 180)
    services.close_lot(conn, lot_stickers.id)

    # Оставим лот бустера без ставок — готов для первой ставки
    _ = lot_booster
