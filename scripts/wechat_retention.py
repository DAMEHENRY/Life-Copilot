"""Local, opt-in lifecycle for verified WeChat imports. Never delete managed assets."""
import hashlib
import json
import re
import stat
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import quote


def checksum(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def fingerprint(source):
    return hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def regular(path):
    return path.resolve() == path and stat.S_ISREG(path.lstat().st_mode)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def plan(root, receipt, entry, source, parse_zip):
    """Only receiver-owned ZIPs and verified extracted copies are eligible."""
    batch = receipt.parent
    raw = batch / entry['saved_file']
    require(regular(receipt) and re.fullmatch(r'\d{4}-\d\d-\d\d-\d{6}-[0-9a-f]{8}', batch.name)
            and re.fullmatch(r'[0-9]{2,}/[^/]+\.[zZ][iI][pP]', entry['saved_file'])
            and regular(raw), 'Unexpected receiver layout')
    key, parsed = parse_zip(raw, root, store_assets=False)
    parsed['archive'] = source['archive']  # identical re-shares have another batch path
    require(key == entry['sha256'] and parsed == source, 'Catalog differs from export')
    allowed = {source['text_sha256']}
    for a in parsed['attachments']:
        path = root / a['path']
        require(regular(path) and checksum(path) == a['sha256'], 'Attachment not safely stored')
        allowed.add(a['sha256'])
    extracted = raw.parent / 'extracted'
    copies = []
    if extracted.exists() or extracted.is_symlink():
        require(entry.get('extracted_folder') == str(extracted.relative_to(batch))
                and extracted.resolve() == extracted and extracted.is_dir(), 'Unexpected extraction path')
        for p in extracted.rglob('*'):
            require(not p.is_symlink(), 'Unexpected symlink')
            if not p.is_dir():
                require(regular(p) and checksum(p) in allowed, 'Unverified extra file')
                copies.append((p, p.stat()))
    return copies + [(raw, raw.stat())]


def consume(receipt, prepared, write):
    """Durable proof first. The receiver ZIP is always the last file removed."""
    proof = receipt.with_name('imported.json')
    require(not proof.is_symlink(), 'Unsafe proof path')
    marker = json.loads(proof.read_text()) if proof.exists() else {}
    for key, source, paths in prepared:
        marker[key] = fingerprint(source)
    write(proof, json.dumps(marker, sort_keys=True) + '\n')
    require(json.loads(proof.read_text()) == marker, 'Receipt write failed')
    for _, _, paths in prepared:
        for p, before in paths:
            now = p.stat()
            require(regular(p) and (before.st_ino, before.st_mtime_ns, before.st_size) ==
                    (now.st_ino, now.st_mtime_ns, now.st_size), 'Source changed')
            p.unlink()
        folder = paths[-1][0].parent
        extracted = folder / 'extracted'
        if extracted.is_dir() and not extracted.is_symlink():
            for p in sorted(extracted.rglob('*'), reverse=True):
                if p.is_dir() and not p.is_symlink():
                    p.rmdir()
            extracted.rmdir()
        if not any(folder.iterdir()):
            folder.rmdir()


def inventory(root, catalog):
    """Match formal resources by bytes, never by a similar-looking filename."""
    items = {}
    for source in catalog['exports'].values():
        for a in source['attachments']:
            row = items.setdefault(a['path'], dict(sha256=a['sha256'], names=set(), days=set(),
                                                    image=a['image'], matches=[]))
            row['names'].add(a['name'])
        for m in source['messages']:
            for a in m['attachments']:
                items[a['path']]['days'].add(m['at'][:10])
    by_size = defaultdict(dict)
    for rel, row in items.items():
        path = root / rel
        require(path.parent == root / 'journal/wechat/assets' and regular(path)
                and path.stem == row['sha256'], 'Missing or unsafe managed attachment')
        row['bytes'] = path.stat().st_size
        by_size[row['bytes']][row['sha256']] = row
    for tree in ('resources', 'quant'):
        for p in (root / tree).rglob('*'):
            if any(x.startswith('.') for x in p.relative_to(root).parts):
                continue
            try:
                s = p.lstat()
                if not stat.S_ISREG(s.st_mode) or s.st_size not in by_size or not s.st_blocks:
                    continue
                if getattr(s, 'st_flags', 0) & 0x40000000 or not regular(p):
                    continue
                row = by_size[s.st_size].get(checksum(p))
                if row:
                    row['matches'].append(p.relative_to(root).as_posix())
            except OSError:
                continue
    for rel, row in items.items():
        for k in ('days', 'names', 'matches'):
            row[k] = sorted(row[k])
        age = (date.today() - date.fromisoformat(row['days'][-1])).days if row['days'] else 0
        if row['image'] or re.search('证书|合同|证明|成果|证件|护照|certificate|contract', ' '.join(row['names']), re.I):
            row['policy'] = '长期保留'
        elif row['matches']:
            row['policy'] = '已归档，可转冷存储' if row['bytes'] >= 10_000_000 else '已归档'
        elif age >= 90:
            row['policy'] = '满 90 天待复核'
        else:
            row['policy'] = '保留观察'
    return items


def review(items):
    lines = ['# 微信附件复核', '', '自动生成。保留图片和重要资料。仅列出需复核的文件和已核对的资料库副本，不自动删除附件。', '']
    for group in ('满 90 天待复核', '已归档，可转冷存储', '已归档', '长期保留', '保留观察'):
        rows = [(rel, r) for rel, r in items.items() if r['policy'] == group]
        lines += [f'## {group}（{len(rows)}）', '']
        if group in ('长期保留', '保留观察'):
            continue
        for rel, r in sorted(rows, key=lambda x: (-x[1]['bytes'], x[0])):
            links = ['[附件](' + quote(rel.removeprefix('journal/wechat/')) + ')']
            for dt in r['days']:
                links.append(f'[{dt}]({dt[:4]}/{dt[5:7]}/{dt}-wechat.md)')
            links.extend('[正式资料](../../' + quote(p) + ')' for p in r['matches'])
            name = re.sub(r'[^\w. 一-龥-]', '_', r['names'][0])
            lines.append(f"- {name} · {r['bytes']/1e6:.2f} MB · " + ' · '.join(links))
        lines.append('')
    return '\n'.join(lines)
