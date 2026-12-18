from contextlib import asynccontextmanager
import inspect
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware

from app import services
from app.database import get_connection, init_db
from app.schemas import (
    AuctionStats,
    BidCreate,
    BidOut,
    BuyoutRequest,
    HealthResponse,
    LotCreate,
    LotDetail,
    LotStatus,
    LotSummary,
    LotUpdate,
    PlaceBidResponse,
    PlayerCreate,
    PlayerDetail,
    PlayerPointsAdjust,
    PlayerSummary,
    PointTransactionOut,
)
from app.seed import seed_if_empty


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    with get_connection() as conn:
        seed_if_empty(conn)
    yield


app = FastAPI(
    title="Аукцион за игровые баллы API",
    description=(
        "REST API серверного приложения «Аукцион за игровые баллы» (вариант 38, курсовая работа). "
        "Обеспечивает управление игроками и балансом баллов, создание лотов, проведение торгов "
        "с резервированием ставок, мгновенный выкуп, закрытие/отмену лотов и аналитику."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

_cors_kwargs = {
    "allow_origins": ["*"],
    "allow_credentials": False,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}
if "allow_private_network" in inspect.signature(CORSMiddleware.__init__).parameters:
    _cors_kwargs["allow_private_network"] = True

app.add_middleware(CORSMiddleware, **_cors_kwargs)


@app.middleware("http")
async def add_private_network_header(request: Request, call_next):
    response: Response = await call_next(request)
    if request.headers.get("access-control-request-private-network") == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


def _handle_service_error(exc: services.ServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@app.get("/health", response_model=HealthResponse, tags=["Служебные"])
def health_check() -> HealthResponse:
    with get_connection() as conn:
        lots_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0) AS active
            FROM lots
            """
        ).fetchone()
        players_row = conn.execute("SELECT COUNT(*) AS cnt FROM players").fetchone()
    return HealthResponse(
        status="ok",
        service="points-auction-api",
        lots_count=int(lots_row["total"]),
        active_lots_count=int(lots_row["active"]),
        players_count=int(players_row["cnt"]),
    )


@app.get("/api/players", response_model=list[PlayerSummary], tags=["Игроки"])
def list_players() -> list[PlayerSummary]:
    with get_connection() as conn:
        return services.list_players(conn)


@app.post(
    "/api/players",
    response_model=PlayerDetail,
    status_code=status.HTTP_201_CREATED,
    tags=["Игроки"],
)
def create_player(data: PlayerCreate) -> PlayerDetail:
    with get_connection() as conn:
        try:
            return services.create_player(conn, data)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.get("/api/players/{player_id}", response_model=PlayerDetail, tags=["Игроки"])
def get_player(player_id: int) -> PlayerDetail:
    with get_connection() as conn:
        try:
            return services.get_player_detail(conn, player_id)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.post("/api/players/{player_id}/points", response_model=PlayerDetail, tags=["Игроки"])
def adjust_player_points(player_id: int, data: PlayerPointsAdjust) -> PlayerDetail:
    with get_connection() as conn:
        try:
            return services.adjust_player_points(conn, player_id, data)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.delete(
    "/api/players/{player_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Игроки"],
)
def delete_player(player_id: int) -> Response:
    with get_connection() as conn:
        try:
            services.delete_player(conn, player_id)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/lots", response_model=list[LotSummary], tags=["Лоты"])
def list_lots(
    lot_status: LotStatus | None = Query(
        default=None, alias="status", description="Фильтр по статусу: active, sold, cancelled"
    ),
    category: str | None = Query(default=None, description="Фильтр по категории"),
    search: str | None = Query(default=None, description="Поиск по названию или описанию"),
) -> list[LotSummary]:
    with get_connection() as conn:
        return services.list_lots(conn, status=lot_status, category=category, search=search)


@app.post(
    "/api/lots",
    response_model=LotDetail,
    status_code=status.HTTP_201_CREATED,
    tags=["Лоты"],
)
def create_lot(data: LotCreate) -> LotDetail:
    with get_connection() as conn:
        try:
            return services.create_lot(conn, data)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.get("/api/lots/{lot_id}", response_model=LotDetail, tags=["Лоты"])
def get_lot(lot_id: int) -> LotDetail:
    with get_connection() as conn:
        try:
            return services.get_lot_detail(conn, lot_id)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.put("/api/lots/{lot_id}", response_model=LotDetail, tags=["Лоты"])
def update_lot(lot_id: int, data: LotUpdate) -> LotDetail:
    with get_connection() as conn:
        try:
            return services.update_lot(conn, lot_id, data)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.delete(
    "/api/lots/{lot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Лоты"],
)
def delete_lot(lot_id: int) -> Response:
    with get_connection() as conn:
        try:
            services.delete_lot(conn, lot_id)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/api/lots/{lot_id}/bids", response_model=PlaceBidResponse, tags=["Торги"])
def place_bid(lot_id: int, data: BidCreate) -> PlaceBidResponse:
    with get_connection() as conn:
        try:
            return services.place_bid(conn, lot_id=lot_id, player_id=data.player_id, amount=data.amount)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.post("/api/lots/{lot_id}/buyout", response_model=PlaceBidResponse, tags=["Торги"])
def buyout_lot(lot_id: int, data: BuyoutRequest) -> PlaceBidResponse:
    with get_connection() as conn:
        try:
            return services.buyout_lot(conn, lot_id=lot_id, player_id=data.player_id)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.post("/api/lots/{lot_id}/close", response_model=LotDetail, tags=["Торги"])
def close_lot(lot_id: int) -> LotDetail:
    with get_connection() as conn:
        try:
            return services.close_lot(conn, lot_id)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.post("/api/lots/{lot_id}/cancel", response_model=LotDetail, tags=["Торги"])
def cancel_lot(lot_id: int) -> LotDetail:
    with get_connection() as conn:
        try:
            return services.cancel_lot(conn, lot_id)
        except services.ServiceError as exc:
            raise _handle_service_error(exc) from exc


@app.get("/api/bids", response_model=list[BidOut], tags=["Статистика и журнал"])
def list_bids(
    limit: int = Query(default=30, ge=1, le=200, description="Максимальное число записей"),
) -> list[BidOut]:
    with get_connection() as conn:
        return services.list_recent_bids(conn, limit=limit)


@app.get(
    "/api/transactions",
    response_model=list[PointTransactionOut],
    tags=["Статистика и журнал"],
)
def list_transactions(
    player_id: int | None = Query(default=None, ge=1, description="Фильтр по игроку"),
    limit: int = Query(default=50, ge=1, le=200, description="Максимальное число записей"),
) -> list[PointTransactionOut]:
    with get_connection() as conn:
        return services.list_transactions(conn, player_id=player_id, limit=limit)


@app.get("/api/stats", response_model=AuctionStats, tags=["Статистика и журнал"])
def get_stats() -> AuctionStats:
    with get_connection() as conn:
        return services.get_auction_stats(conn)
