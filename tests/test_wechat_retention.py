"""Synthetic receiver fixtures only."""
import hashlib
import json
from pathlib import Path
from datetime import date
import zipfile

from scripts import wechat_import as wi


def setup(root):
    w = root / 'journal/wechat'
    w.mkdir(parents=True)
    (w / 'retention.json').write_text('{"mode":"verified-catalog-v1"}')
    batch = root / 'journal/wechat-imports/2026-10-15-120000-abcdef12'
    folder = batch / '01'
    extracted = folder / 'extracted'
    extracted.mkdir(parents=True)
    z = folder / 'original.zip'
    files = {'Chat History.txt': '·A\n2020-01-01 01:02\n[File] lesson.zip\n[Photo] photo.jpg'.encode(),
             'lesson.zip': b'packed lesson', 'photo.jpg': b'photo'}
    with zipfile.ZipFile(z, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
            (extracted / name).write_bytes(data)
    entry = {'saved_file': '01/original.zip', 'extracted_folder': '01/extracted',
             'sha256': hashlib.sha256(z.read_bytes()).hexdigest()}
    (batch / 'receipt.json').write_text(json.dumps({'files': [entry]}))
    return z, extracted, w


def test_retention(tmp_path):
    z, extracted, w = setup(tmp_path)
    assert not wi.import_exports(tmp_path, dry_run=True)['warnings']
    assert z.exists() and extracted.exists() and not (w / 'catalog.json').exists()
    assert not wi.import_exports(tmp_path)['warnings']
    assert not extracted.exists() and not z.exists()
    assert next((w / 'assets').glob('*.zip')).read_bytes() == b'packed lesson'
    assert not wi.import_exports(tmp_path)['written']
    md = wi.daily_path(tmp_path, date(2020, 1, 1))
    assert 'receipt.json' in md.read_text() and 'original.zip' not in md.read_text()
    assert 'lesson.zip' in (w / 'attachment-review.md').read_text()
    assert 'photo.jpg' not in (w / 'attachment-review.md').read_text()
    (tmp_path / 'resources').mkdir()
    (tmp_path / 'resources/class.zip').write_bytes(b'packed lesson')
    wi.import_exports(tmp_path)
    assert 'resources/class.zip' in md.read_text()
    (tmp_path / 'resources/class.zip').write_bytes(b'changed')
    wi.import_exports(tmp_path)
    assert 'resources/class.zip' not in md.read_text()
    (w / 'catalog.json').write_text('{"exports":{}}')
    assert wi.import_exports(tmp_path)['warnings']
    assert 'lesson.zip' in md.read_text()


def test_unverified_data_kept(tmp_path):
    z, extracted, w = setup(tmp_path)
    (extracted / 'user.txt').write_text('must survive')
    assert wi.import_exports(tmp_path)['warnings']
    assert z.exists() and (extracted / 'user.txt').exists()


def test_preexisting_bad_asset(tmp_path):
    z, extracted, w = setup(tmp_path)
    (w / 'assets').mkdir()
    bad = w / 'assets' / (hashlib.sha256(b'photo').hexdigest() + '.jpg')
    bad.write_bytes(b'bad')
    assert wi.import_exports(tmp_path)['warnings']
    assert z.exists() and extracted.exists() and bad.read_bytes() == b'bad'


def test_symlink_blocked(tmp_path):
    z, extracted, w = setup(tmp_path)
    (extracted / 'link').symlink_to(z)
    assert wi.import_exports(tmp_path)['warnings']
    assert z.exists() and extracted.exists()


def test_disable_retention_keeps_old_proof_and_new_sources(tmp_path):
    z, extracted, w = setup(tmp_path)
    assert not wi.import_exports(tmp_path)['warnings']
    (w / 'retention.json').unlink()
    assert not wi.import_exports(tmp_path)['warnings']
    assert 'receipt.json' in wi.daily_path(tmp_path, date(2020, 1, 1)).read_text()


def test_missing_attachment_does_not_drop_history(tmp_path):
    z, extracted, w = setup(tmp_path)
    assert not wi.import_exports(tmp_path)['warnings']
    next((w / 'assets').glob('*.jpg')).unlink()
    assert wi.import_exports(tmp_path)['warnings']
    assert 'photo.jpg' in wi.daily_path(tmp_path, date(2020, 1, 1)).read_text()
