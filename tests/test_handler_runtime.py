"""
What the handler runs on and what it writes to its log.

- It runs on the splunk-sdk the build vendored into lib/ from requirements.txt,
  not on another splunklib somewhere on Splunk's path. The expected version is
  read from requirements.txt and the expected place from the app's install
  directory; the handler only reports what it imported.
- Its log never holds the caller's credentials. kv_downloader.log is under
  var/log/splunk, which Splunk indexes into _internal, so a session key or an
  Authorization header written there is readable by anyone who can search
  _internal (and a session key is usable until it expires).

Both read $SPLUNK_HOME/var/log/splunk/kv_downloader.log in the container, so
they need the docker backend (SPLUNK_CONTAINER).
"""
from __future__ import annotations

import base64
import json
import pathlib
import re
import shutil

import pytest

from conftest import PW, USER, Splunk, docker_exec

APP = "kv_downloader"
HANDLER = f"/services/{APP}"
LOG = "/opt/splunk/var/log/splunk/kv_downloader.log"
REQUIREMENTS = pathlib.Path(__file__).resolve().parent.parent / "requirements.txt"

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="needs the docker backend")


def handler_log():
    rc, out, err = docker_exec("cat", LOG)
    assert rc == 0, f"cannot read {LOG}: {err[:300]}"
    return out


def pinned(name):
    for line in REQUIREMENTS.read_text().splitlines():
        m = re.match(rf"^{re.escape(name)}==(\S+)", line.strip())
        if m:
            return m.group(1)
    raise AssertionError(f"{name} is not pinned in {REQUIREMENTS}")


def test_handler_runs_on_the_vendored_splunk_sdk(splunk):
    st, body = splunk.request("GET", HANDLER)
    assert st == 200, f"handler did not answer: {st}: {body[:300]}"
    want_version = pinned("splunk-sdk")
    want_dir = f"/opt/splunk/etc/apps/{APP}/lib/splunklib"
    reports = re.findall(r"splunklib from (\S+) \(splunk-sdk (\S+)\)", handler_log())
    assert reports, "the handler never reported which splunklib it imported"
    assert set(reports) == {(want_dir, want_version)}, (
        f"handler imported {sorted(set(reports))}, expected {want_dir} at {want_version}")


def test_handler_log_holds_no_credentials(splunk):
    st, body = splunk.request(
        "POST", "/services/auth/login",
        data={"username": USER, "password": PW, "output_mode": "json"},
    )
    assert st == 200, f"login failed: {st}: {body[:200]}"
    session_key = json.loads(body)["sessionKey"]

    before = len(handler_log())
    # One call authenticated with the session key, one with basic auth, both
    # through the handler's request parsing (the parameterless call returns
    # its own validation error after logging the request).
    by_key = Splunk()
    by_key.auth = f"Splunk {session_key}"
    for client in (by_key, splunk):
        st, body = client.request("GET", HANDLER)
        assert st == 200, f"handler did not answer: {st}: {body[:300]}"
    log = handler_log()

    # Positive control: these calls did reach this log file.
    assert len(log) > before, f"{LOG} did not grow; the check below would prove nothing"

    basic = base64.b64encode(f"{USER}:{PW}".encode()).decode()
    leaked = [name for name, secret in (("session key", session_key),
                                        ("basic auth header", basic),
                                        ("password", PW)) if secret in log]
    assert not leaked, f"{LOG} holds the caller's {', '.join(leaked)}"
