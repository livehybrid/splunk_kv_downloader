"""
The Splunk under test is running the package that ships, and runs it on Python 3.13.

CI installs dist/kv_downloader-<version>.tar.gz (the artefact the release publishes) and
passes the version string its own app.conf declares as EXPECT_APP_VERSION, read from the
tarball by tar, never from the running app. A job that assembles the app a second time,
or an app.conf that was not stamped, reports a different string and these go red.

The running app is read two ways the tarball read does not use: the apps endpoint and the
raw [launcher] and [id] stanzas of conf-app as splunkd serves them.

The interpreter is read from the process table inside the container. Neither the handler
nor restmap.conf is consulted: splunkd started the persistent handler with whatever Python
python.required selected.
"""
from __future__ import annotations

import os
import shutil

import pytest

from conftest import docker_exec

APP = "kv_downloader"
EXPECTED = os.environ.get("EXPECT_APP_VERSION", "")


@pytest.fixture(scope="module")
def expected():
    if not EXPECTED:
        if os.environ.get("CI"):
            pytest.fail("EXPECT_APP_VERSION is not set in CI: the version the shipped tarball declares must be passed in")
        pytest.skip("EXPECT_APP_VERSION not set (not testing a packaged tarball)")
    return EXPECTED


def test_app_reports_the_packaged_version(expected, splunk):
    content = splunk.entries(f"/services/apps/local/{APP}")[0]["content"]
    assert content.get("version") == expected, (
        f"the running app reports version {content.get('version')!r}, the shipped tarball declares {expected!r}")


def test_app_conf_stanzas_agree_with_the_packaged_version(expected, splunk):
    for stanza in ("launcher", "id"):
        entries = splunk.entries(f"/servicesNS/nobody/{APP}/configs/conf-app/{stanza}")
        assert entries, f"no [{stanza}] stanza in app.conf as served by splunkd"
        got = entries[0]["content"].get("version")
        assert got == expected, f"[{stanza}] version {got!r}, the shipped tarball declares {expected!r}"


def test_a_tarball_version_carries_the_commit_it_was_built_from(expected):
    # <x.y.z>+<sha>; the unstamped default/app.conf in the repo is a bare x.y.z.
    assert "+" in expected, f"{expected!r} was not stamped by the package job"


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs the docker backend")
def test_the_persistent_handler_runs_on_python_3_13(splunk):
    st, body = splunk.request("GET", f"/services/{APP}")      # make sure the handler is started
    assert st == 200, f"handler did not answer: {st}: {body[:300]}"
    # /proc rather than ps: the image may not ship procps.
    rc, out, err = docker_exec("sh", "-c", "for p in /proc/[0-9]*; do tr '\\0' ' ' < $p/cmdline 2>/dev/null; echo; done")
    assert rc == 0, f"cannot read the process table: {err[:300]}"
    procs = [" ".join(ln.split()) for ln in out.splitlines() if ln.strip()]
    ours = [ln for ln in procs if "kvbackup.py" in ln]
    # Positive control: the handler process was found, so the check below looked at something.
    assert ours, f"no running process for {APP}/bin/kvbackup.py in:\n" + "\n".join(p[:300] for p in procs[:60])
    wrong = [ln for ln in ours if "python3.13" not in ln.split(" ")[0]]
    assert not wrong, f"the handler is not running on python3.13: {wrong}"
