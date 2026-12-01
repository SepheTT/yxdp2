"""Create a fresh Word package from the allowed formatting parts of a template."""
from hashlib import sha256
from io import BytesIO
from itertools import accumulate
from pathlib import PurePosixPath
import re
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.image.exceptions import InvalidImageStreamError, UnexpectedEndOfFileError, UnrecognizedImageError
from docx.oxml.ns import qn
from lxml import etree

from app.services.compatibility_scanner import MAX_SINGLE_FILE_BYTES, MAX_BUNDLE_TOTAL_BYTES

WORD_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
OFFICE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.'
RELATIONSHIPS = 'http://schemas.openxmlformats.org/package/2006/relationships'
RELATIONSHIP_ATTR = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
PAGE_PROPERTIES = ('pgSz', 'pgMar', 'pgBorders', 'cols', 'docGrid', 'titlePg', 'pgNumType',
                   'type', 'lnNumType', 'vAlign', 'textDirection')
IMAGES = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tif', '.tiff'}
FORBIDDEN = {'object', 'OLEObject', 'control', 'altChunk', 'subDoc', 'commentRangeStart', 'commentRangeEnd',
             'commentReference', 'customXml', 'sdt', 'del', 'delText', 'delInstrText', 'moveFrom',
             'moveFromRangeStart', 'moveFromRangeEnd', 'moveToRangeStart', 'moveToRangeEnd',
             'pPrChange', 'rPrChange', 'sectPrChange',
             'tblPrChange', 'tblGridChange', 'trPrChange', 'tcPrChange', 'tblPrExChange',
             'pict', 'hyperlink', 'footnoteReference', 'endnoteReference', 'bookmarkStart', 'bookmarkEnd'}
FINAL_REVISIONS = {qn('w:ins'), qn('w:moveTo')}
WORD_NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}


class WordTemplateError(ValueError):
    pass


def _xml(data):
    if re.search(br'<!\s*(?:DOCTYPE|ENTITY)', data, re.I):
        raise WordTemplateError('Word 模板包含不支持的内容。')
    return etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True,
                                                       remove_comments=True, remove_pis=True))


def _parts(data):
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        paths = [info.filename for info in entries]
        if (len(entries) > 2500 or len(set(paths)) != len(paths)
                or sum(info.file_size for info in entries) > MAX_BUNDLE_TOTAL_BYTES
                or any(info.file_size > MAX_SINGLE_FILE_BYTES for info in entries)):
            raise WordTemplateError('Word 模板超过大小限制。')
        for path in paths:
            if (path.startswith('/') or '\\' in path or '..' in PurePosixPath(path).parts
                    or 'vbaproject' in path.lower()):
                raise WordTemplateError('Word 模板包含不支持的内容。')
        return {path: archive.read(path) for path in paths if not path.endswith('/')}


def _clean(element):
    for child in list(element):
        # A move range or paragraph-mark revision need not move the surrounding runs.
        if (etree.QName(child).localname in FORBIDDEN
            or (child.tag == qn('w:tr') and child.find('w:trPr/w:del', WORD_NS) is not None)
            or (child.tag == qn('w:tc') and child.find('w:tcPr/w:cellDel', WORD_NS) is not None)):
            element.remove(child)
        else:
            _clean(child)
            if child.tag in FINAL_REVISIONS:
                for accepted in list(child):
                    child.addprevious(accepted)
                element.remove(child)


def _enabled(flag):
    return flag is not None and flag.get(qn('w:val'), 'true').lower() not in ('0', 'false', 'off')


def _visible_header_footer(content, styles):
    _clean(content)
    styles_by_id = {style.get(qn('w:styleId')): style for style in styles.findall(qn('w:style'))}
    defaults = {style.get(qn('w:type')): key for key, style in styles_by_id.items()
                if style.get(qn('w:default')) in ('1', 'true', 'on')}

    def style_properties(style_id):
        seen = set()
        chain = []
        while style_id in styles_by_id and style_id not in seen:
            seen.add(style_id)
            style = styles_by_id[style_id]
            chain.append(style.find(qn('w:rPr')))
            base = style.find(qn('w:basedOn'))
            style_id = base.get(qn('w:val')) if base is not None else None
        return [properties for properties in reversed(chain) if properties is not None]

    default_run = styles.find('w:docDefaults/w:rPrDefault/w:rPr', WORD_NS)
    for run in list(content.iter(qn('w:r'))):
        table = next(run.iterancestors(qn('w:tbl')), None)
        tstyle = table.find('w:tblPr/w:tblStyle', WORD_NS) if table is not None else None
        table_id = tstyle.get(qn('w:val')) if tstyle is not None else defaults.get('table')
        table_properties = style_properties(table_id) if table is not None else []
        paragraph = next(run.iterancestors(qn('w:p')), None)
        pstyle = paragraph.find('w:pPr/w:pStyle', WORD_NS) if paragraph is not None else None
        rstyle = run.find('w:rPr/w:rStyle', WORD_NS)
        paragraph_id = pstyle.get(qn('w:val')) if pstyle is not None else defaults.get('paragraph')
        style_id = rstyle.get(qn('w:val')) if rstyle is not None else defaults.get('character')
        inherited = table_properties + style_properties(paragraph_id) + style_properties(style_id)
        layers = ([default_run] if default_run is not None else []) + inherited
        hidden = _enabled(default_run.find(qn('w:vanish'))) if default_run is not None else False
        # A true style setting toggles vanish. Direct formatting sets its final value.
        for properties in inherited:
            hidden ^= _enabled(properties.find(qn('w:vanish')))
        direct = run.find('w:rPr/w:vanish', WORD_NS)
        if direct is not None:
            hidden = _enabled(direct)
        web_hidden = run.find('w:rPr/w:webHidden', WORD_NS)
        if web_hidden is None:
            web_hidden = next((flag for properties in reversed(layers)
                               if (flag := properties.find(qn('w:webHidden'))) is not None), None)
        if hidden or _enabled(web_hidden):
            run.getparent().remove(run)


def _strip_relationships(element):
    for node in element.iter():
        for name in list(node.attrib):
            if name.startswith(RELATIONSHIP_ATTR):
                del node.attrib[name]


def _rels(parts, path):
    name = PurePosixPath(path)
    rel_path = str(name.parent / '_rels' / (name.name + '.rels'))
    if rel_path not in parts:
        return {}
    return {rel.get('Id'): rel for rel in _xml(parts[rel_path])}


def _target(part, relation, kind):
    if relation is None or not (relation.get('Type') or '').endswith('/' + kind):
        return None
    target = relation.get('Target', '')
    if '..' in PurePosixPath(target).parts or '\\' in target:
        return None
    return target.lstrip('/') if target.startswith('/') else str(PurePosixPath(part).parent / target)


def _header_footer(parts, reference, relations, group):
    path = _target('word/document.xml', relations.get(reference.get(qn('r:id'))), group)
    if path not in parts:
        raise WordTemplateError('Word 模板的页眉或页脚无法读取。')
    content = _xml(parts[path])
    images = _rels(parts, path)
    part = reference.get(qn('w:type'), 'default')
    return content, path, images, part


def _copy_header_footer(parts, content, path, images, destination):
    for paragraph in list(destination._element):
        destination._element.remove(paragraph)
    fields = list(content.iter(qn('w:instrText')))
    for field in fields:
        # Only page numbering fields survive. Cached results of other fields are ordinary text.
        if not re.fullmatch(r'\s*(PAGE|NUMPAGES)\s*', field.text or '', re.I):
            field.text = ''
    for field in list(content.iter(qn('w:fldSimple'))):
        if not re.fullmatch(r'\s*(PAGE|NUMPAGES)\s*', field.get(qn('w:instr'), ''), re.I):
            field.getparent().remove(field)
    for node in content.iter():
        attributes = {key: value for key, value in node.attrib.items() if key.startswith(RELATIONSHIP_ATTR)}
        for name, rel_id in attributes.items():
            del node.attrib[name]
            if node.tag == qn('a:blip') and name == qn('r:embed'):
                image = _target(path, images.get(rel_id), 'image')
                if image in parts and PurePosixPath(image).suffix.lower() in IMAGES:
                    new_id, _ = destination.part.get_or_add_image(BytesIO(parts[image]))
                    node.set(name, new_id)
    for child in list(content):
        if child.tag in {qn('w:p'), qn('w:tbl')}:
            destination._element.append(child)
    if not len(destination._element):
        destination.add_paragraph()


def sanitize_template(data, filename):
    extension = PurePosixPath(filename).suffix.lower()
    if extension not in {'.docx', '.dotx'}:
        raise WordTemplateError('请选择 .docx 或 .dotx 格式的 Word 模板。')
    if len(data) > MAX_SINGLE_FILE_BYTES:
        raise WordTemplateError('Word 模板超过大小限制。')
    try:
        parts = _parts(data)
        types = _xml(parts['[Content_Types].xml'])
        main_type = OFFICE + ('template' if extension == '.dotx' else 'document') + '.main+xml'
        if (not any(part.get('PartName') == '/word/document.xml' and part.get('ContentType') == main_type for part in types)
                or any('macroenabled' in part.get('ContentType', '').lower()
                       or 'vbaproject' in part.get('ContentType', '').lower() for part in types)):
            raise WordTemplateError('Word 模板格式不受支持。')
        for name, payload in parts.items():
            if name.endswith('.rels') and any(rel.get('TargetMode', '').lower() == 'external'
                                              for rel in _xml(payload)):
                raise WordTemplateError('Word 模板包含外部链接。')
        fresh = Document()
        if payload := parts.get('word/styles.xml'):
            styles = _xml(payload)
            if styles.tag != qn('w:styles'):
                raise WordTemplateError('Word 模板的样式无法读取。')
            _clean(styles)
            _strip_relationships(styles)
            target = fresh.styles.element
            for style in list(target):
                target.remove(style)
            for style in list(styles):
                if style.tag in {qn('w:docDefaults'), qn('w:latentStyles'), qn('w:style')}:
                    target.append(style)
        body = _xml(parts['word/document.xml']).find(qn('w:body'))
        source = body.find(qn('w:sectPr')) if body is not None else None
        if source is not None:
            _clean(source)
            section = fresh.sections[0]
            target = section._sectPr
            for child in list(target):
                target.remove(child)
            for child in list(source):
                if child.tag in {qn('w:' + prop) for prop in PAGE_PROPERTIES}:
                    _strip_relationships(child)
                    target.append(child)
            relations = _rels(parts, 'word/document.xml')
            for group in ('header', 'footer'):
                for ref in source.findall(qn('w:' + group + 'Reference')):
                    content, path, images, kind = _header_footer(parts, ref, relations, group)
                    prefix = {'default': '', 'first': 'first_page_', 'even': 'even_page_'}.get(kind)
                    if prefix is None:
                        continue
                    if kind == 'even':
                        fresh.settings.odd_and_even_pages_header_footer = True
                    destination = getattr(section, prefix + group)
                    destination.is_linked_to_previous = False
                    _visible_header_footer(content, fresh.styles.element)
                    _copy_header_footer(parts, content, path, images, destination)
        output = BytesIO()
        fresh.save(output)
    except WordTemplateError:
        raise
    except (BadZipFile, etree.XMLSyntaxError, KeyError, TypeError, ValueError, RecursionError, OSError,
            InvalidImageStreamError, UnexpectedEndOfFileError, UnrecognizedImageError) as exc:
        raise WordTemplateError('Word 模板无法读取。') from exc
    result = output.getvalue()
    if len(result) > MAX_SINGLE_FILE_BYTES:
        raise WordTemplateError('Word 模板超过大小限制。')
    return result


def _word_text(value):
    return ''.join(ch for ch in str(value) if ch in '\t\n\r' or
                   0x20 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD or ord(ch) >= 0x10000)


def _style(document, name, kind):
    return name if any(style.name == name and style.type == kind for style in document.styles) else None


def _fill_placeholders(element, values):
    for paragraph in element.iter(qn('w:p')):
        nodes = [node for node in paragraph.iter(qn('w:t')) if node.text]
        text = ''.join(node.text for node in nodes)
        ends = list(accumulate(len(node.text) for node in nodes))
        for match in reversed(list(re.finditer(r'\{\{(技能名|生成日期|批次编号)\}\}', text))):
            replacement = _word_text(values[match[1]])
            for node, start, end in zip(nodes, [0, *ends], ends):
                if end <= match.start() or start >= match.end():
                    continue
                prefix = node.text[:max(0, match.start() - start)]
                suffix = node.text[max(0, match.end() - start):]
                node.text = prefix + (replacement if start <= match.start() else '') + suffix
                if node.text[:1].isspace() or node.text[-1:].isspace():
                    node.set(qn('xml:space'), 'preserve')


def render_word(view, *, template=None, skill_name='', generated_date='', batch_id='', title=None):
    document = Document(BytesIO(template)) if template else Document()
    heading = _style(document, 'Heading 1', WD_STYLE_TYPE.PARAGRAPH)
    body = _style(document, 'Normal', WD_STYLE_TYPE.PARAGRAPH)
    table_style = _style(document, 'Table Grid', WD_STYLE_TYPE.TABLE) or _style(document, 'Normal Table', WD_STYLE_TYPE.TABLE)
    if template:
        for rel in document.part.rels.values():
            if rel.reltype.endswith(('/header', '/footer')):
                content = rel.target_part.element
                _visible_header_footer(content, document.styles.element)
                _fill_placeholders(content, {'技能名': skill_name, '生成日期': generated_date, '批次编号': batch_id})
    if title:
        document.add_heading(title, 0)
    if view.get('note'):
        document.add_paragraph(_word_text(view['note']), style=body)
    for block in view['blocks']:
        document.add_paragraph(_word_text(block['title']), style=heading)
        if block.get('text'):
            document.add_paragraph(_word_text(block['text']), style=body)
        if block.get('columns'):
            table = document.add_table(rows=0, cols=len(block['columns']), style=table_style)
            for row in [block['columns'], *block.get('rows', [])]:
                for cell, value in zip(table.add_row().cells, row):
                    cell.text = _word_text(value)
        for sentence in block.get('sentences', []):
            text = sentence['text']
            if sentence.get('note'):
                text += '（' + sentence['note'] + '）'
            if checks := sentence.get('checks'):
                text += '\n台账判定：' + '、'.join(checks)
            if sentence['refs']:
                text += ' · ' + ' · '.join(sentence['refs'])
            document.add_paragraph(_word_text(text), style=body)
        if block.get('note'):
            document.add_paragraph(_word_text(block['note']), style=body)
    result = BytesIO()
    document.save(result)
    return result.getvalue()


def verified_template(path, digest):
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise WordTemplateError('Word 模板无法读取。') from exc
    if sha256(data).hexdigest() != digest:
        raise WordTemplateError('Word 模板已变化。')
    return data
