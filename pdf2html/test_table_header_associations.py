"""Association checks for the registered missing-header-ID repair and final reader."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bs4 import BeautifulSoup
from content_accessibility_utility_on_aws.remediate.remediation_strategies.table_remediation import (
    remediate_table_headers_id,
)
from reader_view import render_reader


def repair(soup):
    return remediate_table_headers_id(soup, {'type': 'table-missing-headers-id', 'selector': '#measurements'})


def document(rows):
    return BeautifulSoup(
        '<html lang="en"><head><title>Results</title></head><body><article>'
        '<a href="#score">Score definition</a><p id="th-r2-c1">Study participants</p>'
        '<table id="measurements">' + rows + '</table></article></body></html>', 'html.parser')


class TableHeaderAssociationTests(unittest.TestCase):
    def labels(self, soup, cell):
        targets = []
        for key in cell['headers']:
            matches = soup.find_all(id=key)
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].name, 'th')
            self.assertIs(matches[0].find_parent('table'), cell.find_parent('table'))
            targets.append(matches[0].get_text(strip=True))
        return targets

    def test_exact_scores_survive_remediation_and_final_reader(self):
        soup = document('<thead><tr><th scope="col">Name</th><th id="score" scope="col">Score</th></tr></thead>'
                        '<tbody><tr><th scope="row">Alice</th><td headers="bob score">42</td></tr>'
                        '<tr><th scope="row" id="bob">Bob</th><td>71</td></tr></tbody>')
        self.assertTrue(repair(soup))
        self.assertEqual(soup.find(id='th-r2-c1').name, 'p')
        for cell, label in zip(soup.select('td'), ['Alice', 'Bob']):
            self.assertEqual(self.labels(soup, cell), ['Score', label])
        before = str(soup)
        self.assertIsNone(repair(soup))
        self.assertEqual(str(soup), before)
        with TemporaryDirectory() as out:
            target = Path(out)/'article.html'
            target.write_text(before, encoding='utf-8')
            render_reader(target, 'Results')
            final = BeautifulSoup(target.read_text(encoding='utf-8'), 'html.parser')
        self.assertEqual(final.find(id='score').text, 'Score')
        self.assertTrue(final.select_one('a[href="#score"]'))
        self.assertEqual({c.text: self.labels(final, c) for c in final.select('td')},
                         {'42':['Score', 'Alice'], '71':['Score', 'Bob']})

    def test_logical_positions_include_spans_and_row_groups(self):
        soup = document('<colgroup span="1"></colgroup><colgroup span="2"></colgroup>'
                        '<thead><tr><th rowspan="2" scope="col">Participant</th>'
                        '<th colspan="2" scope="colgroup">Measurements</th></tr>'
                        '<tr><th scope="col">Before</th><th scope="col">After</th></tr></thead>'
                        '<tbody><tr><th colspan="3" scope="rowgroup">A cohort</th></tr>'
                        '<tr><th rowspan="2" scope="row">Alice</th><td>1</td><td>2</td></tr>'
                        '<tr><td colspan="2">Missing</td></tr></tbody>'
                        '<tbody><tr><th colspan="3" scope="rowgroup">B cohort</th></tr>'
                        '<tr><th scope="row">Bob</th><td>3</td><td>4</td></tr></tbody>')
        self.assertTrue(repair(soup))
        actual = {td.text: set(self.labels(soup, td)) for td in soup.select('td')}
        self.assertEqual(actual['Missing'], {'Measurements', 'Before', 'After', 'Alice', 'A cohort'})
        self.assertEqual(actual['2'], {'Measurements', 'After', 'Alice', 'A cohort'})
        self.assertEqual(actual['3'], {'Measurements', 'Before', 'Bob', 'B cohort'})

    def test_duplicate_label_text_does_not_duplicate_ids(self):
        soup = document('<tr><th scope="col">Name</th><th scope="col">Score</th></tr>'
                        '<tr><th scope="row">Same</th><td>1</td></tr>'
                        '<tr><th scope="row">Same</th><td>2</td></tr>')
        self.assertTrue(repair(soup))
        for row in soup.select('tr')[1:]:
            self.assertEqual(self.labels(soup,row.td), ['Score','Same'])
            self.assertIn(row.th['id'], row.td['headers'])

    def test_preserve_authored_supplemental_links(self):
        soup = document('<tbody><tr><th id="extra">Experimental</th><th scope="col" id="score">Score</th></tr>'
                        '<tr><th scope="row">Alice</th><td headers="score extra">42</td></tr></tbody>')
        self.assertTrue(repair(soup))
        self.assertEqual(self.labels(soup,soup.td), ['Score','Alice','Experimental'])

    def test_empty_header_corner_does_not_block_lookup(self):
        soup = document('<thead><tr><td></td><th scope="col">Score</th></tr></thead>'
                        '<tbody><tr><th scope="row">Alice</th><td>42</td></tr></tbody>')
        self.assertTrue(repair(soup))
        self.assertFalse(soup.thead.td.has_attr('headers'))
        self.assertEqual(self.labels(soup, soup.tbody.td), ['Score', 'Alice'])

    def test_unsupported_structure_retains_authored_content(self):
        for rows in [
                '<thead><tr><th scope="col">Name</th><th scope="col">Score</th></tr></thead>'
                '<tbody><tr><th>Alice</th><td>42</td></tr></tbody>',
                '<thead><tr><th scope="col" id="dup">A</th><th scope="col" id="dup">B</th></tr></thead>'
                '<tbody><tr><td headers="dup">1</td><td>2</td></tr></tbody>',
                '<thead><tr><th scope="col" rowspan="2">A</th><th scope="col">B</th></tr></thead>'
                '<tbody><tr><td>1</td><td>2</td></tr></tbody>',
                '<tr><th scope="col">A</th><th scope="col">B</th></tr>'
                '<tr><td>1</td><td><table><tr><td>inside</td></tr></table></td></tr>',
        ]:
            with self.subTest(rows=rows):
                soup = document(rows)
                before = str(soup)
                self.assertIsNone(repair(soup))
                self.assertEqual(str(soup),before)


if __name__ == '__main__':
    unittest.main()
