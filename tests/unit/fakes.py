"""Fakes for the unit tests: a splunklib Service stand-in and a request builder."""
from __future__ import annotations


class FakeResponse:
    def __init__(self, status=200):
        self.status = status


class FakeService:
    """Stands in for splunklib's Service. `post` plays splunkd's backup/create."""

    def __init__(self, backup_dir, content=b"tarball-bytes", collection_status=200,
                 collection_error=None, busy_times=0, write_backup=True):
        self.backup_dir = backup_dir
        self.content = content
        self.collection_status = collection_status
        self.collection_error = collection_error
        self.busy_times = busy_times
        self.write_backup = write_backup
        self.gets = []
        self.posts = []

    def get(self, path, **kw):
        self.gets.append(path)
        if self.collection_error is not None:
            raise self.collection_error
        return FakeResponse(self.collection_status)

    def post(self, path, **params):
        self.posts.append((path, params))
        if self.busy_times > 0:
            self.busy_times -= 1
            raise HttpError(503)
        if self.write_backup:
            (self.backup_dir / (params["archiveName"] + ".tar.gz")).write_bytes(self.content)
        return FakeResponse(200)


class HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status = status


def request(kvb, query=None, user="alice", session_key="SESSKEY-0123456789"):
    return kvb.RequestInfo(user, session_key, "get", "/services/kv_downloader", query or {},
                           {"server": {"rest_uri": "https://127.0.0.1:8089"}})
