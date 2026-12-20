"""Restore one verified Takeout file using private, machine-local SSH settings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


CONFIG = Path.home() / '.config/life-copilot/gemini-restore.json'
# Only this fixed command goes through the remote shell. Both paths travel on stdin.
REMOTE = ("python3 -c 'import json,sys,zipfile; "
          "archive,name=json.load(sys.stdin.buffer); "
          "sys.stdout.buffer.write(zipfile.ZipFile(archive).read(name))'")


def restore(name, directory, *, host, archive):
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', host):
        raise ValueError('Expected an SSH host alias')
    if not Path(archive).is_absolute():
        raise ValueError('Expected an absolute remote ZIP path')
    index = json.loads((directory / 'archive-index.json').read_text())
    if not name or name in ('.', '..', 'archive-index.json') or Path(name).name != name or name not in index['files']:
        raise ValueError('Choose one exact filename from archive-index.json')
    size, digest = index['files'][name]
    # MyActivity.html is the redirect used by legacy trace links.
    dest = directory / ('MyActivity.original.html' if name == 'MyActivity.html' else name)
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    with tempfile.NamedTemporaryFile(dir=directory) as out:
        subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', host, REMOTE],
                       input=json.dumps([archive, name]).encode(), stdout=out, check=True)
        out.seek(0)
        checksum = hashlib.sha256()
        for block in iter(lambda: out.read(1024 * 1024), b''):
            checksum.update(block)
        if out.tell() != size or checksum.hexdigest() != digest:
            raise ValueError('Invalid payload')
        os.link(out.name, dest)
    return dest


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    name = cli.parse_args().filename
    if not CONFIG.is_file():
        cli.error(f'Missing private restore settings in {CONFIG}. See AGENTS.md.')
    settings = json.loads(CONFIG.read_text())
    root = Path(__file__).resolve().parents[1] / 'journal/ai-conversations'
    folder = settings['directory']
    if not folder or folder in ('.', '..') or Path(folder).name != folder or (root / folder).is_symlink():
        cli.error('Expected one local import folder name')
    print(restore(name, root / folder, host=settings['host'], archive=settings['archive']))
