#!/usr/bin/env python3
"""The proof for the large-file fallback: a 1 MB file is a transport problem.

WHAT WENT WRONG, exactly.

`fleet_schedules()` read the control panel's fleet scan through the contents API
and base64-decoded the envelope's `content`. That works up to 1 MB. Past it the
API answers with the envelope and NONE of the file:

    {"name": "inventory.json", "size": 1129493,
     "content": "", "encoding": "none", "download_url": "https://raw..."}

`b"".decode()` is `""`, `json.loads("")` raises, the `except` sets the honest
"UNKNOWN, not empty" note - and the console published `scheduled workflows
UNKNOWN` on a file that was sitting there, 1,129,493 bytes of it, readable. The
dashboards reported a missing capability where the truth was a missing header.

What this test pins down:

  1. an envelope with `encoding: none` and empty `content` -> the RAW form of the
     same file is fetched and parsed (the fallback exists at all)
  2. a small inline file -> parsed from the envelope, with NO second request
     (the fallback is not paid for on every file)
  3. the raw request keeps the token (a private file must work too)
  4. the envelope's `download_url` is tried when the API's raw form refuses
  5. when nothing answers, it RAISES - it never returns an empty dict, because
     "could not look" is not "there are none"
  6. end to end through `fleet_schedules()`: the big-file estate yields real
     schedules instead of None, and the degraded note is not set

    python3 -m unittest discover -s tests -v

MIT. (c) 2026 Dr Sohil Momin.
"""
import importlib.util
import json
import os
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("drsoam", os.path.join(ROOT, "drsoam.py"))
drsoam = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drsoam)

URL = "https://api.github.com/repos/drsamonline/control-panel/contents/docs/inventory.json"
RAW = "https://raw.githubusercontent.com/drsamonline/control-panel/main/docs/inventory.json"

INVENTORY = {"repos": [{"repo": "forge", "workflows": [
    {"file": "heartbeat.yml", "name": "Heartbeat", "triggers": {"crons": ["0 4 * * *"]}}]}]}


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode("utf-8")

    def read(self, *a):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def envelope_none():
    return {"name": "inventory.json", "size": 1129493, "content": "",
            "encoding": "none", "download_url": RAW}


def envelope_inline(payload):
    import base64
    return {"name": "inventory.json", "size": 40,
            "content": base64.b64encode(json.dumps(payload).encode()).decode(),
            "encoding": "base64", "download_url": RAW}


class LargeFileFallback(unittest.TestCase):
    def setUp(self):
        drsoam._CACHE.clear()
        drsoam.FAILED.clear()
        drsoam.DEGRADED[:] = []
        drsoam.AUTOMATION_SOURCE = "unknown"
        drsoam.AUTOMATION_NOTE = ""
        self._tok = os.environ.pop("GH_TOKEN", None)
        os.environ.pop("GITHUB_TOKEN", None)

    def tearDown(self):
        if self._tok is not None:
            os.environ["GH_TOKEN"] = self._tok

    # 1 -------------------------------------------------------------------
    def test_a_file_over_1mb_is_read_through_the_raw_form(self):
        seen = []

        def fake_urlopen(req, timeout=None):
            seen.append((req.full_url, req.get_header("Accept")))
            return _Resp(INVENTORY)

        with mock.patch.object(drsoam, "_get", return_value=envelope_none()), \
             mock.patch.object(drsoam.urllib.request, "urlopen", fake_urlopen):
            got = drsoam._get_file(URL)

        self.assertEqual(got, INVENTORY)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1], "application/vnd.github.raw")

    # 2 -------------------------------------------------------------------
    def test_a_small_file_is_read_inline_with_no_second_request(self):
        def boom(*a, **k):
            raise AssertionError("an inline file must not be fetched twice")

        with mock.patch.object(drsoam, "_get", return_value=envelope_inline(INVENTORY)), \
             mock.patch.object(drsoam.urllib.request, "urlopen", boom):
            got = drsoam._get_file(URL)

        self.assertEqual(got, INVENTORY)

    # 3 -------------------------------------------------------------------
    def test_the_raw_request_carries_the_token(self):
        seen = []

        def fake_urlopen(req, timeout=None):
            seen.append(req.get_header("Authorization"))
            return _Resp(INVENTORY)

        os.environ["GH_TOKEN"] = "ghs_example"
        with mock.patch.object(drsoam, "_get", return_value=envelope_none()), \
             mock.patch.object(drsoam.urllib.request, "urlopen", fake_urlopen):
            drsoam._get_file(URL)

        self.assertEqual(seen, ["Bearer ghs_example"])

    # 4 -------------------------------------------------------------------
    def test_the_download_url_is_the_fallback(self):
        seen = []

        def fake_urlopen(req, timeout=None):
            seen.append(req.full_url)
            if req.full_url == URL:
                raise OSError("raw form refused")
            return _Resp(INVENTORY)

        with mock.patch.object(drsoam, "_get", return_value=envelope_none()), \
             mock.patch.object(drsoam.urllib.request, "urlopen", fake_urlopen):
            got = drsoam._get_file(URL)

        self.assertEqual(got, INVENTORY)
        self.assertEqual(seen, [URL, RAW])

    # 5 -------------------------------------------------------------------
    def test_a_file_that_never_answers_raises_and_is_not_empty(self):
        def refuse(req, timeout=None):
            raise OSError("no")

        with mock.patch.object(drsoam, "_get", return_value=envelope_none()), \
             mock.patch.object(drsoam.urllib.request, "urlopen", refuse):
            with self.assertRaises(drsoam.FetchError):
                drsoam._get_file(URL)
        self.assertTrue(drsoam.FAILED, "a failed read must be recorded, not swallowed")

    # 6 -------------------------------------------------------------------
    def test_fleet_schedules_reads_a_big_file_estate(self):
        with mock.patch.object(drsoam, "_get", return_value=envelope_none()), \
             mock.patch.object(drsoam.urllib.request, "urlopen",
                               lambda req, timeout=None: _Resp(INVENTORY)):
            got = drsoam.fleet_schedules()

        self.assertIsNotNone(got, "a readable file must not be reported as UNKNOWN")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["repo"], "forge")
        self.assertEqual(got[0]["schedule"], "daily 04:00 UTC")
        self.assertEqual(drsoam.AUTOMATION_SOURCE, "fleet-scan")
        self.assertFalse([d for d in drsoam.DEGRADED if d["what"] == "scheduled workflows"])

    # 7 -------------------------------------------------------------------
    def test_fleet_schedules_still_says_unknown_when_the_file_is_unreadable(self):
        def refuse(req, timeout=None):
            raise OSError("no")

        with mock.patch.object(drsoam, "_get", return_value=envelope_none()), \
             mock.patch.object(drsoam.urllib.request, "urlopen", refuse):
            got = drsoam.fleet_schedules()

        self.assertIsNone(got)
        self.assertIn("UNKNOWN", drsoam.AUTOMATION_NOTE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
