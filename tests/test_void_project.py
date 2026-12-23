import pytest


def test_void_restore(tmp_db):
    db = tmp_db
    db.upsert_project("A", "prod", "group")
    db.upsert_project("B", "p", "g")
    db.set_episode_plan("A", {"1":"甲","2":"乙"})
    before = db.get_project("A")
    db.set_project_void("A")
    assert db.get_project("A") is None
    assert "A" in db.get_ignored_projects()
    db.add_ignored_project("C")
    db.upsert_project("A", "changed", "changed")
    assert [r["name"] for r in db.get_all_projects()] == ["B"]
    with pytest.raises(ValueError):
        db.set_project_void("A")
    db.set_project_void("A", restore=True)
    assert db.get_project("A") == before
    assert db.get_ignored_projects() == ["C"]
