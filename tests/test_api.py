"""Integration tests for all Legal_Backend FastAPI endpoints."""
from fastapi.testclient import TestClient

from app.main import app


def test_health_and_filters():
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["total_cases"] >= 100

        rf = client.get("/api/analytics/filters")
        assert rf.status_code == 200
        fm = rf.json()
        assert len(fm["states"]) >= 10
        assert len(fm["crime_categories"]) >= 5


def test_geospatial_geojson_cases_and_per_capita_choropleth():
    with TestClient(app) as client:
        rg = client.get("/api/map/geojson")
        assert rg.status_code == 200
        assert len(rg.json()["features"]) == 36

        rc = client.get("/api/map/cases", params={"crime_label": "murder", "limit": 50})
        assert rc.status_code == 200
        data = rc.json()
        assert data["total_matching"] > 0
        assert all(p["color"] == "#dc2626" for p in data["points"])

        rch = client.get("/api/map/choropleth")
        assert rch.status_code == 200
        states = rch.json()["states"]
        assert len(states) > 0
        assert states[0]["cases_per_10m"] is not None

        cid = data["points"][0]["id"]
        rd = client.get(f"/api/cases/{cid}")
        assert rd.status_code == 200
        assert "ipc_bns_mappings" in rd.json()


def test_clustering_runs_and_2d_projection():
    with TestClient(app) as client:
        rr = client.get("/api/clustering/runs")
        assert rr.status_code == 200
        assert len(rr.json()["runs"]) >= 4

        rp = client.get(
            "/api/clustering/projection",
            params={"corpus_scope": "combined", "algorithm": "kmeans", "k": 5, "max_cases": 80},
        )
        assert rp.status_code == 200
        proj = rp.json()
        assert proj["num_points"] >= 12
        assert "x" in proj["points"][0] and "y" in proj["points"][0]


def test_insights_and_text_extraction_endpoint():
    with TestClient(app) as client:
        ri = client.get("/api/analytics/insights")
        assert ri.status_code == 200
        ins = ri.json()
        assert ins["total_cases"] > 0
        assert len(ins["top_states"]) > 0

        rext = client.post(
            "/api/extract/text",
            json={
                "text": (
                    "IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD\n"
                    "Dated: 10 January 2025\n"
                    "JUDGMENT: Accused charged under Section 302 IPC for murder at District Lucknow."
                ),
                "use_ollama": False,
                "save_to_db": False,
            },
        )
        assert rext.status_code == 200
        out = rext.json()
        assert out["location"]["state"] == "Uttar Pradesh"
        assert out["location"]["district"] == "Lucknow"
        assert any(m["bns"] == "103" for m in out["ipc_bns_mappings"])
