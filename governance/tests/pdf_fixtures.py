"""Builds small PDFs in memory for tests. Text is written in the order given."""


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[list[tuple[float, float, str]]], width: int = 612, height: int = 792) -> bytes:
    """Return PDF bytes. Each page is a list of (x, y, text) lines in content stream order."""
    objects = []
    page_ids = []
    font_id = 3
    next_id = 4
    content_objects = []
    for lines in pages:
        ops = ["BT", "/F1 10 Tf"]
        for x, y, text in lines:
            ops.append(f"1 0 0 1 {x} {y} Tm ({_escape(text)}) Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        content_id, page_id = next_id, next_id + 1
        next_id += 2
        content_objects.append((content_id, b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"))
        content_objects.append(
            (
                page_id,
                (
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
                    f"/Contents {content_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>"
                ).encode(),
            )
        )
        page_ids.append(page_id)

    objects.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects.append((2, f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()))
    objects.append((font_id, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"))
    objects.extend(content_objects)
    objects.sort()

    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for obj_id, body in objects:
        offsets[obj_id] = len(out)
        out += b"%d 0 obj\n" % obj_id + body + b"\nendobj\n"
    xref = len(out)
    count = len(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % count
    for obj_id in range(1, count):
        out += b"%010d 00000 n \n" % offsets[obj_id]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, xref)
    return bytes(out)


LEFT_COLUMN = [
    "Article I. Amendments",
    "These bylaws may be amended by",
    "a two-thirds vote of the members",
    "present and voting, provided that",
    "notice was given one week ahead.",
    "Article II. Quorum",
    "A majority of all members in good",
    "standing shall constitute a quorum.",
]
RIGHT_COLUMN = [
    "Article III. Elections",
    "Officers are elected by a majority",
    "of the votes cast by secret ballot.",
    "Article IV. Removal",
    "An officer may be removed by a",
    "three-fourths vote of the chapter.",
    "Article V. Budget",
    "The budget is adopted by majority.",
]


def two_column_page(interleaved: bool, page_number: str | None = None):
    """Return one page of lines. Interleaved order writes each row left then right."""
    rows = []
    for i, (left, right) in enumerate(zip(LEFT_COLUMN, RIGHT_COLUMN)):
        y = 720 - 14 * i
        rows.append(((72, y, left), (330, y, right)))
    if interleaved:
        lines = [cell for row in rows for cell in row]
    else:
        lines = [row[0] for row in rows] + [row[1] for row in rows]
    if page_number:
        lines.append((300, 40, page_number))
    return lines
