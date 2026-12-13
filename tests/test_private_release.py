"""Private Github release transport: synthetic gh responses, no account or network."""
import hashlib
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from core import fetch, private_release


class PrivateRelease(unittest.TestCase):
    def test_latest_manifest_uses_gh_and_a_pinned_tag(self):
        with mock.patch.object(private_release.subprocess, "run") as run:
            run.side_effect = [subprocess.CompletedProcess([], 0, b"v1.2.3\n"),
                               subprocess.CompletedProcess([], 0, b"{}")]
            self.assertEqual(private_release.small(private_release.BASE + "/v1/releases.json"), (200, b"{}"))
            self.assertIn("releases-v1.2.3.json", run.call_args.args[0])
            self.assertIn("github.com/sanchopanda/hub-fork", run.call_args.args[0])

    def test_download_checks_size_and_sha_and_refuses_other_repositories(self):
        data = b"synthetic archive"
        url = private_release.BASE + "/releases/download/v1.2.3/code-1.2.3-open.tar.gz"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(private_release.subprocess, "run") as run:
            dest = os.path.join(tmp, "archive")

            def download(cmd, **_):
                with open(cmd[cmd.index("--output") + 1], "wb") as f:
                    f.write(data)
                return subprocess.CompletedProcess(cmd, 0, b"")

            run.side_effect = download
            with self.assertRaises(fetch.Failed):
                private_release.download(url.replace("sanchopanda/hub-fork", "acme/other"), dest,
                                         hashlib.sha256(data).hexdigest(), len(data), "layer", "again")
            run.assert_not_called()
            for digest, size in (("0" * 64, len(data)), (hashlib.sha256(data).hexdigest(), 1)):
                with self.assertRaises(fetch.Failed):
                    private_release.download(url, dest, digest, size, "layer", "again")
                self.assertFalse(os.path.exists(dest))
                self.assertFalse(os.path.exists(dest + ".part"))
            private_release.download(url, dest, hashlib.sha256(data).hexdigest(), len(data), "layer", "again")
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), data)
