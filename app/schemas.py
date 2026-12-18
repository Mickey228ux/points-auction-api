from typing import Literal

from pydantic import BaseModel, Field, model_validator

LotStatus = Literal["active", "sold", "cancelled"]
TransactionType = Literal[
    "initial",
    "bonus",
    "penalty",
    "bid_hold",
    "bid_release",
    "lot_win",
    "refund",
]


class HealthResponse(BaseModel):
    status: str = Field(..., examples=["ok"])
    service: str = Field(..., examples=["points-auction-api"])
    lots_count: int = Field(..., ge=0)
    active_lots_count: int = Field(..., ge=0)
    players_count: int = Field(..., ge=0)


class PlayerCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=60, description="Имя игрока")
    initial_balance: int = Field(
        default=1000,
        ge=0,
        le=1_000_000,
        description="Стартовый баланс игровых баллов",
    )


class PlayerPointsAdjust(BaseModel):
    amount: int = Field(
        ...,
        ge=-1_000_000,
        le=1_000_000,
        description="Изменение баланса (положительное — начисление, отрицательное — списание)",
    )
    reason: str = Field(
        default="Корректировка баллов",
        min_length=2,
        max_length=160,
        description="Причина операции",
    )

    @model_validator(mode="after")
    def amount_must_be_nonzero(self) -> "PlayerPointsAdjust":
        if self.amount == 0:
            raise ValueError("Сумма корректировки должна быть отлична от нуля")
        return self


class PlayerSummary(BaseModel):
    id: int
    name: str
    balance: int
    reserved: int
    total_points: int
    won_lots_count: int
    total_spent: int
    created_at: str


class PointTransactionOut(BaseModel):
    id: int
    player_id: int
    player_name: str
    lot_id: int | None
    lot_title: str | None
    tx_type: TransactionType
    amount: int
    balance_after: int
    description: str
    created_at: str


class PlayerDetail(PlayerSummary):
    transactions: list[PointTransactionOut]


class LotCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=120, description="Название лота")
    description: str = Field(default="", max_length=1000, description="Описание лота")
    category: str = Field(default="Общее", min_length=1, max_length=60, description="Категория")
    starting_price: int = Field(..., ge=1, le=1_000_000, description="Начальная цена в баллах")
    min_step: int = Field(default=10, ge=1, le=100_000, description="Минимальный шаг ставки")
    buyout_price: int | None = Field(
        default=None,
        ge=1,
        le=10_000_000,
        description="Цена мгновенного выкупа (опционально)",
    )
    ends_at: str | None = Field(
        default=None,
        description="Дата и время окончания торгов в формате ISO 8601 (опционально)",
    )

    @model_validator(mode="after")
    def validate_buyout(self) -> "LotCreate":
        if self.buyout_price is not None and self.buyout_price < self.starting_price:
            raise ValueError("Цена выкупа не может быть ниже стартовой цены")
        return self


class LotUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    category: str | None = Field(default=None, min_length=1, max_length=60)
    starting_price: int | None = Field(default=None, ge=1, le=1_000_000)
    min_step: int | None = Field(default=None, ge=1, le=100_000)
    buyout_price: int | None = Field(default=None, ge=1, le=10_000_000)
    clear_buyout_price: bool = Field(
        default=False,
        description="Установить true, чтобы убрать цену мгновенного выкупа",
    )


class BidCreate(BaseModel):
    player_id: int = Field(..., ge=1, description="Идентификатор игрока")
    amount: int = Field(..., ge=1, le=10_000_000, description="Размер ставки в баллах")


class BuyoutRequest(BaseModel):
    player_id: int = Field(..., ge=1, description="Идентификатор игрока")


class BidOut(BaseModel):
    id: int
    lot_id: int
    lot_title: str
    player_id: int
    player_name: str
    amount: int
    created_at: str


class LotSummary(BaseModel):
    id: int
    title: str
    description: str
    category: str
    starting_price: int
    min_step: int
    buyout_price: int | None
    current_price: int
    min_next_bid: int
    bids_count: int
    leader_id: int | None
    leader_name: str | None
    winner_id: int | None
    winner_name: str | None
    status: LotStatus
    ends_at: str | None
    created_at: str
    closed_at: str | None


class LotDetail(LotSummary):
    bids: list[BidOut]


class PlaceBidResponse(BaseModel):
    lot: LotDetail
    auto_bought_out: bool
    message: str


class LeaderboardEntry(BaseModel):
    player_id: int
    player_name: str
    won_lots_count: int
    total_spent: int
    balance: int
    reserved: int


class AuctionStats(BaseModel):
    total_lots: int
    active_lots: int
    sold_lots: int
    cancelled_lots: int
    total_players: int
    total_bids: int
    total_points_spent: int
    total_points_reserved: int
    highest_sale_price: int
    top_lot: LotSummary | None
    leaderboard: list[LeaderboardEntry]
