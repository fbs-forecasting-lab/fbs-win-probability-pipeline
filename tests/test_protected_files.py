"""docs/protected-files.md must match both the protected files' bytes and the code's own identity lists."""

from pathlib import Path
import re
import unittest
from unittest.mock import patch

from src.pipeline import model_contract, preparation_contract, weekly_contract
from src.pipeline.run_contract import digest

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = ROOT / 'docs/protected-files.md'
ROW = re.compile(r'\| `(src/[^`]+)` \| ([a-z, ]+) \| [^|]+ \| `([0-9a-f]{64})` \|')
IDENTITIES = {'model': model_contract, 'weekly': weekly_contract, 'preparation': preparation_contract}


def documented():
    """{file: (identity names, SHA-256)} from the table in the document."""
    rows = [ROW.fullmatch(line) for line in DOCUMENT.read_text().splitlines() if line.startswith('| `src/')]
    if not all(rows):
        raise AssertionError('A protected-file row is malformed.')
    table = {r.group(1): (set(r.group(2).split(', ')), r.group(3)) for r in rows}
    if len(table) != len(rows):
        raise AssertionError('A protected file is listed twice.')
    return table


def files_hashed_by(module):
    """The project files whose bytes one implementation_hash() reads, taken from the running code."""
    read, original = set(), Path.read_bytes
    def record(path):
        read.add(path.resolve().relative_to(ROOT).as_posix())
        return original(path)
    with patch.object(Path, 'read_bytes', record):
        module.implementation_hash()
    return read


class ProtectedFileTests(unittest.TestCase):
    def test_no_listed_file_has_changed(self):
        table = documented()
        self.assertEqual(len(table), 20)
        for name, (_, sha256) in table.items():
            with self.subTest(file=name):
                self.assertEqual(digest((ROOT / name).read_bytes()), sha256,
                                 f'{name} is protected. See docs/protected-files.md before changing it.')

    def test_document_lists_exactly_the_files_each_identity_hashes(self):
        table = documented()
        for identity, module in IDENTITIES.items():
            with self.subTest(identity=identity):
                hashed = files_hashed_by(module)
                self.assertEqual(hashed - set(table), set(), 'An identity hashes a file the document does not list.')
                self.assertEqual({n for n, (names, _) in table.items() if identity in names}, hashed)

    def test_a_new_identity_list_must_be_reviewed_here(self):
        """Every module that hashes source files is either documented as protected or named as not protected."""
        found = {p.stem for p in (ROOT / 'src').rglob('*.py')
                 if re.search(r'^def (implementation_hash|source_hashes)\(', p.read_text(), re.MULTILINE)}
        self.assertEqual(found, {m.__name__.rsplit('.', 1)[1] for m in IDENTITIES.values()} | {'monitor_contract', 'insights_contract'})


if __name__ == '__main__':
    unittest.main()
