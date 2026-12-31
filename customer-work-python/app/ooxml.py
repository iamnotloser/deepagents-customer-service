"""Bounded, text-only extraction for Word OOXML documents; no external resources are loaded."""
from io import BytesIO
from posixpath import join, normpath
from urllib.parse import unquote, urlsplit
from xml.parsers import expat
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

MAX_PARTS = 500
MAX_TOTAL_UNCOMPRESSED = 20 * 1024 * 1024
MAX_DOCUMENT_XML = 2 * 1024 * 1024
MAX_DEPTH = 128
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


class OoxmlError(ValueError):
    pass


class _TextLimitReached(Exception):
    pass


def _validate_archive(archive: ZipFile, kind: str) -> None:
    entries = archive.infolist()
    names = [entry.filename for entry in entries]
    if len(entries) > MAX_PARTS or len(names) != len(set(names)):
        raise OoxmlError(f'{kind} 文件结构无效')
    if sum(entry.file_size for entry in entries) > MAX_TOTAL_UNCOMPRESSED:
        raise OoxmlError(f'{kind} 解压后超过大小限制')
    if any(entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED) for entry in entries):
        raise OoxmlError(f'{kind} 文件加密或压缩方式不受支持')


def _read_part(archive: ZipFile, name: str, missing: str) -> bytes:
    try:
        part = archive.getinfo(name)
    except KeyError:
        raise OoxmlError(missing) from None
    if part.file_size > MAX_DOCUMENT_XML:
        raise OoxmlError('文档正文超过大小限制')
    with archive.open(part) as stream:
        document = stream.read(MAX_DOCUMENT_XML + 1)
    if len(document) > MAX_DOCUMENT_XML:
        raise OoxmlError('文档正文超过大小限制')
    return document

def docx_text(data: bytes, max_chars: int) -> str:
    try:
        with ZipFile(BytesIO(data)) as archive:
            _validate_archive(archive, 'docx')
            document = _read_part(archive, 'word/document.xml', 'docx 文档正文不存在')
    except (BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError):
        raise OoxmlError('docx 文件无法读取') from None

    parser = expat.ParserCreate(namespace_separator='}')
    parts: list[str] = []
    size = 0
    depth = 0
    text_depth: int | None = None

    def append(value: str):
        nonlocal size
        remaining = max_chars + 1 - size
        if remaining > 0:
            piece = value[:remaining]
            parts.append(piece)
            size += len(piece)
        if size > max_chars:
            raise _TextLimitReached()

    def reject(*_args):
        raise OoxmlError('docx 包含不支持的 XML 声明')

    def start(name, _attrs):
        nonlocal depth, text_depth
        depth += 1
        if depth > MAX_DEPTH:
            raise OoxmlError('docx 文档层级过深')
        if depth == 1 and name != W + 'document':
            raise OoxmlError('docx 文档正文格式无效')
        if name == W + 'p' and parts:
            append('\n')
        elif name == W + 't':
            text_depth = depth
        elif name == W + 'tab':
            append('\t')
        elif name in (W + 'br', W + 'cr'):
            append('\n')

    def end(name):
        nonlocal depth, text_depth
        if name == W + 't' and text_depth == depth:
            text_depth = None
        depth -= 1

    def text(value):
        if text_depth is not None:
            append(value)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    truncated = False
    try:
        parser.Parse(document, True)
    except _TextLimitReached:
        truncated = True
    except expat.ExpatError:
        raise OoxmlError('docx 文档正文格式无效') from None
    result = ''.join(parts)
    if not result.strip():
        raise OoxmlError('docx 未提取到文本，图片内容无法识别')
    return result if truncated else result.strip()


P = 'http://schemas.openxmlformats.org/presentationml/2006/main}'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main}'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships}'


def _parse_ooxml(document: bytes, root: str, start_event, end_event=lambda _name: None, text_event=lambda _text: None):
    parser = expat.ParserCreate(namespace_separator='}')
    depth = 0
    def reject(*_args):
        raise OoxmlError('文档包含不支持的 XML 声明')
    def start(name, attrs):
        nonlocal depth
        depth += 1
        if depth > MAX_DEPTH:
            raise OoxmlError('文档层级过深')
        if depth == 1 and name != root:
            raise OoxmlError('文档 XML 格式无效')
        start_event(name, attrs)
    def end(name):
        nonlocal depth
        end_event(name)
        depth -= 1
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text_event
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(document, True)
    except expat.ExpatError:
        raise OoxmlError('文档 XML 格式无效') from None


def pptx_text(data: bytes, max_chars: int) -> str:
    try:
        with ZipFile(BytesIO(data)) as archive:
            _validate_archive(archive, 'pptx')
            presentation = _read_part(archive, 'ppt/presentation.xml', 'pptx 演示文稿索引不存在')
            relations = _read_part(archive, 'ppt/_rels/presentation.xml.rels', 'pptx 幻灯片关系不存在')
            slide_ids: list[str] = []
            slide_id_set: set[str] = set()
            targets: dict[str, str] = {}

            def presentation_start(name, attrs):
                if name == P + 'sldId':
                    relation = attrs.get(R + 'id')
                    if not relation or relation in slide_id_set or len(slide_ids) >= MAX_PARTS:
                        raise OoxmlError('pptx 幻灯片索引无效')
                    slide_id_set.add(relation)
                    slide_ids.append(relation)

            def relation_start(name, attrs):
                if name != REL + 'Relationship' or not attrs.get('Type', '').endswith('/slide'):
                    return
                relation, target = attrs.get('Id'), attrs.get('Target', '')
                parts = urlsplit(target)
                if not relation or relation in targets or len(targets) >= MAX_PARTS or parts.scheme or parts.netloc or parts.query or parts.fragment:
                    raise OoxmlError('pptx 幻灯片关系无效')
                decoded = unquote(parts.path)
                if attrs.get('TargetMode', '').lower() == 'external' or '\\' in decoded:
                    raise OoxmlError('pptx 外部幻灯片不受支持')
                resolved = normpath(decoded.lstrip('/') if decoded.startswith('/') else join('ppt', decoded))
                if not resolved.startswith('ppt/slides/') or not resolved.endswith('.xml'):
                    raise OoxmlError('pptx 幻灯片路径无效')
                targets[relation] = resolved

            _parse_ooxml(presentation, P + 'presentation', presentation_start)
            _parse_ooxml(relations, REL + 'Relationships', relation_start)
            if not slide_ids or any(item not in targets for item in slide_ids):
                raise OoxmlError('pptx 幻灯片索引不完整')
            parts: list[str] = []
            size = 0
            truncated = False

            def append(value: str):
                nonlocal size
                remaining = max_chars + 1 - size
                if remaining > 0:
                    piece = value[:remaining]
                    parts.append(piece)
                    size += len(piece)
                if size > max_chars:
                    raise _TextLimitReached()

            for relation in slide_ids:
                document = _read_part(archive, targets[relation], 'pptx 幻灯片正文不存在')
                hidden = False
                in_text = False
                def start_slide(name, attrs):
                    nonlocal hidden, in_text
                    if name == P + 'sld':
                        hidden = attrs.get('show', '1').lower() in ('0', 'false')
                    elif not hidden and name == A + 'p' and parts:
                        append('\n')
                    elif not hidden and name == A + 't':
                        in_text = True
                    elif not hidden and name == A + 'br':
                        append('\n')
                def end_slide(name):
                    nonlocal in_text
                    if name == A + 't':
                        in_text = False
                def slide_text(value):
                    if in_text and not hidden:
                        append(value)
                try:
                    _parse_ooxml(document, P + 'sld', start_slide, end_slide, slide_text)
                except _TextLimitReached:
                    truncated = True
                    break
            result = ''.join(parts)
            if not result.strip():
                raise OoxmlError('pptx 未提取到文本，图片内容无法识别')
            return result if truncated else result.strip()
    except (BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError):
        raise OoxmlError('pptx 文件无法读取') from None
