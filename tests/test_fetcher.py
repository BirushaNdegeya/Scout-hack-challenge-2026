import pytest
import requests

from utils import fetcher
from utils.fetcher import FetchError, run_query


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data
        self.text = text

    def json(self):
        if self._json is None:
            raise ValueError("No JSON")
        return self._json


def wdqs_result(bindings):
    return {"results": {"bindings": bindings}}


def test_run_query_success(monkeypatch):

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(json_data=wdqs_result([{"item": {"value": "x"}}])))

    assert run_query("SELECT 1") == [{"item": {"value": "x"}}]


def test_run_query_empty_result_is_valid(monkeypatch):

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(json_data=wdqs_result([])))

    assert run_query("SELECT 1") == []


def test_run_query_malformed_json_raises(monkeypatch):

    monkeypatch.setattr(fetcher.requests, "get", lambda *a, **k: FakeResponse())

    with pytest.raises(FetchError, match="Malformed JSON"):
        run_query("SELECT 1")


def test_run_query_unexpected_shape_raises(monkeypatch):

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(json_data={"unexpected": True}))

    with pytest.raises(FetchError, match="Unexpected WDQS response"):
        run_query("SELECT 1")


def test_run_query_retries_on_rate_limit(monkeypatch):

    responses = [FakeResponse(status_code=429), FakeResponse(json_data=wdqs_result([]))]
    monkeypatch.setattr(fetcher.requests, "get", lambda *a, **k: responses.pop(0))
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    assert run_query("SELECT 1") == []


def test_run_query_permanent_error_raises_immediately(monkeypatch):

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(status_code=400, text="bad query"))

    with pytest.raises(FetchError, match="SPARQL error 400"):
        run_query("SELECT 1")


def test_run_query_all_retries_failed(monkeypatch):

    def failing(*args, **kwargs):
        raise requests.ConnectionError("no network")

    monkeypatch.setattr(fetcher.requests, "get", failing)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    with pytest.raises(FetchError, match="All retries failed"):
        run_query("SELECT 1")


def test_run_query_empty_query_string_raises():
    with pytest.raises(FetchError, match="Empty SPARQL"):
        run_query("   ")


def test_run_query_uses_env_timeout(monkeypatch):
    monkeypatch.setenv(fetcher.WDQS_TIMEOUT_ENV, "15")
    captured = {}
    def mock_get(*args, **kwargs):
        captured['timeout'] = kwargs.get('timeout')
        return FakeResponse(json_data=wdqs_result([]))
    monkeypatch.setattr(fetcher.requests, "get", mock_get)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)
    run_query("SELECT 1")
    assert captured['timeout'] == 15.0


def test_run_query_env_timeout_invalid_falls_back(monkeypatch):
    monkeypatch.setenv(fetcher.WDQS_TIMEOUT_ENV, "not-a-number")
    captured = {}
    def mock_get(*args, **kwargs):
        captured['timeout'] = kwargs.get('timeout')
        return FakeResponse(json_data=wdqs_result([]))
    monkeypatch.setattr(fetcher.requests, "get", mock_get)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)
    run_query("SELECT 1")
    assert captured['timeout'] == fetcher.DEFAULT_QUERY_TIMEOUT_SECONDS


def test_run_query_env_timeout_zero_falls_back(monkeypatch):
    monkeypatch.setenv(fetcher.WDQS_TIMEOUT_ENV, "0")
    captured = {}
    def mock_get(*args, **kwargs):
        captured['timeout'] = kwargs.get('timeout')
        return FakeResponse(json_data=wdqs_result([]))
    monkeypatch.setattr(fetcher.requests, "get", mock_get)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)
    run_query("SELECT 1")
    assert captured['timeout'] == fetcher.DEFAULT_QUERY_TIMEOUT_SECONDS
