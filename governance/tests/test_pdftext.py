"""Column order and page number handling in PDF text extraction."""

import io

from django.test import SimpleTestCase
from pypdf import PdfReader

from governance import extraction, pdftext
from governance.tests.pdf_fixtures import LEFT_COLUMN, RIGHT_COLUMN, make_pdf, two_column_page

LEFT_TEXT = " ".join(LEFT_COLUMN[1:5])
RIGHT_TEXT = " ".join(RIGHT_COLUMN[4:6])


class TwoColumnTests(SimpleTestCase):
    def test_plain_pypdf_mixes_interleaved_columns(self):
        # Confirms the fixture reproduces the problem being fixed.
        data = make_pdf([two_column_page(interleaved=True)])
        plain = PdfReader(io.BytesIO(data)).pages[0].extract_text()
        self.assertFalse(extraction.quote_in_text(LEFT_TEXT, plain))

    def test_interleaved_columns_are_rebuilt(self):
        text = pdftext.pdf_to_text(make_pdf([two_column_page(interleaved=True)]))
        self.assertTrue(extraction.quote_in_text(LEFT_TEXT, text))
        self.assertTrue(extraction.quote_in_text(RIGHT_TEXT, text))
        self.assertLess(text.index("Article II"), text.index("Article III"))

    def test_page_already_in_reading_order_is_kept(self):
        data = make_pdf([two_column_page(interleaved=False)])
        page = PdfReader(io.BytesIO(data)).pages[0]
        text, rebuilt = pdftext.page_text(page)
        self.assertFalse(rebuilt)
        self.assertTrue(extraction.quote_in_text(LEFT_TEXT, text))
        self.assertTrue(extraction.quote_in_text(RIGHT_TEXT, text))

    def test_single_column_page_is_kept(self):
        lines = [(72, 720 - 14 * i, line) for i, line in enumerate(LEFT_COLUMN)]
        text = pdftext.pdf_to_text(make_pdf([lines]))
        self.assertTrue(extraction.quote_in_text(LEFT_TEXT, text))

    def test_quote_across_page_break_survives_page_number(self):
        first = [(72, 720, "The chapter may revoke a bid upon a two-thirds"), (300, 40, "17")]
        second = [(72, 720, "affirmative vote of those members present and voting.")]
        text = pdftext.pdf_to_text(make_pdf([first, second]))
        self.assertNotIn("17", text)
        self.assertTrue(
            extraction.quote_in_text("revoke a bid upon a two-thirds affirmative vote of those members present", text)
        )


class HelperTests(SimpleTestCase):
    def test_matching_order_shares_all_pairs(self):
        self.assertEqual(pdftext.shared_pair_share("a b c d", "a b\nc d"), 1.0)

    def test_mixed_order_shares_few_pairs(self):
        self.assertLess(pdftext.shared_pair_share("a b c\nd e f", "a b x y\nc d z"), 0.9)

    def test_page_number_lines_dropped(self):
        self.assertEqual(pdftext.drop_page_numbers("Text\n12\nPage 3\nMore"), "Text\nMore")
