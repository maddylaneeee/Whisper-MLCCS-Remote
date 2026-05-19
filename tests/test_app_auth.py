from fastapi.testclient import TestClient

from whisper_mlccs_remote.common.auth import append_key, key_hash
from whisper_mlccs_remote.common.protocol import AUTH_HEADER
from whisper_mlccs_remote.server.app import create_app
from whisper_mlccs_remote.server.config import ServerConfig


def test_api_auth(tmp_path):
    key = "ABCDE-FGHIJ-KLMNO-PQRST-UVWXY"
    key_file = tmp_path / "keys.txt"
    append_key(key_file, key)
    config = ServerConfig(key_file=str(key_file), work_dir=str(tmp_path / "jobs"), model_dir=str(tmp_path / "models"))
    client = TestClient(create_app(config))
    assert client.get("/api/models").status_code == 401
    response = client.get("/api/models", headers={AUTH_HEADER: key_hash(key)})
    assert response.status_code == 200


def test_status_endpoint_reports_idle_with_auth(tmp_path):
    key = "ABCDE-FGHIJ-KLMNO-PQRST-UVWXY"
    key_file = tmp_path / "keys.txt"
    append_key(key_file, key)
    config = ServerConfig(key_file=str(key_file), work_dir=str(tmp_path / "jobs"), model_dir=str(tmp_path / "models"))
    client = TestClient(create_app(config))

    assert client.get("/api/status").status_code == 401
    response = client.get("/api/status", headers={AUTH_HEADER: key_hash(key)})

    assert response.status_code == 200
    assert response.json()["state"] == "idle"
    assert response.json()["busy"] is False
