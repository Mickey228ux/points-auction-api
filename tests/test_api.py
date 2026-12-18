from fastapi.testclient import TestClient


def test_health_and_seed_data(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "points-auction-api"
    assert data["lots_count"] == 4
    assert data["active_lots_count"] == 3
    assert data["players_count"] == 4


def test_cors_and_private_network_preflight(client: TestClient) -> None:
    resp = client.options(
        "/api/lots",
        headers={
            "Origin": "https://example.github.io",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "*"
    assert resp.headers.get("access-control-allow-private-network") == "true"


def test_player_lifecycle_and_points_adjustment(client: TestClient) -> None:
    create = client.post("/api/players", json={"name": "Елена", "initial_balance": 500})
    assert create.status_code == 201
    player = create.json()
    assert player["balance"] == 500
    assert player["reserved"] == 0
    assert player["total_points"] == 500
    pid = player["id"]

    # Дубликат имени должен возвращать 409
    dup = client.post("/api/players", json={"name": "елена", "initial_balance": 100})
    assert dup.status_code == 409

    # Начисление бонуса
    bonus = client.post(
        f"/api/players/{pid}/points",
        json={"amount": 250, "reason": "Награда за турнир"},
    )
    assert bonus.status_code == 200
    assert bonus.json()["balance"] == 750

    # Нельзя списать больше свободного баланса
    over = client.post(
        f"/api/players/{pid}/points",
        json={"amount": -1000, "reason": "Слишком большой штраф"},
    )
    assert over.status_code == 400

    # Удаление игрока
    deleted = client.delete(f"/api/players/{pid}")
    assert deleted.status_code == 204
    assert client.get(f"/api/players/{pid}").status_code == 404


def test_lot_crud_and_filters(client: TestClient) -> None:
    created = client.post(
        "/api/lots",
        json={
            "title": "Плащ невидимки",
            "description": "Скрывает статус игрока",
            "category": "Экипировка",
            "starting_price": 100,
            "min_step": 15,
            "buyout_price": 400,
        },
    )
    assert created.status_code == 201
    lot = created.json()
    lot_id = lot["id"]
    assert lot["min_next_bid"] == 100
    assert lot["status"] == "active"

    # Поиск и фильтр по категории
    filtered = client.get("/api/lots", params={"category": "Экипировка", "search": "невидимки"})
    assert filtered.status_code == 200
    items = filtered.json()
    assert len(items) == 1
    assert items[0]["id"] == lot_id

    # Обновление
    updated = client.put(
        f"/api/lots/{lot_id}",
        json={"title": "Плащ тени", "starting_price": 120, "min_step": 20},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Плащ тени"
    assert updated.json()["starting_price"] == 120

    # Удаление
    assert client.delete(f"/api/lots/{lot_id}").status_code == 204
    assert client.get(f"/api/lots/{lot_id}").status_code == 404


def test_bidding_reservation_outbid_and_close(client: TestClient) -> None:
    p1 = client.post("/api/players", json={"name": "ИгрокОдин", "initial_balance": 600}).json()
    p2 = client.post("/api/players", json={"name": "ИгрокДва", "initial_balance": 600}).json()
    lot = client.post(
        "/api/lots",
        json={
            "title": "Меч зари",
            "category": "Экипировка",
            "starting_price": 100,
            "min_step": 20,
            "buyout_price": 500,
        },
    ).json()

    # Первая ставка p1: 100 -> баланс 500, резерв 100
    r1 = client.post(f"/api/lots/{lot['id']}/bids", json={"player_id": p1["id"], "amount": 100})
    assert r1.status_code == 200
    assert r1.json()["auto_bought_out"] is False
    p1_state = client.get(f"/api/players/{p1['id']}").json()
    assert p1_state["balance"] == 500
    assert p1_state["reserved"] == 100

    # Нельзя удалить игрока, который лидирует на активном лоте
    assert client.delete(f"/api/players/{p1['id']}").status_code == 409

    # Нельзя перебить на сумму меньше current_price + min_step (120)
    bad = client.post(f"/api/lots/{lot['id']}/bids", json={"player_id": p2["id"], "amount": 110})
    assert bad.status_code == 400

    # p2 перебивает на 150 -> p1 получает возврат 100, у p2 резерв 150
    r2 = client.post(f"/api/lots/{lot['id']}/bids", json={"player_id": p2["id"], "amount": 150})
    assert r2.status_code == 200
    p1_after = client.get(f"/api/players/{p1['id']}").json()
    p2_after = client.get(f"/api/players/{p2['id']}").json()
    assert p1_after["balance"] == 600
    assert p1_after["reserved"] == 0
    assert p2_after["balance"] == 450
    assert p2_after["reserved"] == 150

    # p2 повышает свою же ставку до 200 -> списывается только дельта 50
    r3 = client.post(f"/api/lots/{lot['id']}/bids", json={"player_id": p2["id"], "amount": 200})
    assert r3.status_code == 200
    p2_raised = client.get(f"/api/players/{p2['id']}").json()
    assert p2_raised["balance"] == 400
    assert p2_raised["reserved"] == 200

    # Нельзя менять стартовую цену после ставок
    edit_err = client.put(f"/api/lots/{lot['id']}", json={"starting_price": 150})
    assert edit_err.status_code == 409

    # Закрытие лота -> победа p2, резерв окончательно списан
    closed = client.post(f"/api/lots/{lot['id']}/close")
    assert closed.status_code == 200
    closed_data = closed.json()
    assert closed_data["status"] == "sold"
    assert closed_data["winner_id"] == p2["id"]
    p2_final = client.get(f"/api/players/{p2['id']}").json()
    assert p2_final["balance"] == 400
    assert p2_final["reserved"] == 0
    assert p2_final["won_lots_count"] == 1
    assert p2_final["total_spent"] == 200

    # Повторная ставка в закрытый лот невозможна
    late_bid = client.post(f"/api/lots/{lot['id']}/bids", json={"player_id": p1["id"], "amount": 300})
    assert late_bid.status_code == 409


def test_instant_buyout_and_overpay_cap(client: TestClient) -> None:
    buyer = client.post("/api/players", json={"name": "Покупатель", "initial_balance": 1000}).json()
    lot = client.post(
        "/api/lots",
        json={
            "title": "Корона чемпиона",
            "starting_price": 100,
            "min_step": 10,
            "buyout_price": 300,
        },
    ).json()

    # Ставка 450 должна сработать как мгновенный выкуп ровно за 300
    resp = client.post(f"/api/lots/{lot['id']}/bids", json={"player_id": buyer["id"], "amount": 450})
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["auto_bought_out"] is True
    assert payload["lot"]["status"] == "sold"
    assert payload["lot"]["current_price"] == 300
    assert payload["lot"]["winner_id"] == buyer["id"]

    buyer_after = client.get(f"/api/players/{buyer['id']}").json()
    assert buyer_after["balance"] == 700
    assert buyer_after["reserved"] == 0


def test_buyout_endpoint_and_cancel_refund(client: TestClient) -> None:
    p1 = client.post("/api/players", json={"name": "Лидер", "initial_balance": 500}).json()
    lot_cancel = client.post(
        "/api/lots",
        json={"title": "Временный лот", "starting_price": 120, "min_step": 10},
    ).json()

    client.post(f"/api/lots/{lot_cancel['id']}/bids", json={"player_id": p1["id"], "amount": 120})
    cancelled = client.post(f"/api/lots/{lot_cancel['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    p1_refunded = client.get(f"/api/players/{p1['id']}").json()
    assert p1_refunded["balance"] == 500
    assert p1_refunded["reserved"] == 0

    # Попытка выкупа лота без buyout_price
    lot_no_buyout = client.post(
        "/api/lots",
        json={"title": "Без выкупа", "starting_price": 50, "min_step": 5},
    ).json()
    no_bo = client.post(f"/api/lots/{lot_no_buyout['id']}/buyout", json={"player_id": p1["id"]})
    assert no_bo.status_code == 400

    # Прямой выкуп через /buyout
    lot_bo = client.post(
        "/api/lots",
        json={"title": "С выкупом", "starting_price": 50, "min_step": 5, "buyout_price": 200},
    ).json()
    bo = client.post(f"/api/lots/{lot_bo['id']}/buyout", json={"player_id": p1["id"]})
    assert bo.status_code == 200
    assert bo.json()["auto_bought_out"] is True
    assert bo.json()["lot"]["current_price"] == 200


def test_stats_bids_transactions_and_errors(client: TestClient) -> None:
    stats = client.get("/api/stats")
    assert stats.status_code == 200
    s = stats.json()
    assert s["total_lots"] == 4
    assert s["sold_lots"] == 1
    assert s["total_bids"] >= 5
    assert s["top_lot"] is not None
    assert len(s["leaderboard"]) == 4

    bids = client.get("/api/bids", params={"limit": 10})
    assert bids.status_code == 200
    assert len(bids.json()) >= 5

    txs = client.get("/api/transactions", params={"limit": 20})
    assert txs.status_code == 200
    assert len(txs.json()) >= 5

    # Ошибки 404 и 422
    assert client.get("/api/lots/9999").status_code == 404
    assert client.get("/api/players/9999").status_code == 404
    assert client.post("/api/lots", json={"title": "x", "starting_price": -5}).status_code == 422
