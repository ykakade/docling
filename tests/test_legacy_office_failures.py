# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

"""Failed LibreOffice conversions of legacy Office files, seen by the caller.

The tests run a small shell script in place of LibreOffice, so that the real
subprocess and timeout code runs on a machine without LibreOffice.
"""

import subprocess
import sys
import tempfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

import pytest

from docling.backend import msword_backend
from docling.backend.docx.drawingml import utils as drawingml_utils
from docling.datamodel.base_models import (
    ConversionStatus,
    DocumentStream,
    FailureCategory,
)
from docling.document_converter import DocumentConverter
from docling.exceptions import (
    ConversionError,
    DocumentLoadError,
    DocumentLoadTimeoutError,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the LibreOffice stand-in is a shell script"
)

_OLE2_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_JUNK = {
    "doc": _OLE2_SIGNATURE + b"\x00" * 600,
    "ppt": _OLE2_SIGNATURE + b"\x00" * 600,
    "xls": _OLE2_SIGNATURE + b"\x00" * 600,
    "rtf": b"{\\rtf1 cut short",
}


@pytest.fixture
def install_soffice(monkeypatch, tmp_path) -> Callable[[str], Path]:
    def install(body: str) -> Path:
        script = tmp_path / "soffice"
        script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(0o755)
        monkeypatch.setenv("DOCLING_LIBREOFFICE_CMD", str(script))
        return script

    return install


@pytest.fixture
def short_timeout(monkeypatch) -> None:
    convert = drawingml_utils.convert_to_modern_format
    monkeypatch.setattr(
        msword_backend,
        "convert_to_modern_format",
        lambda source, source_suffix, target_suffix: convert(
            source, source_suffix, target_suffix, timeout_s=1
        ),
    )


def _stream(suffix: str) -> DocumentStream:
    return DocumentStream(name=f"broken.{suffix}", stream=BytesIO(_JUNK[suffix]))


def _convert_batch(suffix: str):
    html = b"<html><body><p>Second document.</p></body></html>"
    broken, second = DocumentConverter().convert_all(
        [_stream(suffix), DocumentStream(name="second.html", stream=BytesIO(html))],
        raises_on_error=False,
    )
    assert second.status == ConversionStatus.SUCCESS
    assert "Second document." in second.document.export_to_markdown()

    assert broken.status == ConversionStatus.FAILURE
    [error] = broken.errors
    return error


@pytest.mark.parametrize("suffix", sorted(_JUNK))
@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("exit 3", "it exited with status 3."),
        ("exit 0", "it did not produce an output file."),
    ],
)
def test_batch_continues_after_failed_conversion(install_soffice, suffix, body, reason):
    install_soffice(body)

    error = _convert_batch(suffix)

    assert error.category == FailureCategory.BACKEND_FAILURE
    assert error.error_message == (
        f"LibreOffice could not convert the .{suffix} file to "
        f".{'docx' if suffix == 'rtf' else suffix + 'x'}: {reason}"
    )


def test_batch_continues_after_timeout(install_soffice, short_timeout):
    install_soffice("sleep 30")

    error = _convert_batch("doc")

    assert error.category == FailureCategory.TIMEOUT
    assert "did not finish within 1 seconds" in error.error_message


def test_batch_continues_when_libreoffice_cannot_start(install_soffice):
    install_soffice("exit 0").chmod(0o644)

    error = _convert_batch("doc")

    # The input file itself is readable, so it must not be blamed.
    assert error.category == FailureCategory.UNKNOWN


def test_convert_raises_conversion_error_with_cause(install_soffice):
    install_soffice("exit 1")

    with pytest.raises(ConversionError, match="exited with status 1") as exc_info:
        DocumentConverter().convert(_stream("doc"))

    load_error = exc_info.value.__cause__
    assert isinstance(load_error, DocumentLoadError)
    assert isinstance(load_error.__cause__, subprocess.CalledProcessError)


@pytest.mark.parametrize(
    ("body", "expected"),
    [("exit 1", DocumentLoadError), ("sleep 30", DocumentLoadTimeoutError)],
)
def test_failed_conversion_removes_temporary_directories(
    install_soffice, monkeypatch, tmp_path, body, expected
):
    install_soffice(body)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    with pytest.raises(expected):
        drawingml_utils.convert_to_modern_format(
            BytesIO(_JUNK["doc"]), "doc", "docx", timeout_s=1
        )

    assert list(scratch.iterdir()) == []
