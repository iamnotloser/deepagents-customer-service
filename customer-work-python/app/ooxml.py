"""Bounded, text-only extraction for Word OOXML documents; no external resources are loaded."""
from io import BytesIO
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


def docx_text(data: bytes, max_chars: int) -> str:
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(entries) > MAX_PARTS or len(names) != len(set(names)):
                raise OoxmlError('docx 文件结构无效')
            if sum(entry.file_size for entry in entries) > MAX_TOTAL_UNCOMPRESSED:
                raise OoxmlError('docx 解压后超过大小限制')
            if any(entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED) for entry in entries):
                raise OoxmlError('docx 文件加密或压缩方式不受支持')
            if 'word/document.xml' not in names:
                raise OoxmlError('docx 文档正文不存在')
            part = archive.getinfo('word/document.xml')
            if part.file_size > MAX_DOCUMENT_XML:
                raise OoxmlError('docx 正文超过大小限制')
            with archive.open(part) as stream:
                document = stream.read(MAX_DOCUMENT_XML + 1)
            if len(document) > MAX_DOCUMENT_XML:
                raise OoxmlError('docx 正文超过大小限制')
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
