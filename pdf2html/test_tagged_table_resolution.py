"""A headerless survey must survive conversion from tagged PDF to article HTML."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf
from bs4 import BeautifulSoup

from pdf_reader_extract import extract_article
from reader_view import render_reader


CAPTION = "Table 1: Survey statements."
BEFORE = "Visitors answered the following questions."
AFTER = "Each response was recorded once."
STATEMENTS = (
    "I could open the exhibit.",
    "The prompts were clear.",
    "I followed the instructions.",
    "The interface felt familiar.",
    "I understood the controls.",
    "The display was legible.",
    "I could hear the audio.",
    "The interaction was convenient.",
)


def survey_pdf(invalid_reference=None, first_statement_ops=None, *, caption_in_table=False):
    """Build actual marked content and a parent tree. Cells have no printed grid."""
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_font(fontname="helv")
        root = doc.get_new_xref()
        parent_tree = doc.get_new_xref()
        owners = []
        stream = []

        def element(role, parent):
            xref = doc.get_new_xref()
            doc.update_object(xref, f"<< /Type /StructElem /S /{role} /P {parent} 0 R /Pg {page.xref} 0 R >>")
            return xref

        def children(parent, items):
            refs = " ".join(f"{child} 0 R" for child in items)
            doc.xref_set_key(parent, "K", f"[{refs}]")

        def marked_text(owner, x, y, value, reference=None, text_ops=None):
            mcid = len(owners)
            owners.append(owner)
            doc.xref_set_key(owner, "K", str(mcid if reference is None else reference))
            ops = text_ops if text_ops is not None else f"({value}) Tj"
            stream.append(f"/P << /MCID {mcid} >> BDC BT /helv 11 Tf {x} {y} Td {ops} ET EMC")
            return mcid

        article = element("Document", root)
        before = element("P", article)
        marked_text(before, 50, 720, BEFORE)
        table = element("Table", article)
        caption = element("Caption", table if caption_in_table else article)
        marked_text(caption, 50, 690, CAPTION)
        rows = []
        for i, statement in enumerate(STATEMENTS):
            row = element("TR", table)
            rows.append(row)
            qcell, value_cell = element("TD", row), element("TD", row)
            children(row, [qcell, value_cell])
            qtext, value_text = element("P", qcell), element("P", value_cell)
            children(qcell, [qtext])
            children(value_cell, [value_text])
            y = 674 - i * 16
            qid = marked_text(qtext, 50, y, f"Q{i + 1}")
            reference = None
            if i == 0 and invalid_reference:
                reference = qid if invalid_reference == "duplicate" else 9999
            marked_text(value_text, 135, y, statement, reference,
                        text_ops=first_statement_ops if i == 0 else None)
        children(table, [caption, *rows] if caption_in_table else rows)
        after = element("P", article)
        marked_text(after, 50, 510, AFTER)
        children(article, [before, table, after] if caption_in_table else [before, caption, table, after])
        owner_refs = " ".join(f"{ref} 0 R" for ref in owners)
        doc.update_object(parent_tree, f"<< /Nums [0 [{owner_refs}]] >>")
        doc.update_object(root, f"<< /Type /StructTreeRoot /K [{article} 0 R] /ParentTree {parent_tree} 0 R >>")
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
        doc.xref_set_key(page.xref, "StructParents", "0")
        contents = doc.get_new_xref()
        doc.update_object(contents, "<< >>")
        doc.update_stream(contents, "\n".join(stream).encode("ascii"))
        page.set_contents(contents)
        return doc.tobytes()


class TaggedSurveyTests(unittest.TestCase):
    def test_tagged_cell_preserves_text_rise_and_literal_markup(self):
        ops = ("(10) Tj /helv 7 Tf 4 Ts (2) Tj 0 Ts /helv 11 Tf ( and H) Tj "
               "/helv 7 Tf -2.4 Ts (2) Tj 0 Ts /helv 11 Tf (O <sup> & 102) Tj")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "article.html"
            path.write_text(extract_article(survey_pdf(first_statement_ops=ops)), encoding="utf-8")
            render_reader(path, "Survey results")
            table = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser").table
        self.assertEqual(table["data-local-table"], "tagged")
        row = table.select_one("tbody tr")
        self.assertEqual(row.td.decode_contents(), "10<sup>2</sup> and H<sub>2</sub>O &lt;sup&gt; &amp; 102")
        self.assertEqual(row.td["headers"], [row.th["id"]])
        self.assertEqual(row.th.text, "Q1")
        self.assertEqual(table.caption.text, CAPTION)

    def test_tagged_survey_keeps_every_label_and_statement_in_one_row(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "article.html"
            path.write_text(extract_article(survey_pdf()), encoding="utf-8")
            render_reader(path, "Survey results")
            soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
        self.assertEqual(len(soup.select("table")), 1)
        table = soup.table
        self.assertEqual(table.caption.get_text(" ", strip=True), CAPTION)
        self.assertFalse(table.select("thead, th[scope=col]"))
        rows = table.select("tr")
        self.assertEqual(len(rows), len(STATEMENTS))
        for i, (row, statement) in enumerate(zip(rows, STATEMENTS), 1):
            label, cell = row.find_all(["th", "td"], recursive=False)
            self.assertEqual((label.name, label.get("scope"), label.get_text(strip=True)), ("th", "row", f"Q{i}"))
            self.assertEqual((cell.name, cell.get_text(" ", strip=True)), ("td", statement))
            self.assertIn(label["id"], cell["headers"])
            self.assertEqual(len(soup.find_all(id=label["id"])), 1)
        body = soup.get_text(" ", strip=True)
        for text in (BEFORE, CAPTION, AFTER, *STATEMENTS):
            self.assertEqual(body.count(text), 1, text)
        self.assertLess(body.index(BEFORE), body.index(CAPTION))
        self.assertLess(body.index(STATEMENTS[-1]), body.index(AFTER))

    def test_incomplete_and_shared_cell_references_preserve_the_source(self):
        for invalid in ("missing", "duplicate"):
            with self.subTest(invalid=invalid):
                soup = BeautifulSoup(extract_article(survey_pdf(invalid)), "html.parser")
                self.assertIsNone(soup.table)
                text = soup.get_text(" ", strip=True)
                for phrase in (AFTER, BEFORE, CAPTION, *STATEMENTS):
                    self.assertEqual(text.count(phrase), 1, phrase)


if __name__ == "__main__":
    unittest.main()
