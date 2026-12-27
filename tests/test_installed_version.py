"""
The Splunk under test is running the package that ships.

CI installs dist/kv_downloader-<version>.tar.gz (the artefact the release publishes) and
passes the version string its own app.conf declares as EXPECT_APP_VERSION, read from the
tarball by tar, never from the running app. A job that assembles the app a second time,
or an app.conf that was not stamped, reports a different string and these go red.

The running app is read two ways the tarball read does not use: the apps endpoint and the
raw [launcher] and [id] stanzas of conf-app as splunkd serves them.
"""
from __future__ import annotations

import os

import pytest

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
