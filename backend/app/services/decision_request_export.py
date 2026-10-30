"""Pure, explicit allowlist projection. Never receives a draft, assist or run."""
import hashlib
import io
import json
import zipfile


def project_files(*, requirement, author_notes, item_names):
    return [dict(name='requirements.txt', content=requirement),
            dict(name='author-notes.txt', content=author_notes),
            dict(name='standard-items.txt', content='\n'.join(item_names))]


def archive(*, revision, files, standards):
    # No binary attachments, paths, recursive metadata, or run data are accepted.
    allowed = {'requirements.txt', 'author-notes.txt', 'standard-items.txt'}
    if len({f['name'] for f in files}) != len(files) or any(f['name'] not in allowed for f in files):
        raise ValueError('申请文件列表不正确')
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr('request.json', json.dumps(dict(schema_version='rule_request/v1',
            draft_revision=revision), ensure_ascii=False, indent=2).encode('utf-8'))
        for f in files:
            bundle.writestr(f['name'], f['content'].encode('utf-8'))
        if standards:
            # Titles/hashes/provenance only. Unknown/private originals never leave storage.
            bundle.writestr('authorized-standards.json', json.dumps([
                {k: s[k] for k in ('title', 'sha256', 'public_source')} for s in standards
            ], ensure_ascii=False, indent=2).encode('utf-8'))
    return output.getvalue()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()
