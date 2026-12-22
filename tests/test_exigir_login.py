"""tests/test_exigir_login.py — nada da API responde de fora sem login."""
import pytest
from fastapi.testclient import TestClient

from carteira_clean_web.backend.api.routers import auth

FORA = {"X-Forwarded-For": "203.0.113.9"}


@pytest.fixture(scope="module")
def client():
    try:
        from carteira_clean_web.backend.api.main import app
    except PermissionError:
        pytest.skip("sem permissão para criar /data/charts neste ambiente")
    # sem `with`: não executa o startup (banco/cache)
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("metodo,rota", [
    ("GET", "/api/v1/eventos"), ("POST", "/api/v1/eventos"), ("DELETE", "/api/v1/eventos/1"),
    ("GET", "/api/v1/posicoes"), ("GET", "/api/v1/sala-de-comando"), ("GET", "/api/v1/proventos/a-receber"),
    ("POST", "/api/v1/calcular"),
])
@pytest.mark.parametrize("cab", [{}, {"Authorization": "Bearer falso"}, {"Authorization": "Basic x"}])
def test_de_fora_sem_login_valido_e_401(client, metodo, rota, cab):
    assert client.request(metodo, rota, headers={**FORA, **cab}).status_code == 401


def test_de_fora_com_login_passa_da_porta(client):
    cab = {**FORA, "Authorization": f"Bearer {auth._create_session_jwt('eu@teste')}"}
    assert client.get("/api/v1/rota-que-nao-existe", headers=cab).status_code == 404


def test_health_e_preflight_continuam_abertos(client):
    assert client.get("/api/v1/health", headers=FORA).status_code == 200
    r = client.options("/api/v1/eventos", headers={**FORA, "Origin": "https://x", "Access-Control-Request-Method": "GET"})
    assert r.status_code == 200


def test_chamada_interna_entre_containers_nao_precisa_de_login(client):
    assert client.get("/api/v1/rota-que-nao-existe").status_code == 404


def test_401_sai_com_cors_para_a_tela_conseguir_ler(client):
    r = client.get("/api/v1/eventos", headers={**FORA, "Origin": "https://x"})
    assert r.status_code == 401 and "access-control-allow-origin" in r.headers
