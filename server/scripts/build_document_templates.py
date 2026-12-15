"""Generate the seed DOCX templates; rerunning it reproduces identical bytes.

Usage: uv run python scripts/build_document_templates.py
"""

import io
import zipfile
from datetime import datetime
from pathlib import Path

from docx import Document

OUTPUT_DIR = (
    Path(__file__).resolve().parent.parent / "openflow" / "seeds" / "deped_teacher_1" / "documents"
)
# Fixed timestamp so the zip bytes do not depend on when the script runs
FIXED_TIME = datetime(2026, 1, 1, 0, 0, 0)
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def add_runs(document: Document, parts: list[str], style: str | None = None) -> None:
    """Add one paragraph; every part is its own run, so each Jinja tag lives in a single run."""
    paragraph = document.add_paragraph(style=style)
    # One run per part keeps a tag from being split by Word's run-splitting
    for part in parts:
        paragraph.add_run(part)


def build_appointment_paper() -> Document:
    """Plain-paragraph appointment letter: no images, no tables."""
    document = Document()
    add_runs(document, ["Appointment - ", "{{ org.name }}"], style="Title")
    add_runs(document, ["Date: ", "{{ issued_on }}"])
    add_runs(document, ["Reference: ", "{{ application.id }}"])
    add_runs(
        document,
        [
            "{{ candidate.full_name }}",
            " is appointed to the position of ",
            "{{ job.title }}",
            "{% if job.department %}",
            ", {{ job.department }}",
            "{% endif %}",
            ", effective on acceptance.",
        ],
    )
    add_runs(document, [""])
    add_runs(document, ["______________________________"])
    add_runs(document, ["Authorized signatory"])
    # Fixed core properties make the package reproducible
    properties = document.core_properties
    properties.created = FIXED_TIME
    properties.modified = FIXED_TIME
    properties.last_modified_by = "OpenFlow"
    properties.author = "OpenFlow"
    properties.revision = 1
    return document


def to_reproducible_bytes(document: Document) -> bytes:
    """Save the document, then rewrite the zip with fixed entry timestamps."""
    raw = io.BytesIO()
    document.save(raw)
    output = io.BytesIO()
    with zipfile.ZipFile(raw) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as sink:
        # Copy entries in stored order, replacing the save-time timestamp
        for info in source.infolist():
            clone = zipfile.ZipInfo(info.filename, date_time=FIXED_ZIP_TIME)
            clone.compress_type = zipfile.ZIP_DEFLATED
            clone.external_attr = info.external_attr
            sink.writestr(clone, source.read(info.filename))
    return output.getvalue()


def main() -> None:
    """Write every seed template into the DepEd seed's documents directory."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUTPUT_DIR / "appointment_paper.docx"
    target.write_bytes(to_reproducible_bytes(build_appointment_paper()))
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
