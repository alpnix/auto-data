"""
Offline tests for how the setup agent reads an uploaded CSV ("your own job" on /try): which
columns identify a row and which are fields to collect.

  python -m unittest tests.test_setup
"""

import unittest

from agents.setup.setup_agent import _identity_columns


def rows(csv_text):
    import csv
    return list(csv.DictReader(csv_text.strip().splitlines()))


class IdentityColumns(unittest.TestCase):
    def check(self, csv_text, expected):
        r = rows(csv_text)
        self.assertEqual(_identity_columns(list(r[0].keys()), r), expected)

    def test_leading_identifier_columns_filled_on_every_row(self):
        self.check("Institution,Name,PhD\nAmherst College,Jane Doe,Cornell\n", ["Institution", "Name"])

    def test_a_name_like_field_to_collect_is_not_an_identifier(self):
        # "program_name" looks like a name, but it is empty in some rows: a field to collect.
        self.check("college,state,esports_program,program_name\nDavidson College,North Carolina,,\n"
                   "University of Utah,Utah,Yes,Utah Esports\n", ["college", "state"])

    def test_the_first_column_counts_even_without_an_identifier_header(self):
        self.check("title,year,director\nAlien,1979,\nHeat,1995,Michael Mann\n", ["title"])

    def test_words_are_matched_whole(self):
        # "paid" contains "id" but is not an identifier.
        self.check("college,paid,tuition\nDavidson College,yes,\n", ["college"])


if __name__ == "__main__":
    unittest.main()
