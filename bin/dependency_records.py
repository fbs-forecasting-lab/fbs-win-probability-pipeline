"""Shared packager check: every dependency file that would be packaged must belong to an installed package.

pip lists each file it installs in the package's *.dist-info/RECORD. A file no RECORD lists (for example a
.DS_Store that Finder added) was put there by something else, so the packager stops instead of shipping it.
"""

import csv
from pathlib import Path

SHOWN = 10


def recorded_files(target):
    """Relative paths of every file listed by the installed packages directly under target."""
    names = set()
    for record in sorted(Path(target).glob('*.dist-info/RECORD')):
        with record.open(encoding='utf-8', newline='') as handle:
            names.update(row[0] for row in csv.reader(handle) if row)
    return names


def refuse_unrecorded_files(target, include):
    """Raise ValueError naming each file under target that include(name) would package but no RECORD lists.

    include is the packager's own rule, so files it already leaves out (bytecode, bundled tests, bin/) never fail.
    """
    target = Path(target)
    recorded = recorded_files(target)
    stray = [name for name in sorted(p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file())
             if include(name) and name not in recorded]
    if stray:
        more = f' and {len(stray) - SHOWN} more' if len(stray) > SHOWN else ''
        raise ValueError("Dependency folder has files that no installed package's RECORD lists: "
                         + ', '.join(stray[:SHOWN]) + more + '. Remove them or use a clean dependency folder.')
