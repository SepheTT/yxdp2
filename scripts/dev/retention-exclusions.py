#!/usr/bin/env python3
"""One-time local report scan; emit ids only, never report text or database writes.

Use --non-report-manifest only for files independently confirmed not to be reports:
[{"path": "/absolute/path", "sha256": "content hash"}]. Changed files fail closed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

UUID = re.compile(r'(?<![0-9a-zA-Z])(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{32})(?![0-9a-zA-Z])')
SUFFIXES = {'.md','.txt','.json','.jsonl','.csv','.tsv','.html','.htm','.log','.out','.err','.ndjson','.yaml','.yml',''}
OFFICE = {'.docx','.xlsx','.pptx','.odt','.ods','.odp'}


def report_text(path):
    with path.open('rb') as stream:
        header = stream.read(8)
    if path.suffix.lower() == '.pdf' or header.startswith(b'%PDF-'):
        parts = []
        for command in (['pdftotext','-layout',str(path),'-'], ['pdfinfo','-url',str(path)]):
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', errors='strict', check=True, timeout=60)
            parts.append(result.stdout)
        if not parts[0].strip():
            raise ValueError('report_has_no_extractable_text')
        yield from parts
    elif path.suffix.lower() in OFFICE or header.startswith(b'PK\x03\x04'):
        extracted = False
        with ZipFile(path) as archive:
            for entry in archive.infolist():
                if not entry.filename.lower().endswith(('.xml','.rels')):
                    continue
                tree = ET.fromstring(archive.read(entry))
                for node in tree.iter():
                    # Attributes include hyperlink targets, even when the label
                    # is just "view run". Text groups preserve rich-text ids.
                    yield from (unquote(v) for v in node.attrib.values())
                    if node.text:
                        yield node.text
                        extracted = extracted or bool(node.text.strip())
                    if node.tag.rsplit('}',1)[-1] in ('p','si','c','text-box'):
                        yield ''.join(node.itertext())
                extracted = extracted or bool(tree.attrib)
        if not extracted:
            raise ValueError('report_has_no_extractable_text')
    else:
        # Extensionless logs may be plain text or binary. ASCII identifiers in
        # non-document binaries are still conservatively protected.
        with path.open('r',encoding='utf-8',errors='strict' if path.suffix else 'replace') as stream:
            yield from stream


def generate(roots, known_ids=None, skip_paths=(), non_reports=()):
    ids=set(); files=0; failures=[]; excluded=[]
    skip = {Path(p).resolve() for p in skip_paths}
    manifest = {Path(v['path']).resolve(): v['sha256'] for v in non_reports}
    known = set(known_ids) if known_ids else None
    unusual = [v for v in (known or ()) if not UUID.fullmatch(v)]
    extra = (re.compile(r'(?<![0-9a-zA-Z])(?:' + '|'.join(re.escape(v) for v in sorted(unusual, key=len, reverse=True)) + r')(?![0-9a-zA-Z])')
        if unusual else None)
    visited = set()
    for root in roots:
        for path in sorted(Path(root).rglob('*')):
            resolved = path.resolve()
            if not path.is_file() or path.is_symlink() or resolved in skip or resolved in visited:
                continue
            visited.add(resolved)
            try:
                if resolved in manifest:
                    with path.open('rb') as stream:
                        digest = hashlib.sha256()
                        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                            digest.update(chunk)
                        hashed = digest.hexdigest()
                    if hashed != manifest[resolved]:
                        raise ValueError('non_report_manifest_content_changed')
                    excluded.append({'path':str(path),'sha256':hashed})
                    continue
                if path.suffix.lower() not in SUFFIXES | OFFICE | {'.pdf'}:
                    continue
                for text in report_text(path):
                    text = unquote(text)
                    matches = set(UUID.findall(text))
                    ids.update(matches & known if known is not None else matches)
                    if extra:
                        ids.update(extra.findall(text))
                files+=1
            except Exception as exc:  # Extraction failures never silently omit a report.
                failures.append({'path':str(path),'error':type(exc).__name__})
    return dict(exclude_run_ids=sorted(ids), scanned_files=files, non_reports=excluded, failures=failures)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',action='append',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--known-run-ids', help='Actual ids exported read-only, one per line; supports non-UUID ids')
    parser.add_argument('--non-report-manifest')
    args=parser.parse_args()
    # Invalidate a previous command-owned output before any fallible scan or
    # manifest/receipt work. Only a wholly successful scan publishes a new one.
    Path(args.output).unlink(missing_ok=True)
    if any(not Path(root).is_dir() for root in args.root):
        parser.error('each root must be an existing directory')
    known_ids = Path(args.known_run_ids).read_text().splitlines() if args.known_run_ids else None
    manifest = json.loads(Path(args.non_report_manifest).read_text()) if args.non_report_manifest else []
    receipt = str(args.output) + '.scan.json'
    skip = [args.output, receipt, *([args.known_run_ids] if args.known_run_ids else []),
            *([args.non_report_manifest] if args.non_report_manifest else [])]
    result=generate(args.root, known_ids, skip, manifest)
    # A failed scan leaves only a non-authoritative receipt. Never leave a stale
    # output looking ready for a first cleanup. Output is owned by this command.
    Path(receipt).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if result['failures']:
        Path(args.output).unlink(missing_ok=True)
        parser.error('report scan incomplete; failures='+str(len(result['failures']))+'; inspect local scan receipt')
    payload=json.dumps(result,ensure_ascii=False,indent=2)+'\n'
    temporary=Path(str(args.output)+'.tmp')
    temporary.write_text(payload,encoding='utf-8'); temporary.replace(args.output)
    print(json.dumps({'scanned_files':result['scanned_files'],'non_reports':len(result['non_reports']),
        'excluded_ids':len(result['exclude_run_ids']),'sha256':hashlib.sha256(payload.encode()).hexdigest()}))


if __name__=='__main__': main()
