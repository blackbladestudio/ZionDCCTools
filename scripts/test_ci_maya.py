import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from ci_maya import check_header, check_path, verify


class PublicReleaseTests(unittest.TestCase):
    def test_block_private_paths(self):
        for name in ("LegacyHH/a.py", "Maya/vendor/legacyhh_offline/file",
                     r"tools\LeGaCy-HH\file", "vendor/license.mgreg", "MG_LicenceConnector.txt",
                     "extra.ZIP", "vendor/tool.mll", "../tool.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_path(name)
        check_path("ZionTools/framework/files/deploy/database.db")

    def test_renamed_archive(self):
        with self.assertRaises(ValueError):
            check_header("image.png", b"PK\x03\x04data")

    def test_check_zip_and_metadata_even_if_checksum_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            name = "ZionDCCTools-Maya-1.2.3-win64.zip"
            with zipfile.ZipFile(root / name, "w") as archive:
                for file in ("VERSION", "InstallZionTools.bat", "UninstallZionTools.bat",
                             "Install_ZionTools.py", "ZionTools/scripts/ZionInitMenu.py",
                             "ZionTools/vendor/LEGACYHH/a.py"):
                    archive.writestr(file, "1.2.3")
            data = (root / name).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            (root / (name + ".sha256")).write_text(f"{digest}  {name}", encoding="ascii")
            manifest = dict(product="ZionDCCTools", dcc="Maya", version="1.2.3", sourceCommit="sha",
                            distribution="release-zip-only",
                            assets=[dict(name=name, size=len(data), files=6, sha256=digest)])
            for expected in ("forbidden", "core-only"):
                (root / "release.json").write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, expected):
                    verify(root, "1.2.3", "sha")
                manifest["legacyVersion"] = "1.0.1"
