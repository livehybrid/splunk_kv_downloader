"""
Unit-test harness for bin/kvbackup.py: no Splunk, no network.

The handler imports three modules only splunkd provides (splunk.clilib.bundle_paths,
splunk.persistconn.application, splunk.Intersplunk). They are replaced here by the
smallest stand-ins that let the module import. splunklib is the real splunk-sdk from
requirements.txt; the tests replace only `client.connect`, so no socket is opened.

Fakes live in fakes.py (not conftest.py: tests/conftest.py is the integration one).

Everything a test asserts on is read from a route the handler never consults: the
bytes the fake Splunk wrote to disk, the log records pytest captures, the calls a
recording fake service saw.
"""
from __future__ import annotations

import importlib.util
import logging
import logging.handlers
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
HANDLER = ROOT / "bin" / "kvbackup.py"


def _stub_splunk_modules(log_dir):
    splunk = types.ModuleType("splunk")
    clilib = types.ModuleType("splunk.clilib")
    bundle = types.ModuleType("splunk.clilib.bundle_paths")
    bundle.make_splunkhome_path = lambda parts: str(log_dir.joinpath(*parts[-1:]))
    persist = types.ModuleType("splunk.persistconn")
    app = types.ModuleType("splunk.persistconn.application")

    class PersistentServerConnectionApplication:
        def __init__(self):
            pass

    app.PersistentServerConnectionApplication = PersistentServerConnectionApplication
    inter = types.ModuleType("splunk.Intersplunk")
    splunk.clilib, splunk.persistconn, splunk.Intersplunk = clilib, persist, inter
    clilib.bundle_paths, persist.application = bundle, app
    return {
        "splunk": splunk, "splunk.clilib": clilib, "splunk.clilib.bundle_paths": bundle,
        "splunk.persistconn": persist, "splunk.persistconn.application": app,
        "splunk.Intersplunk": inter,
    }


@pytest.fixture
def kvb(tmp_path, monkeypatch):
    """The handler module, freshly imported, with a private log directory."""
    pytest.importorskip("splunklib", reason="splunk-sdk (requirements.txt) is not installed")
    for name, mod in _stub_splunk_modules(tmp_path).items():
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "kvbackup", raising=False)
    spec = importlib.util.spec_from_file_location("kvbackup", HANDLER)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "kvbackup", module)
    spec.loader.exec_module(module)
    # A sleep advances a private clock instead of waiting, so a wait loop that
    # never ends reaches its deadline at once instead of hanging the suite.
    skew = [0.0]
    real_time = module.time.time
    monkeypatch.setattr(module.time, "sleep", lambda s: skew.__setitem__(0, skew[0] + s))
    monkeypatch.setattr(module.time, "time", lambda: real_time() + skew[0])
    return module


@pytest.fixture
def handler(kvb):
    """A KVBackup on its own logger, so no handler leaks onto the root logger."""
    logger = logging.getLogger("kvbackup-under-test")
    logger.handlers.clear()
    logger.propagate = True
    obj = kvb.KVBackup("", "", logger=logger)
    yield obj
    for h in list(logger.handlers):
        h.close()
        logger.removeHandler(h)


@pytest.fixture
def backup_dir(tmp_path, monkeypatch):
    d = tmp_path / "db" / "kvstorebackup"
    d.mkdir(parents=True)
    monkeypatch.setenv("SPLUNK_DB", str(d.parent))
    return d


@pytest.fixture
def connect(kvb, monkeypatch):
    """Install a FakeService behind client.connect; returns it."""
    def install(service):
        seen = {}

        def fake_connect(**kw):
            seen.update(kw)
            return service

        monkeypatch.setattr(kvb.client, "connect", fake_connect)
        return seen
    return install
