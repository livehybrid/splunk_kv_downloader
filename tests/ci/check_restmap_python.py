"""
Fail unless every script the shipped app registers in restmap.conf pins the Python it needs.

Usage: check_restmap_python.py <tarball> [<python>]   (default python 3.13)

Splunk 10.4 and 10.6 still run a handler without python.required on Python 3.9, where the
vendored splunk-sdk 3 does not import, and the handler dies before it answers.

Why this is not the shared app-package `require-python` input: that check only looks at
restmap stanzas with `handlertype = python` (admin handlers) and inputs.conf. This app's
handler is a persistent `[script:...]` stanza with `scripttype = persist`, which it skips,
so the input passed with python.required deleted (mutant run 52032711842).

Reads the tarball that ships, with tarfile and configparser, not the repo tree.
"""
from __future__ import annotations

import configparser
import sys
import tarfile


def check(tarball: str, want: str = "3.13") -> list[str]:
    with tarfile.open(tarball) as tf:
        members = [m for m in tf.getmembers() if m.name.endswith("/default/restmap.conf")]
        if len(members) != 1:
            return [f"expected one default/restmap.conf in {tarball}, found {len(members)}"]
        text = tf.extractfile(members[0]).read().decode("utf-8")
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    cp.read_string(text)
    problems, seen = [], 0
    for stanza in cp.sections():
        if not stanza.startswith("script:") and cp.get(stanza, "handlertype", fallback="") != "python":
            continue          # [expose:...] and friends register no code
        seen += 1
        got = (cp.get(stanza, "python.required", fallback=""), cp.get(stanza, "python.version", fallback=""))
        if got != (want, "python3"):
            problems.append(f"[{stanza}] python.required={got[0]!r} python.version={got[1]!r}, "
                            f"want {want!r} and 'python3'")
    if not seen:
        problems.append("no script or python handler stanza found in restmap.conf: the check looked at nothing")
    return problems


if __name__ == "__main__":
    bad = check(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "3.13")
    for line in bad:
        print(f"::error::{line}")
    if bad:
        sys.exit(1)
    print("every restmap.conf script pins python.required and python.version")
