"""PDF text extraction that keeps two-column pages in reading order.

Most exports (Google Docs, Word) write text in reading order, so the page's own
order is kept by default. Some tools write two-column pages row by row, which mixes
the columns. For a page with a clear gutter, the text is also rebuilt column by
column from pypdf's layout mode. When the page's own order breaks too many of the
rebuilt text's word pairs, the rebuilt text is used instead.
"""

import io
import re

# Share of the rebuilt text's word pairs that must also appear in the page's own
# order for that order to count as already correct.
MIN_SHARED_PAIRS = 0.90

# A gutter must sit inside this share of the layout row width.
GUTTER_BAND = (0.30, 0.70)
MIN_TWO_SIDED_SHARE = 0.25
MIN_TWO_SIDED_ROWS = 6
GUTTER_HALF_WIDTH = 1

_PAGE_NUMBER = re.compile(r"^\s*(page\s+)?\d{1,3}\s*$", re.IGNORECASE)


def _word_pairs(text: str) -> set[tuple[str, str]]:
    words = re.sub(r"-\s*\n\s*", "", text).lower().split()
    return set(zip(words, words[1:]))


def shared_pair_share(rebuilt: str, stream: str) -> float:
    """Share of the rebuilt text's word pairs that the stream-order text also has."""
    rebuilt_pairs = _word_pairs(rebuilt)
    if not rebuilt_pairs:
        return 1.0
    return len(rebuilt_pairs & _word_pairs(stream)) / len(rebuilt_pairs)


def _is_blank(row: str, col: int) -> bool:
    lo, hi = max(0, col - GUTTER_HALF_WIDTH), col + GUTTER_HALF_WIDTH + 1
    return row[lo:hi].strip() == ""


def _two_sided(row: str, col: int) -> bool:
    return _is_blank(row, col) and bool(row[:col].strip()) and bool(row[col:].strip())


def find_gutter(rows: list[str]) -> int | None:
    """Return the character column of the gutter in layout text, or None."""
    text_rows = [r for r in rows if r.strip()]
    if not text_rows:
        return None
    width = max(len(r) for r in text_rows)
    best_col, best_score = None, 0
    for col in range(int(width * GUTTER_BAND[0]), int(width * GUTTER_BAND[1]) + 1):
        two_sided = sum(1 for r in text_rows if _two_sided(r, col))
        crossing = sum(1 for r in text_rows if not _is_blank(r, col))
        score = two_sided - 2 * crossing
        if score > best_score:
            best_col, best_score = col, score
    if best_col is None:
        return None
    two_sided = sum(1 for r in text_rows if _two_sided(r, best_col))
    if two_sided < MIN_TWO_SIDED_ROWS or two_sided < MIN_TWO_SIDED_SHARE * len(text_rows):
        return None
    return best_col


def order_columns(layout_text: str) -> str | None:
    """Rebuild one page of layout text column by column. None when no gutter is found."""
    rows = layout_text.split("\n")
    col = find_gutter(rows)
    if col is None:
        return None

    out, left, right = [], [], []

    def flush():
        out.extend(left)
        out.extend(right)
        left.clear()
        right.clear()

    for r in rows:
        if not r.strip():
            continue
        if not _is_blank(r, col):
            # Row runs across the gutter, such as a full-width heading.
            flush()
            out.append(r.strip())
            continue
        if r[:col].strip():
            left.append(r[:col].strip())
        if r[col:].strip():
            right.append(r[col:].strip())
    flush()
    return "\n".join(out)


def drop_page_numbers(page_text: str) -> str:
    """Remove lines that hold only a page number."""
    return "\n".join(line for line in page_text.split("\n") if not _PAGE_NUMBER.match(line))


def page_text(page) -> tuple[str, bool]:
    """Return (text, rebuilt) for one page. rebuilt is True when columns were reordered.

    The page's own order wins unless the page has two columns and its own order
    breaks too many of the word pairs that a column-by-column reading gives.
    """
    stream = page.extract_text() or ""
    rebuilt = order_columns(page.extract_text(extraction_mode="layout") or "")
    if rebuilt is not None and shared_pair_share(rebuilt, stream) < MIN_SHARED_PAIRS:
        return drop_page_numbers(rebuilt).strip(), True
    return drop_page_numbers(stream).strip(), False


def pdf_pages(data: bytes) -> list[str]:
    """Return reading-order text for each page. A page with no text layer gives an empty string."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return [page_text(page)[0] for page in reader.pages]


def pdf_to_text(data: bytes) -> str:
    return "\n\n".join(p for p in pdf_pages(data) if p)
