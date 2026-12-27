"""
Unit tests for bin/kvbackup.py (no Splunk). See conftest.py for the harness.

What each group guards:
- name and status helpers: a backup name that cannot step out of the backup
  directory, and splunkd's refusal passed through as its own status.
- the backup/download flow: the caller gets exactly the bytes splunkd wrote for
  THIS request, the file is removed, a busy KV store is waited for, a deadline ends
  in 408, and a missing collection or capability is reported, not turned into 500.
- request parsing and the log: GET and POST, missing path, bad JSON, and no
  credential reaching the log (the log is indexed into _internal).
"""
from __future__ import annotations

import base64
import json
import logging
import os

import pytest

from fakes import FakeService, HttpError, request


# ---------------------------------------------------------------- helpers

@pytest.mark.parametrize("raw, want", [
    ("search", "search"),
    ("../../etc/passwd", "______etc_passwd"),
    ("a b/c\\d.e", "a_b_c_d_e"),
    ("", "x"),
    (None, "None"),
])
def test_safe_name_part_keeps_only_safe_characters(kvb, raw, want):
    assert kvb._safe_name_part(raw) == want


def test_safe_name_part_is_bounded(kvb):
    assert kvb._safe_name_part("a" * 500) == "a" * 60


def test_archive_names_are_unique_and_stay_in_the_directory(kvb):
    names = {kvb.unique_archive_name("../app", "coll/../x") for _ in range(50)}
    assert len(names) == 50, "two requests were given the same backup name"
    for n in names:
        assert n.startswith("kvdl_") and not any(c in n for c in "/\\."), n


@pytest.mark.parametrize("status, want", [
    (403, 403), (404, 404), (503, 503), (599, 599),
    (200, 500), (399, 500), (600, 500), (None, 500), ("404", 500),
])
def test_http_status_passes_splunkd_refusals_through(kvb, status, want):
    assert kvb._http_status(HttpError(status)) == want


def test_http_status_of_an_exception_without_status_is_500(kvb):
    assert kvb._http_status(ValueError("boom")) == 500


def test_only_503_counts_as_a_busy_kv_store(kvb):
    assert kvb._backup_busy(HttpError(503))
    assert not kvb._backup_busy(HttpError(500))
    assert not kvb._backup_busy(HttpError(404))
    assert not kvb._backup_busy(ValueError("x"))


def test_convert_to_dict_keeps_repeated_keys_as_a_list(handler):
    got = handler.convert_to_dict([("a", "1"), ("b", "2"), ("a", "3"), ("a", "4")])
    assert got == {"a": ["1", "3", "4"], "b": "2"}


def test_parse_in_string_lowercases_the_method_and_splits_parameters(handler):
    got = handler.parse_in_string(json.dumps(
        {"method": "GET", "query": [["app", "search"]], "form": [["k", "v"]]}))
    assert got["method"] == "get"
    assert got["query_parameters"] == {"app": "search"}
    assert got["form_parameters"] == {"k": "v"}


# ---------------------------------------------------------- backup flow

def test_download_returns_exactly_the_bytes_written_for_this_request(
        kvb, handler, backup_dir, connect):
    payload = bytes(range(256)) * 40
    svc = FakeService(backup_dir, content=payload)
    seen = connect(svc)
    out = handler.get_backup_and_download(
        request(kvb, {"app": "search", "collection": "mycoll"}))

    assert out["status"] == 200
    assert base64.b64decode(out["payload"]) == payload
    assert out["headers"]["X-Content-Encoding"] == "base64"
    # splunkd was asked for a backup of the right collection under a name of our own,
    # and the download is that same file.
    (path, params), = svc.posts
    assert path == "/services/kvstore/backup/create"
    assert (params["appName"], params["collectionName"]) == ("search", "mycoll")
    assert params["archiveName"].startswith("kvdl_search_mycoll_")
    assert params["archiveName"] + ".tar.gz" in out["headers"]["Content-Disposition"]
    # the connection used the caller's own session key and the host from rest_uri
    assert seen["token"] == "SESSKEY-0123456789"
    assert (seen["host"], seen["port"], seen["scheme"]) == ("127.0.0.1", 8089, "https")


def test_download_removes_its_own_file_and_leaves_others(kvb, handler, backup_dir, connect):
    other = backup_dir / "admins_own_backup.tar.gz"
    other.write_bytes(b"keep me")
    connect(FakeService(backup_dir))
    out = handler.get_backup_and_download(request(kvb, {"app": "a", "collection": "c"}))
    assert out["status"] == 200
    assert sorted(os.listdir(backup_dir)) == ["admins_own_backup.tar.gz"]
    assert other.read_bytes() == b"keep me"


def test_missing_parameters_are_reported_before_splunkd_is_called(kvb, handler, backup_dir, connect):
    svc = FakeService(backup_dir)
    connect(svc)
    for q in ({}, {"app": "search"}, {"collection": "c"}, {"app": "", "collection": "c"}):
        out = handler.get_backup_and_download(request(kvb, q))
        assert json.loads(out["payload"]) == {
            "success": False, "message": "app and collection parameters are required"}
    assert svc.gets == [] and svc.posts == []


def test_unknown_collection_is_a_404_and_no_backup_is_made(kvb, handler, backup_dir, connect):
    svc = FakeService(backup_dir, collection_error=HttpError(404))
    connect(svc)
    out = handler.get_backup_and_download(request(kvb, {"app": "a", "collection": "nope"}))
    assert out["status"] == 404
    assert svc.posts == []


def test_collection_check_answering_non_200_is_a_404_naming_the_collection(
        kvb, handler, backup_dir, connect):
    svc = FakeService(backup_dir, collection_status=204)
    connect(svc)
    out = handler.get_backup_and_download(request(kvb, {"app": "a", "collection": "c"}))
    assert out["status"] == 404
    assert 'Collection "c" does not exist in app "a"' in json.loads(out["payload"])["message"]
    assert svc.posts == []


def test_missing_capability_is_a_403_not_a_500(kvb, handler, backup_dir, connect):
    connect(FakeService(backup_dir, collection_error=HttpError(403)))
    out = handler.get_backup_and_download(request(kvb, {"app": "a", "collection": "c"}))
    assert out["status"] == 403


def test_a_busy_kv_store_is_waited_for_then_the_download_succeeds(
        kvb, handler, backup_dir, connect):
    svc = FakeService(backup_dir, busy_times=3)
    connect(svc)
    out = handler.get_backup_and_download(request(kvb, {"app": "a", "collection": "c"}))
    assert out["status"] == 200
    assert len(svc.posts) == 4, "expected three 503 retries then one accepted request"
    assert len({p["archiveName"] for _, p in svc.posts}) == 1, "a retry must reuse the same name"


def test_a_backup_that_is_always_busy_ends_in_a_503_at_the_deadline(
        kvb, handler, backup_dir, connect, monkeypatch):
    svc = FakeService(backup_dir, busy_times=10**6)
    connect(svc)
    clock = iter(range(0, 10**6, 100))
    monkeypatch.setattr(kvb.time, "time", lambda: next(clock))
    out = handler.get_backup_and_download(request(kvb, {"app": "a", "collection": "c"}))
    assert out["status"] == 503
    assert 1 < len(svc.posts) < 10


def test_a_backup_that_never_appears_times_out_with_408(
        kvb, handler, backup_dir, connect, monkeypatch):
    connect(FakeService(backup_dir, write_backup=False))
    clock = iter(range(0, 10**6, 100))
    monkeypatch.setattr(kvb.time, "time", lambda: next(clock))
    out = handler.get_backup_and_download(request(kvb, {"app": "a", "collection": "c"}))
    assert out["status"] == 408
    assert "timed out" in json.loads(out["payload"])["message"]


def test_a_file_that_keeps_growing_is_not_returned_until_it_settles(
        kvb, handler, tmp_path, monkeypatch):
    f = tmp_path / "growing.tar.gz"
    f.write_bytes(b"1")
    sizes = iter([1, 2, 3, 3, 3, 3, 3, 3])

    def fake_size(path):
        return next(sizes)

    monkeypatch.setattr(kvb.os.path, "getsize", fake_size)
    assert handler._is_file_size_stable(str(f), stable_duration=10) is False
    assert handler._is_file_size_stable(str(f), stable_duration=10) is True


def test_a_missing_file_is_not_stable(kvb, handler, tmp_path):
    assert handler._is_file_size_stable(str(tmp_path / "absent.tar.gz")) is False


# ----------------------------------------------------- handle(): parsing

def raw(method="GET", **extra):
    body = {"method": method, "rest_path": "/services/kv_downloader",
            "session": {"authtoken": "SESSKEY-0123456789", "user": "alice"},
            "server": {"rest_uri": "https://127.0.0.1:8089"},
            "query": [["app", "search"], ["collection", "c"]], "form": []}
    body.update(extra)
    return json.dumps(body).encode()


def test_handle_get_reads_the_query_string(kvb, handler, backup_dir, connect):
    svc = FakeService(backup_dir)
    connect(svc)
    out = handler.handle(raw("GET"))
    assert out["status"] == 200
    assert svc.posts[0][1]["collectionName"] == "c"


def test_handle_post_reads_the_form_not_the_query(kvb, handler, backup_dir, connect):
    svc = FakeService(backup_dir)
    connect(svc)
    out = handler.handle(raw("POST", query=[["app", "WRONG"], ["collection", "WRONG"]],
                             form=[["app", "search"], ["collection", "formcoll"]]))
    assert out["status"] == 200
    assert svc.posts[0][1]["collectionName"] == "formcoll"


def test_handle_without_a_rest_path_is_403(kvb, handler):
    body = json.loads(raw())
    del body["rest_path"]
    out = handler.handle(json.dumps(body).encode())
    assert out["status"] == 403


def test_handle_bad_json_is_a_500_not_an_exception(kvb, handler):
    out = handler.handle(b"{not json")
    assert out["status"] == 500


def test_handle_never_writes_the_session_key_or_auth_header_to_the_log(
        kvb, handler, backup_dir, connect, caplog):
    connect(FakeService(backup_dir))
    secret_header = "Basic c2VjcmV0OnBhc3N3b3Jk"
    with caplog.at_level(logging.DEBUG, logger="kvbackup-under-test"):
        handler.handle(raw("GET", headers=[["Authorization", secret_header]]))
        handler.handle(b"{bad")
    # Positive control: the handler did log for these requests.
    assert any("for alice" in r.getMessage() for r in caplog.records), "nothing was logged; check proves nothing"
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "SESSKEY-0123456789" not in text
    assert secret_header not in text and "c2VjcmV0OnBhc3N3b3Jk" not in text


def test_a_successful_request_logs_nothing_at_warning_or_above(kvb, handler, backup_dir, connect, caplog):
    connect(FakeService(backup_dir))
    with caplog.at_level(logging.DEBUG, logger="kvbackup-under-test"):
        out = handler.handle(raw("GET"))
    assert out["status"] == 200
    # Positive control: the handler logged this request, so an empty result below means
    # "nothing noisy", not "nothing captured". The line that used to be ERROR is still there.
    assert any(r.getMessage() == "Handling WS request" for r in caplog.records), "caplog saw nothing"
    # The log is indexed into _internal: a normal download must not raise ERROR or WARNING events.
    noisy = [(r.levelname, r.getMessage()) for r in caplog.records if r.levelno >= logging.WARNING]
    assert noisy == [], noisy
