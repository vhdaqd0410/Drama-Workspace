from types import SimpleNamespace

import pytest

import commission_custom
import commission_service as service


@pytest.fixture(autouse=True)
def custom_by_month(monkeypatch):
    data = {}
    monkeypatch.setattr(service, "load_config", lambda *a, **k: ({}, {}, {}))
    monkeypatch.setattr(commission_custom, "_load_all", lambda: data)
    return data


def test_card_details_follow_month_and_counts():
    db = SimpleNamespace(get_all_projects=lambda: [
        dict(name="A", project_month="2026-12", episode_plan={"1":"甲","2":"乙","4":"甲"}),
        dict(name="B", project_month="2026-12", episode_plan={"2":"甲"}),
        dict(name="C", project_month="2026-11", episode_plan={"3":"甲"})])
    card = service.compute_person_cards(db, year="2026", month="2026-12")["cards"][0]
    assert card["annual_total"] == 3
    assert card["custom_episodes"] == 0
    assert card["details"] == [{"project":"A","episodes":["1","4"]},
                               {"project":"B","episodes":["2"]}]


def test_month_only_includes_fixed_and_same_name_custom_rows(custom_by_month):
    db = SimpleNamespace(get_all_projects=lambda: [
        dict(name="A", project_month="2031-02", custom_status="剪辑中", episode_plan={"4": "甲"})])
    custom_by_month["2031-02"] = {
        "甲": [{"name": "A", "episodes": 3, "commission": 50, "detail": "第15至17集"},
              {"name": "A", "episodes": "2", "commission": 0}],
        "乙": [{"name": "外部项目", "episodes": 4}],
    }
    custom_by_month["2031-01"] = {"甲": [{"name": "上月", "episodes": 99}]}
    data = service.compute_person_cards(db, month="2031-02")
    assert data["year"] == "2031"
    a, b = data["cards"]
    assert a["name"] == "甲" and a["annual_total"] == 6 and a["custom_episodes"] == 5
    assert a["monthly"] == {"2031-02": 6}
    assert a["details"] == [
        {"project": "A", "episodes": ["4"]},
        {"project": "A", "is_custom": True, "count": 3, "detail": "第15至17集"},
        {"project": "A", "is_custom": True, "count": 2, "detail": ""},
    ]
    assert b["name"] == "乙" and b["annual_total"] == b["custom_episodes"] == 4
    assert b["details"] == [
        {"project": "外部项目", "is_custom": True, "count": 4, "detail": ""}]


def test_annual_custom_totals_and_monthly_trend(custom_by_month):
    db = SimpleNamespace(get_all_projects=lambda: [
        dict(name="A", project_month="2031-01", episode_plan={"7": "甲"})])
    custom_by_month.update({
        "2030-12": {"甲": [{"name": "上年", "episodes": 60}]},
        "2031-01": {"甲": [{"name": "A", "episodes": 2}]},
        "2031-12": {"甲": [{"name": "B", "episodes": 5}]},
        "2032-01": {"乙": [{"name": "次年", "episodes": 80}]},
    })
    card, = service.compute_person_cards(db, year="2031")["cards"]
    assert card["monthly"] == {"2031-01": 3, "2031-12": 5}
    assert card["annual_total"] == 8 and card["custom_episodes"] == 7
    assert card["month_count"] == 2 and card["details"] == []
    assert card["best_month"] == "2031-12" and card["best_eps"] == 5


def test_skip_invalid_custom_entries_without_empty_cards(custom_by_month):
    db = SimpleNamespace(get_all_projects=lambda: [])
    custom_by_month["2031-02"] = {
        "甲": [None, {"name": " ", "episodes": 4}, {"name": "A", "episodes": "x"},
              {"name": "B", "episodes": 0}, {"name": "C", "episodes": -1},
              {"name": "D", "episodes": True}, {"name": "E", "episodes": 1.5}],
        "  ": [{"name": "A", "episodes": 9}],
        "乙": {"name": "A", "episodes": 8},
        " 丙 ": [{"name": " B ", "episodes": 2}],
    }
    card, = service.compute_person_cards(db, year="2031", month="2")["cards"]
    assert card["name"] == "丙" and card["custom_episodes"] == 2
    assert card["details"] == [{"project": "B", "is_custom": True, "count": 2, "detail": ""}]


def test_cards_api_reads_selected_month_and_refreshes_after_removal(custom_by_month):
    from flask import Flask
    from commission import register_routes

    app = Flask(__name__)
    register_routes(app, SimpleNamespace(get_all_projects=lambda: []))
    client = app.test_client()
    custom_by_month["2031-02"] = {"甲": [{"name": "补录", "episodes": 7}]}
    url = "/api/commission/person_cards?month=2031-02"
    data = client.get(url).get_json()
    assert data["ok"] and data["year"] == "2031"
    assert data["cards"][0]["custom_episodes"] == 7
    custom_by_month.clear()
    assert client.get(url).get_json()["cards"] == []
