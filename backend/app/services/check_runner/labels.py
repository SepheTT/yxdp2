"""Read-only queries for a verified standalone package."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import RLock


_packages = {}
_load_lock = RLock()


class Package:
    def __init__(self, conn, manifest):
        self.conn = conn
        self.version = manifest['package_version']
        source = manifest['source']
        self.source_label = ' · '.join(filter(None, [source.get('database'), *source['websites'],
                                                    manifest['data_license'], self.version]))
        self._cache_key = None

    def close(self):
        with _load_lock:
            if _packages.get(self._cache_key) is self:
                del _packages[self._cache_key]
            self.conn.close()

    def by_approval(self, approval_number) -> list[dict]:
        """Return candidates only; matching and selection belong to the caller."""
        number = re.sub(r'\s+', '', approval_number).upper()
        number = re.sub(r'^(国药准字|进口药品注册证号|医药产品注册证号|分装批准文号)[:：]?', '', number)
        rows = self.conn.execute('SELECT DISTINCT l.* FROM labels l JOIN approvals a '
                                 'ON a.label_id=l.label_id WHERE a.approval_number=? ORDER BY l.label_id',
                                 (number,))
        return [dict(row) for row in rows]

    def by_name(self, name) -> list[dict]:
        return [dict(row) for row in self.conn.execute(
            'SELECT * FROM labels WHERE generic_name=? ORDER BY label_id', (name,))]

    def section(self, label_id, section) -> list[dict] | str | None:
        """Return ordered items (decoded tables), or the full section text, or None."""
        rows = self.conn.execute('SELECT item_no,content,table_json FROM items '
                                 'WHERE label_id=? AND section=? ORDER BY item_no', (label_id, section))
        items = [dict(row) for row in rows]
        if items:
            for item in items:
                if item['table_json'] is not None:
                    item['table_json'] = json.loads(item['table_json'])
            return items
        row = self.conn.execute('SELECT text FROM sections WHERE label_id=? AND section=?',
                                (label_id, section)).fetchone()
        return row[0] if row is not None else None


def load(path=None) -> Package | None:
    path = path if path is not None else os.environ.get('CHECK_RUNNER_LABEL_PACKAGE')
    if not path:
        return None
    path = Path(path).resolve()
    with _load_lock:
        manifest = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
        cache_key = (path, manifest.get('sqlite_sha256'))
        if cache_key in _packages:
            return _packages[cache_key]
        digest = hashlib.sha256()
        try:
            with (path / 'labels.sqlite').open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
        except FileNotFoundError as exc:
            raise ValueError('label_package_hash_mismatch') from exc
        if digest.hexdigest() != manifest.get('sqlite_sha256'):
            raise ValueError('label_package_hash_mismatch')
        conn = sqlite3.connect((path / 'labels.sqlite').as_uri() + '?mode=ro',
                               uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            package = Package(conn, manifest)
        except Exception:
            conn.close()
            raise
        package._cache_key = cache_key
        _packages[cache_key] = package
        return package
