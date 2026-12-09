"""Converter failure receipts and output preservation."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from convert_dwg import convert, file_sha256


class DwgConversionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.source = folder / "source.dwg"
        self.source.write_bytes(b"synthetic input")
        self.converter = folder / "dwg2dxf"
        self.converter.touch()
        self.output = folder / "result.dxf"

    def driver(self, error=False):
        def run(argv, **kwargs):
            if argv[1] == "--version":
                return subprocess.CompletedProcess(argv, 0, b"LibreDWG test build")
            ezdxf.new().saveas(Path(argv[2]))
            if error:
                kwargs["stdout"].write(b"ERROR: partial conversion\n")
            return subprocess.CompletedProcess(argv, 0)
        return run

    def test_readable_output_has_both_hashes_and_cannot_overwrite(self):
        with patch("convert_dwg.subprocess.run", side_effect=self.driver()):
            first = convert(self.source, self.output, self.converter)
            second = convert(self.source, self.output, self.converter)
        self.assertEqual(first["status"], "READABLE_DXF")
        self.assertEqual(first["compliance_status"], "UNKNOWN")
        self.assertEqual(first["output_sha256"], file_sha256(self.output))
        self.assertEqual(first["source_sha256"], file_sha256(self.source))
        self.assertEqual(second["reason"], "output_already_exists")

    def test_converter_errors_with_zero_exit_leave_no_output(self):
        with patch("convert_dwg.subprocess.run", side_effect=self.driver(error=True)):
            result = convert(self.source, self.output, self.converter)
        self.assertEqual(result["reason"], "converter_reported_failure")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["error_count"], 1)
        self.assertFalse(self.output.exists())
