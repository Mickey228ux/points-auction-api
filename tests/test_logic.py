from pydantic import ValidationError
import pytest

from app.schemas import LotCreate, PlayerPointsAdjust
from app.services import (
    ServiceError,
    calculate_min_next_bid,
    evaluate_bid_validity,
)


def test_min_next_bid_without_bids_equals_starting_price() -> None:
    assert calculate_min_next_bid(150, 25, 0, 0) == 150


def test_min_next_bid_with_existing_bids_adds_step() -> None:
    assert calculate_min_next_bid(150, 25, 200, 2) == 225


def test_evaluate_bid_normal_accepted() -> None:
    effective, delta, buyout = evaluate_bid_validity(
        amount=250,
        min_next_bid=225,
        buyout_price=500,
        available_balance=400,
        current_leader_reserved_on_lot=0,
    )
    assert effective == 250
    assert delta == 250
    assert buyout is False


def test_evaluate_bid_same_leader_pays_only_delta() -> None:
    effective, delta, buyout = evaluate_bid_validity(
        amount=300,
        min_next_bid=225,
        buyout_price=500,
        available_balance=120,
        current_leader_reserved_on_lot=200,
    )
    assert effective == 300
    assert delta == 100
    assert buyout is False


def test_evaluate_bid_caps_at_buyout_price() -> None:
    effective, delta, buyout = evaluate_bid_validity(
        amount=900,
        min_next_bid=225,
        buyout_price=500,
        available_balance=500,
        current_leader_reserved_on_lot=0,
    )
    assert effective == 500
    assert delta == 500
    assert buyout is True


def test_evaluate_bid_rejects_below_min() -> None:
    with pytest.raises(ServiceError) as exc_info:
        evaluate_bid_validity(
            amount=180,
            min_next_bid=200,
            buyout_price=500,
            available_balance=1000,
            current_leader_reserved_on_lot=0,
        )
    assert exc_info.value.status_code == 400


def test_evaluate_bid_rejects_insufficient_balance() -> None:
    with pytest.raises(ServiceError) as exc_info:
        evaluate_bid_validity(
            amount=350,
            min_next_bid=200,
            buyout_price=None,
            available_balance=300,
            current_leader_reserved_on_lot=0,
        )
    assert exc_info.value.status_code == 400


def test_lot_create_rejects_buyout_lower_than_starting_price() -> None:
    with pytest.raises(ValidationError):
        LotCreate(title="Тестовый лот", starting_price=200, buyout_price=100)


def test_player_points_adjust_rejects_zero() -> None:
    with pytest.raises(ValidationError):
        PlayerPointsAdjust(amount=0, reason="Проверка")
