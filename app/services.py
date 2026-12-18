from datetime import datetime, timezone
import sqlite3

from app.schemas import (
    AuctionStats,
    BidOut,
    LeaderboardEntry,
    LotCreate,
    LotDetail,
    LotSummary,
    LotUpdate,
    PlaceBidResponse,
    PlayerCreate,
    PlayerDetail,
    PlayerPointsAdjust,
    PlayerSummary,
    PointTransactionOut,
)


class ServiceError(Exception):
    """Базовое исключение бизнес-логики аукциона."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def calculate_min_next_bid(
    starting_price: int,
    min_step: int,
    current_price: int,
    bids_count: int,
) -> int:
    """Минимально допустимая следующая ставка для лота."""
    if bids_count == 0 or current_price == 0:
        return starting_price
    return current_price + min_step


def evaluate_bid_validity(
    *,
    amount: int,
    min_next_bid: int,
    buyout_price: int | None,
    available_balance: int,
    current_leader_reserved_on_lot: int,
) -> tuple[int, int, bool]:
    """
    Проверяет допустимость ставки и рассчитывает итоговую сумму.

    Возвращает кортеж:
    (effective_amount, required_additional_points, triggers_buyout)
    """
    if amount < min_next_bid:
        raise ServiceError(
            400,
            f"Ставка слишком мала. Минимальная допустимая ставка: {min_next_bid} баллов",
        )

    triggers_buyout = False
    effective_amount = amount
    if buyout_price is not None and amount >= buyout_price:
        effective_amount = buyout_price
        triggers_buyout = True

    required_delta = effective_amount - current_leader_reserved_on_lot
    if required_delta > available_balance:
        raise ServiceError(
            400,
            (
                f"Недостаточно свободных баллов: требуется {required_delta}, "
                f"доступно {available_balance}"
            ),
        )

    return effective_amount, required_delta, triggers_buyout


def _record_transaction(
    conn: sqlite3.Connection,
    *,
    player_id: int,
    lot_id: int | None,
    tx_type: str,
    amount: int,
    balance_after: int,
    description: str,
) -> None:
    conn.execute(
        """
        INSERT INTO point_transactions (player_id, lot_id, tx_type, amount, balance_after, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (player_id, lot_id, tx_type, amount, balance_after, description, utc_now_str()),
    )


def _row_to_player_summary(row: sqlite3.Row) -> PlayerSummary:
    balance = int(row["balance"])
    reserved = int(row["reserved"])
    return PlayerSummary(
        id=int(row["id"]),
        name=row["name"],
        balance=balance,
        reserved=reserved,
        total_points=balance + reserved,
        won_lots_count=int(row["won_lots_count"]),
        total_spent=int(row["total_spent"]),
        created_at=row["created_at"],
    )


def _row_to_lot_summary(row: sqlite3.Row) -> LotSummary:
    starting_price = int(row["starting_price"])
    min_step = int(row["min_step"])
    current_price = int(row["current_price"])
    bids_count = int(row["bids_count"])
    buyout_price = int(row["buyout_price"]) if row["buyout_price"] is not None else None
    return LotSummary(
        id=int(row["id"]),
        title=row["title"],
        description=row["description"],
        category=row["category"],
        starting_price=starting_price,
        min_step=min_step,
        buyout_price=buyout_price,
        current_price=current_price,
        min_next_bid=calculate_min_next_bid(
            starting_price=starting_price,
            min_step=min_step,
            current_price=current_price,
            bids_count=bids_count,
        ),
        bids_count=bids_count,
        leader_id=int(row["leader_id"]) if row["leader_id"] is not None else None,
        leader_name=row["leader_name"],
        winner_id=int(row["winner_id"]) if row["winner_id"] is not None else None,
        winner_name=row["winner_name"],
        status=row["status"],
        ends_at=row["ends_at"],
        created_at=row["created_at"],
        closed_at=row["closed_at"],
    )


_PLAYER_SELECT = """
    SELECT
        p.id,
        p.name,
        p.balance,
        p.reserved,
        p.created_at,
        COUNT(DISTINCT CASE WHEN l.status = 'sold' AND l.winner_id = p.id THEN l.id END) AS won_lots_count,
        COALESCE(
            SUM(DISTINCT 0) + (
                SELECT COALESCE(SUM(l2.current_price), 0)
                FROM lots l2
                WHERE l2.status = 'sold' AND l2.winner_id = p.id
            ),
            0
        ) AS total_spent
    FROM players p
    LEFT JOIN lots l ON l.winner_id = p.id AND l.status = 'sold'
"""

_LOT_SELECT = """
    SELECT
        l.*,
        pl.name AS leader_name,
        pw.name AS winner_name,
        (SELECT COUNT(*) FROM bids b WHERE b.lot_id = l.id) AS bids_count
    FROM lots l
    LEFT JOIN players pl ON pl.id = l.leader_id
    LEFT JOIN players pw ON pw.id = l.winner_id
"""


def list_players(conn: sqlite3.Connection) -> list[PlayerSummary]:
    rows = conn.execute(
        f"{_PLAYER_SELECT} GROUP BY p.id ORDER BY (p.balance + p.reserved) DESC, p.id ASC"
    ).fetchall()
    return [_row_to_player_summary(r) for r in rows]


def get_player_summary(conn: sqlite3.Connection, player_id: int) -> PlayerSummary:
    row = conn.execute(
        f"{_PLAYER_SELECT} WHERE p.id = ? GROUP BY p.id",
        (player_id,),
    ).fetchone()
    if row is None:
        raise ServiceError(404, f"Игрок с ID {player_id} не найден")
    return _row_to_player_summary(row)


def get_player_detail(conn: sqlite3.Connection, player_id: int, limit: int = 30) -> PlayerDetail:
    summary = get_player_summary(conn, player_id)
    txs = list_transactions(conn, player_id=player_id, limit=limit)
    return PlayerDetail(**summary.model_dump(), transactions=txs)


def create_player(conn: sqlite3.Connection, data: PlayerCreate) -> PlayerDetail:
    clean_name = data.name.strip()
    if len(clean_name) < 2:
        raise ServiceError(422, "Имя игрока должно содержать минимум 2 символа")
    existing = conn.execute(
        "SELECT id FROM players WHERE py_lower(name) = py_lower(?)", (clean_name,)
    ).fetchone()
    if existing is not None:
        raise ServiceError(409, f"Игрок с именем «{clean_name}» уже существует")

    cur = conn.execute(
        "INSERT INTO players (name, balance, reserved, created_at) VALUES (?, ?, 0, ?)",
        (clean_name, data.initial_balance, utc_now_str()),
    )
    player_id = int(cur.lastrowid)
    if data.initial_balance > 0:
        _record_transaction(
            conn,
            player_id=player_id,
            lot_id=None,
            tx_type="initial",
            amount=data.initial_balance,
            balance_after=data.initial_balance,
            description="Стартовое начисление игровых баллов",
        )
    return get_player_detail(conn, player_id)


def adjust_player_points(
    conn: sqlite3.Connection, player_id: int, data: PlayerPointsAdjust
) -> PlayerDetail:
    row = conn.execute(
        "SELECT id, balance FROM players WHERE id = ?", (player_id,)
    ).fetchone()
    if row is None:
        raise ServiceError(404, f"Игрок с ID {player_id} не найден")

    new_balance = int(row["balance"]) + data.amount
    if new_balance < 0:
        raise ServiceError(
            400,
            f"Недостаточно свободных баллов для списания (доступно {row['balance']})",
        )

    conn.execute("UPDATE players SET balance = ? WHERE id = ?", (new_balance, player_id))
    tx_type = "bonus" if data.amount > 0 else "penalty"
    _record_transaction(
        conn,
        player_id=player_id,
        lot_id=None,
        tx_type=tx_type,
        amount=data.amount,
        balance_after=new_balance,
        description=data.reason.strip(),
    )
    return get_player_detail(conn, player_id)


def delete_player(conn: sqlite3.Connection, player_id: int) -> None:
    row = conn.execute("SELECT id FROM players WHERE id = ?", (player_id,)).fetchone()
    if row is None:
        raise ServiceError(404, f"Игрок с ID {player_id} не найден")

    leading = conn.execute(
        "SELECT COUNT(*) AS cnt FROM lots WHERE status = 'active' AND leader_id = ?",
        (player_id,),
    ).fetchone()
    if int(leading["cnt"]) > 0:
        raise ServiceError(
            409,
            "Нельзя удалить игрока, пока у него есть активные лидирующие ставки",
        )

    conn.execute("DELETE FROM players WHERE id = ?", (player_id,))


def list_lots(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    category: str | None = None,
    search: str | None = None,
) -> list[LotSummary]:
    clauses: list[str] = []
    params: list[object] = []

    if status:
        clauses.append("l.status = ?")
        params.append(status)
    if category:
        clauses.append("py_lower(l.category) = py_lower(?)")
        params.append(category.strip())
    if search:
        pattern = f"%{search.strip().casefold()}%"
        clauses.append("(py_lower(l.title) LIKE ? OR py_lower(l.description) LIKE ?)")
        params.extend([pattern, pattern])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"{_LOT_SELECT} {where_sql} ORDER BY CASE l.status WHEN 'active' THEN 0 WHEN 'sold' THEN 1 ELSE 2 END, l.id DESC",
        params,
    ).fetchall()
    return [_row_to_lot_summary(r) for r in rows]


def _get_lot_row(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(f"{_LOT_SELECT} WHERE l.id = ?", (lot_id,)).fetchone()
    if row is None:
        raise ServiceError(404, f"Лот с ID {lot_id} не найден")
    return row


def get_lot_detail(conn: sqlite3.Connection, lot_id: int) -> LotDetail:
    row = _get_lot_row(conn, lot_id)
    summary = _row_to_lot_summary(row)
    bid_rows = conn.execute(
        """
        SELECT b.id, b.lot_id, l.title AS lot_title, b.player_id, p.name AS player_name, b.amount, b.created_at
        FROM bids b
        JOIN players p ON p.id = b.player_id
        JOIN lots l ON l.id = b.lot_id
        WHERE b.lot_id = ?
        ORDER BY b.amount DESC, b.id DESC
        """,
        (lot_id,),
    ).fetchall()
    bids = [
        BidOut(
            id=int(b["id"]),
            lot_id=int(b["lot_id"]),
            lot_title=b["lot_title"],
            player_id=int(b["player_id"]),
            player_name=b["player_name"],
            amount=int(b["amount"]),
            created_at=b["created_at"],
        )
        for b in bid_rows
    ]
    return LotDetail(**summary.model_dump(), bids=bids)


def create_lot(conn: sqlite3.Connection, data: LotCreate) -> LotDetail:
    clean_title = data.title.strip()
    if len(clean_title) < 2:
        raise ServiceError(422, "Название лота должно содержать минимум 2 символа")
    cur = conn.execute(
        """
        INSERT INTO lots (title, description, category, starting_price, min_step, buyout_price, current_price, status, ends_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, 'active', ?, ?)
        """,
        (
            clean_title,
            data.description.strip(),
            data.category.strip() or "Общее",
            data.starting_price,
            data.min_step,
            data.buyout_price,
            data.ends_at,
            utc_now_str(),
        ),
    )
    return get_lot_detail(conn, int(cur.lastrowid))


def update_lot(conn: sqlite3.Connection, lot_id: int, data: LotUpdate) -> LotDetail:
    row = _get_lot_row(conn, lot_id)
    if row["status"] != "active":
        raise ServiceError(409, "Редактировать можно только активный лот")

    bids_count = int(row["bids_count"])
    new_starting = data.starting_price if data.starting_price is not None else int(row["starting_price"])
    if data.starting_price is not None and data.starting_price != int(row["starting_price"]) and bids_count > 0:
        raise ServiceError(409, "Нельзя изменить стартовую цену после появления ставок")

    if data.clear_buyout_price:
        new_buyout = None
    elif data.buyout_price is not None:
        new_buyout = data.buyout_price
    else:
        new_buyout = int(row["buyout_price"]) if row["buyout_price"] is not None else None

    if new_buyout is not None and new_buyout < new_starting:
        raise ServiceError(422, "Цена выкупа не может быть ниже стартовой цены")
    if new_buyout is not None and bids_count > 0 and new_buyout <= int(row["current_price"]):
        raise ServiceError(409, "Цена выкупа должна быть выше текущей ставки")

    new_title = data.title.strip() if data.title is not None else row["title"]
    if len(new_title) < 2:
        raise ServiceError(422, "Название лота должно содержать минимум 2 символа")
    new_description = data.description.strip() if data.description is not None else row["description"]
    new_category = data.category.strip() if data.category is not None else row["category"]
    new_min_step = data.min_step if data.min_step is not None else int(row["min_step"])

    conn.execute(
        """
        UPDATE lots
        SET title = ?, description = ?, category = ?, starting_price = ?, min_step = ?, buyout_price = ?
        WHERE id = ?
        """,
        (new_title, new_description, new_category, new_starting, new_min_step, new_buyout, lot_id),
    )
    return get_lot_detail(conn, lot_id)


def _refund_current_leader(
    conn: sqlite3.Connection,
    lot_row: sqlite3.Row,
    *,
    tx_type: str,
    reason: str,
) -> None:
    leader_id = lot_row["leader_id"]
    current_price = int(lot_row["current_price"])
    if leader_id is None or current_price <= 0:
        return

    leader_id = int(leader_id)
    player_row = conn.execute(
        "SELECT balance, reserved FROM players WHERE id = ?", (leader_id,)
    ).fetchone()
    if player_row is None:
        return

    new_balance = int(player_row["balance"]) + current_price
    new_reserved = max(0, int(player_row["reserved"]) - current_price)
    conn.execute(
        "UPDATE players SET balance = ?, reserved = ? WHERE id = ?",
        (new_balance, new_reserved, leader_id),
    )
    _record_transaction(
        conn,
        player_id=leader_id,
        lot_id=int(lot_row["id"]),
        tx_type=tx_type,
        amount=current_price,
        balance_after=new_balance,
        description=reason,
    )


def delete_lot(conn: sqlite3.Connection, lot_id: int) -> None:
    row = _get_lot_row(conn, lot_id)
    if row["status"] == "active" and row["leader_id"] is not None:
        _refund_current_leader(
            conn,
            row,
            tx_type="refund",
            reason=f"Возврат ставки: лот «{row['title']}» удалён",
        )
    conn.execute("DELETE FROM lots WHERE id = ?", (lot_id,))


def place_bid(
    conn: sqlite3.Connection,
    lot_id: int,
    player_id: int,
    amount: int,
) -> PlaceBidResponse:
    lot_row = _get_lot_row(conn, lot_id)
    if lot_row["status"] != "active":
        raise ServiceError(409, "Торги по этому лоту уже завершены")

    player_row = conn.execute(
        "SELECT id, name, balance, reserved FROM players WHERE id = ?", (player_id,)
    ).fetchone()
    if player_row is None:
        raise ServiceError(404, f"Игрок с ID {player_id} не найден")

    bids_count = int(lot_row["bids_count"])
    current_price = int(lot_row["current_price"])
    leader_id = int(lot_row["leader_id"]) if lot_row["leader_id"] is not None else None
    buyout_price = int(lot_row["buyout_price"]) if lot_row["buyout_price"] is not None else None

    min_next_bid = calculate_min_next_bid(
        starting_price=int(lot_row["starting_price"]),
        min_step=int(lot_row["min_step"]),
        current_price=current_price,
        bids_count=bids_count,
    )
    same_leader_reserved = current_price if leader_id == player_id else 0

    effective_amount, required_delta, triggers_buyout = evaluate_bid_validity(
        amount=amount,
        min_next_bid=min_next_bid,
        buyout_price=buyout_price,
        available_balance=int(player_row["balance"]),
        current_leader_reserved_on_lot=same_leader_reserved,
    )

    if leader_id is not None and leader_id != player_id:
        _refund_current_leader(
            conn,
            lot_row,
            tx_type="bid_release",
            reason=f"Ставка перебита по лоту «{lot_row['title']}»",
        )

    new_balance = int(player_row["balance"]) - required_delta
    now = utc_now_str()

    if triggers_buyout:
        new_reserved = max(0, int(player_row["reserved"]) - same_leader_reserved)
        conn.execute(
            "UPDATE players SET balance = ?, reserved = ? WHERE id = ?",
            (new_balance, new_reserved, player_id),
        )
        conn.execute(
            "INSERT INTO bids (lot_id, player_id, amount, created_at) VALUES (?, ?, ?, ?)",
            (lot_id, player_id, effective_amount, now),
        )
        conn.execute(
            """
            UPDATE lots
            SET current_price = ?, leader_id = ?, winner_id = ?, status = 'sold', closed_at = ?
            WHERE id = ?
            """,
            (effective_amount, player_id, player_id, now, lot_id),
        )
        _record_transaction(
            conn,
            player_id=player_id,
            lot_id=lot_id,
            tx_type="lot_win",
            amount=-required_delta,
            balance_after=new_balance,
            description=f"Мгновенный выкуп лота «{lot_row['title']}» за {effective_amount} баллов",
        )
        detail = get_lot_detail(conn, lot_id)
        return PlaceBidResponse(
            lot=detail,
            auto_bought_out=True,
            message=f"Лот мгновенно выкуплен игроком {player_row['name']} за {effective_amount} баллов",
        )

    new_reserved = int(player_row["reserved"]) + required_delta
    conn.execute(
        "UPDATE players SET balance = ?, reserved = ? WHERE id = ?",
        (new_balance, new_reserved, player_id),
    )
    conn.execute(
        "INSERT INTO bids (lot_id, player_id, amount, created_at) VALUES (?, ?, ?, ?)",
        (lot_id, player_id, effective_amount, now),
    )
    conn.execute(
        "UPDATE lots SET current_price = ?, leader_id = ? WHERE id = ?",
        (effective_amount, player_id, lot_id),
    )
    _record_transaction(
        conn,
        player_id=player_id,
        lot_id=lot_id,
        tx_type="bid_hold",
        amount=-required_delta,
        balance_after=new_balance,
        description=f"Резервирование баллов для ставки {effective_amount} по лоту «{lot_row['title']}»",
    )
    detail = get_lot_detail(conn, lot_id)
    return PlaceBidResponse(
        lot=detail,
        auto_bought_out=False,
        message=f"Ставка {effective_amount} баллов принята (лидер: {player_row['name']})",
    )


def buyout_lot(conn: sqlite3.Connection, lot_id: int, player_id: int) -> PlaceBidResponse:
    lot_row = _get_lot_row(conn, lot_id)
    if lot_row["status"] != "active":
        raise ServiceError(409, "Торги по этому лоту уже завершены")
    if lot_row["buyout_price"] is None:
        raise ServiceError(400, "Для этого лота не установлена цена мгновенного выкупа")
    return place_bid(conn, lot_id=lot_id, player_id=player_id, amount=int(lot_row["buyout_price"]))


def close_lot(conn: sqlite3.Connection, lot_id: int) -> LotDetail:
    lot_row = _get_lot_row(conn, lot_id)
    if lot_row["status"] != "active":
        raise ServiceError(409, "Лот уже закрыт")

    now = utc_now_str()
    leader_id = lot_row["leader_id"]
    current_price = int(lot_row["current_price"])

    if leader_id is None or current_price <= 0:
        conn.execute(
            "UPDATE lots SET status = 'cancelled', closed_at = ? WHERE id = ?",
            (now, lot_id),
        )
        return get_lot_detail(conn, lot_id)

    leader_id = int(leader_id)
    player_row = conn.execute(
        "SELECT balance, reserved FROM players WHERE id = ?", (leader_id,)
    ).fetchone()
    if player_row is not None:
        new_reserved = max(0, int(player_row["reserved"]) - current_price)
        conn.execute(
            "UPDATE players SET reserved = ? WHERE id = ?",
            (new_reserved, leader_id),
        )
        _record_transaction(
            conn,
            player_id=leader_id,
            lot_id=lot_id,
            tx_type="lot_win",
            amount=0,
            balance_after=int(player_row["balance"]),
            description=f"Победа в аукционе «{lot_row['title']}» за {current_price} баллов (списание резерва)",
        )

    conn.execute(
        "UPDATE lots SET status = 'sold', winner_id = ?, closed_at = ? WHERE id = ?",
        (leader_id, now, lot_id),
    )
    return get_lot_detail(conn, lot_id)


def cancel_lot(conn: sqlite3.Connection, lot_id: int) -> LotDetail:
    lot_row = _get_lot_row(conn, lot_id)
    if lot_row["status"] != "active":
        raise ServiceError(409, "Отменить можно только активный лот")

    _refund_current_leader(
        conn,
        lot_row,
        tx_type="refund",
        reason=f"Возврат ставки: лот «{lot_row['title']}» отменён",
    )
    conn.execute(
        "UPDATE lots SET status = 'cancelled', leader_id = NULL, closed_at = ? WHERE id = ?",
        (utc_now_str(), lot_id),
    )
    return get_lot_detail(conn, lot_id)


def list_recent_bids(conn: sqlite3.Connection, limit: int = 30) -> list[BidOut]:
    rows = conn.execute(
        """
        SELECT b.id, b.lot_id, l.title AS lot_title, b.player_id, p.name AS player_name, b.amount, b.created_at
        FROM bids b
        JOIN players p ON p.id = b.player_id
        JOIN lots l ON l.id = b.lot_id
        ORDER BY b.id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        BidOut(
            id=int(r["id"]),
            lot_id=int(r["lot_id"]),
            lot_title=r["lot_title"],
            player_id=int(r["player_id"]),
            player_name=r["player_name"],
            amount=int(r["amount"]),
            created_at=r["created_at"],
        )
        for r in rows
    ]


def list_transactions(
    conn: sqlite3.Connection,
    *,
    player_id: int | None = None,
    limit: int = 50,
) -> list[PointTransactionOut]:
    params: list[object] = []
    where_sql = ""
    if player_id is not None:
        where_sql = "WHERE t.player_id = ?"
        params.append(player_id)
    params.append(limit)

    rows = conn.execute(
        f"""
        SELECT
            t.id,
            t.player_id,
            p.name AS player_name,
            t.lot_id,
            l.title AS lot_title,
            t.tx_type,
            t.amount,
            t.balance_after,
            t.description,
            t.created_at
        FROM point_transactions t
        JOIN players p ON p.id = t.player_id
        LEFT JOIN lots l ON l.id = t.lot_id
        {where_sql}
        ORDER BY t.id DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    return [
        PointTransactionOut(
            id=int(r["id"]),
            player_id=int(r["player_id"]),
            player_name=r["player_name"],
            lot_id=int(r["lot_id"]) if r["lot_id"] is not None else None,
            lot_title=r["lot_title"],
            tx_type=r["tx_type"],
            amount=int(r["amount"]),
            balance_after=int(r["balance_after"]),
            description=r["description"],
            created_at=r["created_at"],
        )
        for r in rows
    ]


def get_auction_stats(conn: sqlite3.Connection) -> AuctionStats:
    lots_row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_lots,
            SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active_lots,
            SUM(CASE WHEN status = 'sold' THEN 1 ELSE 0 END) AS sold_lots,
            SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_lots,
            COALESCE(SUM(CASE WHEN status = 'sold' THEN current_price ELSE 0 END), 0) AS total_spent,
            COALESCE(MAX(CASE WHEN status = 'sold' THEN current_price ELSE 0 END), 0) AS highest_sale
        FROM lots
        """
    ).fetchone()

    players_row = conn.execute(
        "SELECT COUNT(*) AS total_players, COALESCE(SUM(reserved), 0) AS total_reserved FROM players"
    ).fetchone()

    bids_row = conn.execute("SELECT COUNT(*) AS total_bids FROM bids").fetchone()

    top_row = conn.execute(
        f"{_LOT_SELECT} WHERE l.status = 'sold' ORDER BY l.current_price DESC, l.id DESC LIMIT 1"
    ).fetchone()
    top_lot = _row_to_lot_summary(top_row) if top_row is not None else None

    players = list_players(conn)
    leaderboard = sorted(
        [
            LeaderboardEntry(
                player_id=p.id,
                player_name=p.name,
                won_lots_count=p.won_lots_count,
                total_spent=p.total_spent,
                balance=p.balance,
                reserved=p.reserved,
            )
            for p in players
        ],
        key=lambda e: (-e.won_lots_count, -e.total_spent, -e.balance, e.player_id),
    )

    return AuctionStats(
        total_lots=int(lots_row["total_lots"] or 0),
        active_lots=int(lots_row["active_lots"] or 0),
        sold_lots=int(lots_row["sold_lots"] or 0),
        cancelled_lots=int(lots_row["cancelled_lots"] or 0),
        total_players=int(players_row["total_players"] or 0),
        total_bids=int(bids_row["total_bids"] or 0),
        total_points_spent=int(lots_row["total_spent"] or 0),
        total_points_reserved=int(players_row["total_reserved"] or 0),
        highest_sale_price=int(lots_row["highest_sale"] or 0),
        top_lot=top_lot,
        leaderboard=leaderboard,
    )
