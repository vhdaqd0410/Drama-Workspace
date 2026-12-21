def test_card_details_follow_month_and_counts(monkeypatch):
    from types import SimpleNamespace
    import commission_service as service
    monkeypatch.setattr(service, "load_config", lambda *a, **k: ({}, {}, {}))
    db = SimpleNamespace(get_all_projects=lambda: [
        dict(name="A", project_month="2026-12", episode_plan={"1":"甲","2":"乙","4":"甲"}),
        dict(name="B", project_month="2026-12", episode_plan={"2":"甲"}),
        dict(name="C", project_month="2026-11", episode_plan={"3":"甲"})])
    card = service.compute_person_cards(db, year="2026", month="2026-12")["cards"][0]
    assert card["annual_total"] == 3
    assert card["details"] == [{"project":"A","episodes":["1","4"]},
                               {"project":"B","episodes":["2"]}]
