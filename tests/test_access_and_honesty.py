"""Who may see what, and that failures are never dressed up as results."""
import re
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.services.gemini_service import gemini_service
from app.services.ocr_service import ocr_service
from backend.auth.dependencies import get_current_active_user
from backend.auth.models import CurrentUser, Roles
from backend.main import app
from database.connection import get_db
from database.models import FIR, Crime, CrimeSuspect, District, Evidence, Officer, PoliceStation, Role, Suspect, User
from tests.test_database.helpers import seed_minimum_crime_graph

PUBLIC = {"/", "/api/v1/auth/login"}
ROUTES = sorted(
    (method.upper(), path)
    for path, methods in app.openapi()["paths"].items() if path not in PUBLIC
    for method in methods
)


@pytest.fixture
def client(session):
    app.dependency_overrides[get_db] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def graph(session):
    graph = seed_minimum_crime_graph(session)
    suspect = Suspect(full_name="Private Person", district=graph["district"])
    session.add_all([suspect, CrimeSuspect(crime=graph["crime"], suspect=suspect)])
    other = District(district_name="South", district_code="STH", region="Metro", headquarters="HQ")
    station = PoliceStation(station_name="South Station", station_code="S-1", station_type="PS", district=other)
    officer = Officer(full_name="Other Officer", badge_number="B-2", rank="Inspector", designation="SHO",
                      station=station, district=other)
    session.add_all([other, station, officer])
    session.commit()
    return graph | {"other_district": other, "other_station": station, "other_officer": officer}


def sign_in(role=Roles.SYSTEM_ADMIN, **fields):
    user = CurrentUser(id=fields.pop("id", "u1"), role=role, **fields)
    app.dependency_overrides[get_current_active_user] = lambda: user


def outsider(graph):
    sign_in(Roles.STATION_HOUSE_OFFICER, station_id=graph["other_station"].station_id,
            district_id=graph["other_district"].district_id)


def fail(*_args, **_kwargs):
    raise RuntimeError("no connection")


def test_route_list_is_not_empty():
    assert len(ROUTES) > 25


@pytest.mark.parametrize("method,path", ROUTES)
def test_every_route_needs_a_login(client, method, path):
    assert client.request(method, re.sub(r"\{\w+\}", "x", path)).status_code in (401, 403)


def test_entities_follow_the_case_permissions(client, graph):
    url = f"/api/v1/core/entities?fir_id={graph['fir'].fir_id}"
    outsider(graph)
    assert client.get(url).status_code == 403
    sign_in()
    assert client.get(url).json()["suspect"]["full_name"] == "Private Person"
    assert client.get("/api/v1/core/entities").json() == {"suspect": None, "vehicle": None, "victim": None}


def test_evidence_analysis_follows_the_same_limits(client, session, graph, monkeypatch):
    monkeypatch.setattr(gemini_service, "ask", lambda prompt: "report")
    mine = Evidence(evidence_type="Phone", description="CDR", collected_by=graph["officer"].officer_id)
    unowned = Evidence(evidence_type="Laptop", description="Disk")
    session.add_all([mine, unowned])
    session.commit()
    outsider(graph)
    for item in (mine, unowned):
        body = {"evidence_id": item.evidence_id}
        assert client.post("/api/v1/ai/analyze-digital-evidence", json=body).status_code == 403
        assert client.get(f"/api/v1/core/evidence/{item.evidence_id}").status_code == 403


def test_diary_entries_are_saved_per_user(client, session):
    role = Role(role_name="Inspector", description="", permissions={})
    session.add_all([role, User(user_id="u1", username="a", role=role), User(user_id="u2", username="b", role=role)])
    session.commit()
    sign_in(id="u1")
    assert client.post("/api/v1/core/diary", json={"content": "Visited the scene"}).status_code == 200
    assert [entry["content"] for entry in client.get("/api/v1/core/diary").json()] == ["Visited the scene"]
    sign_in(id="u2")
    assert client.get("/api/v1/core/diary").json() == []


def fir_body(**changes):
    return {"firNumber": "FIR-9", "crimeType": "Theft", "date": "2026-01-01", "time": "10:00", "district": "Central",
            "policeStation": "Central Station", "officer": "Asha Kumar", "victimName": "V", "accusedName": "A",
            "vehicleNumber": "KA-01", "weaponUsed": "", "location": "Market", "description": "Bag stolen"} | changes


def test_new_cases_are_never_filed_by_guesswork(client, session, graph):
    sign_in()
    assert client.post("/api/v1/core/firs", json=fir_body(district="Nowhere")).status_code == 422
    assert client.post("/api/v1/core/firs", json=fir_body(policeStation="South Station")).status_code == 422
    assert client.post("/api/v1/core/firs", json=fir_body(officer="Nobody")).status_code == 422
    assert session.query(FIR).count() == 1

    outsider(graph)
    assert client.post("/api/v1/core/firs", json=fir_body()).status_code == 403

    sign_in()
    assert client.post("/api/v1/core/firs", json=fir_body()).status_code == 200
    saved = session.query(FIR).filter(FIR.fir_number == "FIR-9").one()
    assert saved.district_id == graph["district"].district_id
    assert "Vehicle: KA-01" in saved.complaint_details and "Weapon" not in saved.complaint_details
    assert client.post("/api/v1/core/firs", json=fir_body()).status_code == 409


def test_ocr_cannot_read_other_files_on_the_server(client, tmp_path):
    sign_in()
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"x")
    for path in (str(secret), "../../etc/passwd", "backend/main.py", "datasets/../.env"):
        assert client.post("/api/v1/ai/ocr", json={"image_path": path}).status_code == 404


def test_upload_ocr_reads_the_uploaded_file(client, monkeypatch):
    sign_in()
    url = "/api/v1/ai/ocr/upload"
    assert client.post(url, files={"file": ("a.txt", b"Statement of witness")}).json()["extracted_text"] == "Statement of witness"
    assert client.post(url, files={"file": ("a.exe", b"MZ")}).status_code == 415
    monkeypatch.setattr(ocr_service, "extract_text", lambda path: "from image")
    assert client.post(url, files={"file": ("a.png", b"png")}).json()["extracted_text"] == "from image"


def test_failures_are_reported_and_not_invented(client, session, graph, monkeypatch):
    monkeypatch.setattr(gemini_service, "ask", fail)
    sign_in()
    evidence = Evidence(evidence_type="Phone", description="CDR", collected_by=graph["officer"].officer_id)
    session.add(evidence)
    session.commit()
    analysis = client.post("/api/v1/ai/analyze-digital-evidence", json={"evidence_id": evidence.evidence_id})
    translation = client.post("/api/v1/ai/translate", json={
        "text": "Hubballi PS report", "sourceLanguage": "English", "targetLanguage": "Kannada"})
    assert analysis.status_code == translation.status_code == 503
    assert client.post("/api/v1/ai/voice-search", json={"audio_base64": ""}).status_code == 501


def test_similarity_scores_come_from_the_text(client, session, graph):
    def case(number, details):
        fir = FIR(fir_number=number, fir_date=datetime(2024, 1, 1), station=graph["station"], district=graph["district"],
                  complainant_name="X", complaint_details=details, status="Registered")
        session.add_all([fir, Crime(fir=fir, category=graph["category"], modus_operandi="", crime_description="")])

    case("NEAR", "Reported theft from market road, wallet theft by pickpocketing")
    case("FAR", "Cheque fraud at a bank")
    session.commit()
    sign_in()
    found = client.post("/api/v1/ai/pattern-similarity", json={"fir_id": graph["fir"].fir_id}).json()["similar_cases"]
    assert found[0]["fir_number"] == "NEAR"
    assert all(found[0]["similarity_score"] > item["similarity_score"] for item in found[1:])
