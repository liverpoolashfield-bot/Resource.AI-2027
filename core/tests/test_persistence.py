import sqlite3

from resourceai.graph.store import InMemoryGraphStore
from resourceai.platform import Platform
from resourceai.storage.sqlite import SqliteState


def build(path):
    return Platform.create(store=InMemoryGraphStore(), state=SqliteState(str(path)))


def test_restart_keeps_audit_proposals_and_ontology(tmp_path):
    db = tmp_path / "state.db"
    p = build(db)
    p.governance.assign_steward("general", "sam")
    prop = p.governance.submit("ontology_entity_type", {"name": "Widget"}, "ann")
    p.governance.approve(prop.id, "sam")
    pending = p.governance.submit("entity", {"id": "x", "type": "Project", "name": "X"}, "ann")
    p.apply_ontology(p.ontology_packs.compose_names(["core", "construction"]))
    version, n_events = p.ontology.version, len(p.audit.events)
    label = p.record_induction(p.ontology)

    q = build(db)
    assert q.audit.verify() and len(q.audit.events) == n_events
    q.audit.append("x", "after_restart", "r")
    assert q.audit.verify()
    assert q.governance.proposals[prop.id].status == "approved"
    assert q.governance.proposals[pending.id].status == "pending"
    assert q.governance.stewards == {"general": {"sam"}}
    assert q.ontology.version == version
    assert [h.version for h in q.ontology.history] == [h.version for h in p.ontology.history]
    assert f"v{version}" in q.ontology_snapshots() and label in q.ontology_snapshots()
    assert q.snapshot_ontology(label) is not None
    new = q.governance.submit("entity", {"id": "y", "type": "Project", "name": "Y"}, "ann")
    assert new.id not in {prop.id, pending.id}


def test_tampered_row_breaks_chain(tmp_path):
    db = tmp_path / "state.db"
    p = build(db)
    p.audit.append("a", "one", "r")
    p.audit.append("a", "two", "r")
    con = sqlite3.connect(db)
    body, = con.execute("SELECT body FROM audit WHERE seq=1").fetchone()
    con.execute("UPDATE audit SET body=? WHERE seq=1", (body.replace('"one"', '"ONE"'),))
    con.commit()
    con.close()
    q = build(db)
    assert not q.audit.verify() and q.audit.first_invalid() == 1


def test_default_is_in_memory(monkeypatch):
    monkeypatch.delenv("RESOURCEAI_STATE_DB", raising=False)
    p = Platform.create(store=InMemoryGraphStore())
    assert p.state is None and p.audit.verify()


def test_diff_between_snapshots_via_api(tmp_path):
    import time

    import jwt
    from fastapi.testclient import TestClient

    from resourceai.api.app import create_app
    from resourceai.security.zerotrust import TokenVerifier
    secret = "test-secret-with-enough-length-1234567890"
    tok = jwt.encode({"sub": "root", "roles": ["admin"], "iss": "resourceai",
                      "aud": "resourceai-core", "exp": int(time.time()) + 600},
                     secret, algorithm="HS256")
    h = {"Authorization": f"Bearer {tok}"}
    db = tmp_path / "s.db"
    c = TestClient(create_app(build(db), TokenVerifier(secret, "resourceai", "resourceai-core")))
    assert c.post("/ontology/compose", json={"packs": ["core", "construction"], "apply": True},
                  headers=h).status_code == 200
    # restart: a new app on the same database still serves the diff between versions
    c2 = TestClient(create_app(build(db), TokenVerifier(secret, "resourceai", "resourceai-core")))
    r = c2.get("/ontology/diff", params={"a": "v1", "b": "v2"}, headers=h)
    assert r.status_code == 200 and r.json() != {}
    assert {"v1", "v2"} <= set(c2.get("/ontology", headers=h).json()["snapshots"])
