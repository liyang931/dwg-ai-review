from dataclasses import replace
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from attachment_intake import (
    AttachmentIdentity, RecoveredAttachment, IntakeError, verified_attachment_bytes,
)


@unittest.skipUnless(os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"),
                     "tests require link-safe POSIX opener")
class GuardTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()
        self.data = b"synthetic, not a real drawing"
        self.file = self.root / "same.dxf"
        self.file.write_bytes(self.data)
        self.identity = AttachmentIdentity("test-attachment", "test-backing", "v1",
                                           hashlib.sha256(self.data).hexdigest())
        self.recover = Mock(return_value=RecoveredAttachment(self.identity, "same.dxf"))
        self.parser = Mock()

    def check(self, **kw):
        args = dict(requested=self.identity, admitted=self.identity, recover=self.recover,
                    staging_root=self.root, max_bytes=1000)
        args.update(kw)
        return self.parser(verified_attachment_bytes(**args))

    def denied(self, code, **kw):
        with self.assertRaisesRegex(IntakeError, "^" + code + "$"):
            self.check(**kw)
        self.parser.assert_not_called()

    def staged(self, path):
        self.recover.return_value = RecoveredAttachment(self.identity, path)

    def test_valid_bytes_only(self):
        self.check()
        self.recover.assert_called_once_with("test-attachment", "v1")
        self.parser.assert_called_once_with(self.data)

    def test_same_name_replaced(self):
        self.file.write_bytes(b"replacement with same name")
        self.denied("attachment_content_sha256_mismatch")

    def test_claim_cannot_be_its_own_receipt(self):
        self.denied("trusted_attachment_source_unavailable", admitted=None)
        self.recover.assert_not_called()
        self.denied("trusted_attachment_source_unavailable", recover=None)

    def test_receipt_missing(self):
        self.recover.return_value = None
        self.denied("trusted_recovery_receipt_unavailable")

    def test_cross_backing_id(self):
        alternate = replace(self.identity, backing_id="other-backing")
        self.denied("attachment_admission_identity_mismatch", requested=alternate)
        self.recover.assert_not_called()
        self.recover.return_value = RecoveredAttachment(alternate, "same.dxf")
        self.denied("attachment_recovery_identity_mismatch")

    def test_wrong_attachment_id_or_version(self):
        for k in ("attachment_id", "version"):
            self.denied("attachment_admission_identity_mismatch",
                        requested=replace(self.identity, **{k: "other"}))
        self.recover.assert_not_called()
        self.denied("requested_attachment_identity_invalid",
                    requested=replace(self.identity, version=""))

    def test_symlink_and_directory_symlink(self):
        (self.root / "link.dxf").symlink_to(self.file)
        self.staged("link.dxf")
        self.denied("attachment_not_regular")
        (self.root / "sub").symlink_to(self.root, target_is_directory=True)
        self.staged("sub/same.dxf")
        self.denied("attachment_path_unsafe_or_unavailable")

    def test_hard_link(self):
        (self.root / "alias.dxf").hardlink_to(self.file)
        self.staged("alias.dxf")
        self.denied("attachment_not_regular")

    def test_fifo_and_directory(self):
        os.mkfifo(self.root / "fifo.dxf")
        self.staged("fifo.dxf")
        self.denied("attachment_not_regular")
        (self.root / "dir.dxf").mkdir()
        self.staged("dir.dxf")
        self.denied("attachment_not_regular")

    def test_path_escape_and_size_cap(self):
        for path in ("../other.dxf", "/out.dxf", "C:\\fake.dxf"):
            self.staged(path)
            self.denied("attachment_path_invalid")
        self.staged("same.dxf")
        self.denied("attachment_size_limit", max_bytes=1)


if __name__ == "__main__":
    unittest.main()
