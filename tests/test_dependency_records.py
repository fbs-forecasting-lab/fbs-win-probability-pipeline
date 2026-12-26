"""Packagers stop on a dependency file that no installed package lists; clean folders package as before.

Dependency folders are small synthetic copies built from the pinned requirements. pip never runs.
"""

import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ELF = b'\x7fELF\x02\x01' + bytes(12) + b'\x3e\x00'  # the header fields the modeling packager checks
STRAYS = ('.DS_Store', 'numpy/.DS_Store', 'numpy/extra.py', 'numpy/licenses/note.txt')


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'bin' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def install(target, requirements):
    """Create one small package per pin, each with a RECORD, plus files that the packagers leave out."""
    for line in requirements.read_text().splitlines():
        name, version = line.split('==')
        info, module = f'{name}-{version}.dist-info', name.replace('-', '_')
        files = {f'{info}/METADATA': f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n'.encode(),
                 f'{module}/__init__.py': b'', f'{module}/native.so': ELF, f'{module}/tests/test_bundled.py': b'pass\n',
                 f'{module}/a, b.txt': b'quoted in RECORD'}
        listed = [*files, f'{info}/RECORD', f'../../bin/{name}']
        files[f'{info}/RECORD'] = ''.join(f'"{n}",,\n' for n in listed).encode()
        # What pip and Python add without a matching RECORD line.
        files |= {f'bin/{name}': b'#!/bin/sh\n', f'{module}/__pycache__/x.cpython-314.pyc': b'x'}
        for relative, content in files.items():
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)


class DependencyRecordTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ('src', 'infra'):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns('__pycache__'))
        (self.root / 'data/processed').mkdir(parents=True)
        self.enterContext(patch('builtins.print'))

    def add(self, target, name):
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')

    def modeling(self, module, output, strays=()):
        """Build from a reused dependency folder, as --dependencies-dir does."""
        target = self.root / f'dependencies-{output}'
        install(target, self.root / 'infra/cloud-modeling-requirements.txt')
        for name in strays:
            self.add(target, name)
        with patch.object(module, 'ROOT', self.root):
            return target, module.build(self.root / 'data/processed' / output, target)

    def ingestion(self, module, output, strays=(), **kwargs):
        """Build with pip replaced by the synthetic install."""
        found = []
        def pip(command, check):
            found.append(Path(command[command.index('--target') + 1]))
            install(found[0], self.root / 'infra/cloud-ingestion-requirements.txt')
            for name in strays:
                self.add(found[0], name)
        with patch.object(module, 'ROOT', self.root), patch.object(module.subprocess, 'run', side_effect=pip):
            return found[0] if found else None, module.build(self.root / 'data/processed' / output, **kwargs)

    def contents(self, archive):
        with zipfile.ZipFile(archive) as opened:
            return {i.filename: opened.read(i) for i in opened.infolist()}

    def test_modeling_build_names_the_stray_file_and_writes_no_zip(self):
        module = load('package_cloud_modeling')
        for number, stray in enumerate(STRAYS):
            with self.subTest(stray=stray), self.assertRaisesRegex(ValueError, 'RECORD lists: ' + stray.replace('.', r'\.')):
                self.modeling(module, f'stray-{number}', [stray])
            self.assertEqual(list((self.root / f'data/processed/stray-{number}').iterdir()), [])

    def test_ingestion_build_names_the_stray_file_and_writes_no_zip(self):
        module = load('package_cloud_ingestion')
        for number, stray in enumerate(('.DS_Store', 'requests/.DS_Store', 'requests/tests/extra.py')):
            with self.subTest(stray=stray), self.assertRaisesRegex(ValueError, 'RECORD lists: ' + stray.replace('.', r'\.')):
                self.ingestion(module, f'stray-{number}', [stray])
            self.assertEqual(list((self.root / f'data/processed/stray-{number}').glob('*.zip')), [])

    def test_files_the_packager_leaves_out_do_not_fail(self):
        ignored = ['bin/.DS_Store', 'numpy/__pycache__/y.pyc', 'numpy/old.pyc', 'numpy/tests/.DS_Store', 'numpy/test/extra.py']
        _, archive = self.modeling(load('package_cloud_modeling'), 'ignored', ignored)
        self.assertFalse(set(ignored) & set(self.contents(archive)))

    def test_clean_modeling_folder_packages_exactly_the_same_files(self):
        module = load('package_cloud_modeling')
        target, archive = self.modeling(module, 'clean')
        expected = {n: (ROOT / n).read_bytes() for n in module.SOURCE_FILES}
        for path in target.rglob('*'):
            name = path.relative_to(target).as_posix()
            if path.is_file() and not name.startswith('bin/') and not {'tests', '__pycache__'} & set(path.parts):
                expected[name] = path.read_bytes()
        self.assertEqual(self.contents(archive), expected)

    def test_clean_ingestion_folder_packages_exactly_the_same_files(self):
        module, preparation = load('package_cloud_ingestion'), load('package_cloud_preparation')
        cases = ((module, 'capture', module.CAPTURE_FILES, {}),
                 (preparation.packaging, 'preparation', preparation.SOURCE_FILES,
                  {'source_files': preparation.SOURCE_FILES, 'template_validator': lambda: None, 'archive_name': 'p.zip'}))
        for packager, output, sources, kwargs in cases:
            with self.subTest(output=output):
                target, archive = self.ingestion(packager, output, **kwargs)
                target = self.root / 'data/processed' / output / 'dependencies'
                expected = {n: (ROOT / n).read_bytes() for n in sources}
                for path in target.rglob('*'):
                    name = path.relative_to(target).as_posix()
                    if path.is_file() and not name.startswith('bin/') and '__pycache__' not in name:
                        expected[name] = path.read_bytes()
                self.assertEqual(self.contents(archive), expected)
        # The new entry module is in the ingestion ZIP only.
        self.assertIn('src/pipeline/retrying_ingestion.py', module.CAPTURE_FILES)
        self.assertNotIn('src/pipeline/retrying_ingestion.py', preparation.SOURCE_FILES)

    def test_every_packager_with_a_dependency_folder_uses_the_shared_check(self):
        with_folder = set()
        for path in sorted((ROOT / 'bin').glob('package_*.py')):
            text = path.read_text()
            if "'dependencies'" in text or '"dependencies"' in text:
                with_folder.add(path.name)
                self.assertEqual(text.count('dependency_records.refuse_unrecorded_files('), 1, path.name)
        self.assertEqual(with_folder, {'package_cloud_ingestion.py', 'package_cloud_modeling.py'})
        # The others reuse one of those two build functions instead of their own.
        weekly, monitoring, stakeholder = (load(f'package_cloud_{n}') for n in ('weekly', 'monitoring', 'stakeholder'))
        for used in (weekly.packaging, monitoring.weekly.packaging, stakeholder.monitor.weekly.packaging):
            self.assertEqual(Path(used.build.__code__.co_filename).name, 'package_cloud_modeling.py')
        used = load('package_cloud_preparation').packaging
        self.assertEqual(Path(used.build.__code__.co_filename).name, 'package_cloud_ingestion.py')

    def test_a_long_list_is_shortened(self):
        helper = load('dependency_records')
        target = self.root / 'many'
        for number in range(12):
            self.add(target, f'x{number:02}')
        with self.assertRaisesRegex(ValueError, r'x09 and 2 more\. Remove them'):
            helper.refuse_unrecorded_files(target, lambda name: True)


if __name__ == '__main__':
    unittest.main()
