"""Public BIN fixtures: no patient, business knowledge, or model material."""
import base64
import random
import string
from io import BytesIO
from pathlib import Path


def binary_bundle_fixture(protocol='code_block_v1'):
    from docx import Document
    from openpyxl import Workbook
    import fitz
    book = Workbook(); book.active.append(['fixture', 1])
    xlsx = BytesIO(); book.save(xlsx)
    doc = Document(); doc.add_paragraph('Public fixture')
    docx = BytesIO(); doc.save(docx)
    pdf = fitz.open(); pdf.new_page().insert_text((20, 20), 'Public fixture')
    pdf_bytes = pdf.tobytes(); pdf.close()
    return {
        'SKILL.md': ('---\nname: binary fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\nexecution_protocol: '+protocol+'\n---\n\nOriginal paragraph.\n').encode(),
        'README.md': b'Public guide\r\n', 'references/guide.md': b'Public reference guide\n',
        'assets/templates/a.xlsx': xlsx.getvalue(), 'assets/templates/b.docx': docx.getvalue(),
        'references/c.pdf': pdf_bytes,
        'images/d.png': base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='),
        'references/large.txt': ''.join(random.Random(20261011).choices(string.ascii_letters + string.digits + '\n', k=300000)).encode('utf-8'),
        'references/gb.txt': '中文'.encode('gb18030'),
    }


def write_bundle(root, files):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for path, data in files.items():
        target = root / path; target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(data)
