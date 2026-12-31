"""Bounded, text-only extraction for Word OOXML documents; no external resources are loaded."""
from decimal import Decimal, InvalidOperation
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
                slide_hidden = False
                hidden_object = False
                def inspect_slide(name, attrs):
                    nonlocal slide_hidden, hidden_object
                    if name == P + 'sld':
                        slide_hidden = attrs.get('show', '1').lower() in ('0', 'false')
                    elif name == P + 'cNvPr' and attrs.get('hidden', '0').lower() in ('1', 'true'):
                        hidden_object = True
                _parse_ooxml(document, P + 'sld', inspect_slide)
                if slide_hidden:
                    continue
                if hidden_object:
                    raise OoxmlError('pptx 包含隐藏对象，暂不能安全提取')
                hidden = False
                in_text = False
                def start_slide(name, attrs):
                    nonlocal hidden, in_text
                    if name == P + 'sld':
                        hidden = attrs.get('show', '1').lower() in ('0', 'false')
                    elif not hidden and name == P + 'cNvPr' and attrs.get('hidden', '0').lower() in ('1', 'true'):
                        raise OoxmlError('pptx 包含隐藏对象，暂不能安全提取')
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


S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
MAX_SHARED_STRINGS = 50000
MAX_COLUMNS = 16384
MAX_ROWS = 1048576


def xlsx_text(data: bytes, max_chars: int) -> str:
    try:
        with ZipFile(BytesIO(data)) as archive:
            _validate_archive(archive, 'xlsx')
            workbook = _read_part(archive, 'xl/workbook.xml', 'xlsx 工作簿索引不存在')
            relationships = _read_part(archive, 'xl/_rels/workbook.xml.rels', 'xlsx 工作表关系不存在')
            sheets: list[tuple[str, str]] = []
            sheet_ids: set[str] = set()
            targets: dict[str, str] = {}
            relation_ids: set[str] = set()
            shared_target: str | None = None

            def workbook_start(name, attrs):
                if name != S + 'sheet' or attrs.get('state', 'visible').lower() != 'visible':
                    return
                relation, title = attrs.get(R + 'id'), ' '.join(attrs.get('name', '').split())
                if not relation or relation in sheet_ids or not title or len(title) > 80 or len(sheets) >= MAX_PARTS:
                    raise OoxmlError('xlsx 工作表索引无效')
                sheet_ids.add(relation)
                sheets.append((relation, title))

            def relation_start(name, attrs):
                nonlocal shared_target
                if name != REL + 'Relationship':
                    return
                relation_type = attrs.get('Type', '').rsplit('/', 1)[-1]
                if relation_type not in ('worksheet', 'sharedStrings'):
                    return
                relation, target = attrs.get('Id'), attrs.get('Target', '')
                parts = urlsplit(target)
                if not relation or relation in relation_ids or parts.scheme or parts.netloc or parts.query or parts.fragment:
                    raise OoxmlError('xlsx 工作表关系无效')
                relation_ids.add(relation)
                decoded = unquote(parts.path)
                if attrs.get('TargetMode', '').lower() == 'external' or '\\' in decoded:
                    raise OoxmlError('xlsx 外部资源不受支持')
                resolved = normpath(decoded.lstrip('/') if decoded.startswith('/') else join('xl', decoded))
                if relation_type == 'worksheet':
                    if relation in targets or len(targets) >= MAX_PARTS or not resolved.startswith('xl/worksheets/') or not resolved.endswith('.xml'):
                        raise OoxmlError('xlsx 工作表路径无效')
                    targets[relation] = resolved
                else:
                    if shared_target is not None or not resolved.startswith('xl/') or not resolved.endswith('.xml'):
                        raise OoxmlError('xlsx 共享文本路径无效')
                    shared_target = resolved

            _parse_ooxml(workbook, S + 'workbook', workbook_start)
            _parse_ooxml(relationships, REL + 'Relationships', relation_start)
            if not sheets or any(relation not in targets for relation, _ in sheets):
                raise OoxmlError('xlsx 可见工作表索引不完整')

            shared: list[str] = []
            if shared_target:
                shared_xml = _read_part(archive, shared_target, 'xlsx 共享文本不存在')
                in_item = False
                in_text = False
                current: list[str] = []
                current_size = 0
                def shared_start(name, _attrs):
                    nonlocal in_item, in_text, current, current_size
                    if name == S + 'si':
                        if in_item or len(shared) >= MAX_SHARED_STRINGS:
                            raise OoxmlError('xlsx 共享文本数量过多')
                        in_item, current, current_size = True, [], 0
                    elif name == S + 't' and in_item:
                        in_text = True
                def shared_end(name):
                    nonlocal in_item, in_text
                    if name == S + 't':
                        in_text = False
                    elif name == S + 'si':
                        shared.append(''.join(current))
                        in_item = False
                def shared_text(value):
                    nonlocal current_size
                    if in_item and in_text and current_size <= max_chars:
                        piece = value[:max_chars + 1 - current_size]
                        current.append(piece)
                        current_size += len(piece)
                _parse_ooxml(shared_xml, S + 'sst', shared_start, shared_end, shared_text)

            parts: list[str] = []
            size = 0
            visible_cells = 0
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

            for relation, title in sheets:
                document = _read_part(archive, targets[relation], 'xlsx 工作表正文不存在')
                preflight_seen_rows = False
                def inspect_sheet(name, _attrs):
                    nonlocal preflight_seen_rows
                    if name == S + 'row':
                        preflight_seen_rows = True
                    elif preflight_seen_rows and name in (S + 'col', S + 'sheetFormatPr'):
                        raise OoxmlError('xlsx 行列定义顺序无效')
                _parse_ooxml(document, S + 'worksheet', inspect_sheet)
                hidden_columns = [False] * (MAX_COLUMNS + 1)
                hidden_column_ranges = 0
                seen_rows = False
                row_number, row_hidden, next_column = 0, False, 1
                cell: dict | None = None
                inside_value, inside_inline = False, False
                sheet_started = False

                def number(value: str, maximum: int) -> int:
                    if not value.isascii() or not value.isdigit() or len(value) > 7:
                        raise OoxmlError('xlsx 行列编号无效')
                    result = int(value)
                    if result < 1 or result > maximum:
                        raise OoxmlError('xlsx 行列编号无效')
                    return result

                def zero_dimension(value: str | None) -> bool:
                    if value is None:
                        return False
                    if len(value) > 32 or not value.isascii():
                        raise OoxmlError('xlsx 行列尺寸无效')
                    try:
                        dimension = Decimal(value)
                    except InvalidOperation:
                        raise OoxmlError('xlsx 行列尺寸无效') from None
                    if not dimension.is_finite() or dimension < 0:
                        raise OoxmlError('xlsx 行列尺寸无效')
                    return dimension == 0
                def cell_ref(value: str) -> tuple[str, int]:
                    letters = ''.join(char for char in value if char.isascii() and char.isalpha()).upper()
                    digits = value[len(letters):]
                    if not 1 <= len(letters) <= 3 or value[:len(letters)].upper() != letters:
                        raise OoxmlError('xlsx 单元格编号无效')
                    row = number(digits, MAX_ROWS)
                    column = 0
                    for char in letters:
                        column = column * 26 + ord(char) - ord('A') + 1
                    if column > MAX_COLUMNS:
                        raise OoxmlError('xlsx 单元格编号无效')
                    return f'{letters}{row}', column

                def inferred_ref(column: int, row: int) -> str:
                    letters = ''
                    while column:
                        column, rem = divmod(column - 1, 26)
                        letters = chr(65 + rem) + letters
                    return f'{letters}{row}'

                def start_sheet(name, attrs):
                    nonlocal row_number, row_hidden, next_column, cell, inside_value, inside_inline, seen_rows, hidden_column_ranges
                    if name == S + 'sheetFormatPr':
                        if seen_rows or attrs.get('zeroHeight', '0').lower() in ('1', 'true') or zero_dimension(attrs.get('defaultRowHeight')) or zero_dimension(attrs.get('defaultColWidth')):
                            raise OoxmlError('xlsx 默认隐藏行列暂不支持')
                    elif name == S + 'col':
                        if seen_rows:
                            raise OoxmlError('xlsx 列定义顺序无效')
                        if attrs.get('hidden', '0').lower() in ('1', 'true') or zero_dimension(attrs.get('width')):
                            low, high = number(attrs.get('min', ''), MAX_COLUMNS), number(attrs.get('max', ''), MAX_COLUMNS)
                            if low > high or hidden_column_ranges >= MAX_PARTS:
                                raise OoxmlError('xlsx 隐藏列范围无效')
                            hidden_columns[low:high + 1] = [True] * (high - low + 1)
                            hidden_column_ranges += 1
                    elif name == S + 'row':
                        seen_rows = True
                        row_number = number(attrs['r'], MAX_ROWS) if attrs.get('r') else row_number + 1
                        if row_number > MAX_ROWS:
                            raise OoxmlError('xlsx 行列编号无效')
                        row_hidden = attrs.get('hidden', '0').lower() in ('1', 'true') or zero_dimension(attrs.get('ht'))
                        next_column = 1
                    elif name == S + 'c':
                        if cell is not None or row_number < 1:
                            raise OoxmlError('xlsx 单元格结构无效')
                        if attrs.get('r'):
                            ref, column = cell_ref(attrs['r'])
                        else:
                            column, ref = next_column, inferred_ref(next_column, row_number)
                        if column > MAX_COLUMNS:
                            raise OoxmlError('xlsx 行列编号无效')
                        next_column = column + 1
                        cell = {'ref': ref, 'type': attrs.get('t', 'n'), 'formula': False, 'value': [],
                                'size': 0, 'hidden': row_hidden or hidden_columns[column]}
                    elif cell is not None and name == S + 'f':
                        cell['formula'] = True
                    elif cell is not None and name == S + 'v':
                        inside_value = True
                    elif cell is not None and cell['type'] == 'inlineStr' and name == S + 't':
                        inside_inline = True

                def end_sheet(name):
                    nonlocal cell, inside_value, inside_inline, visible_cells, sheet_started
                    if name == S + 'v':
                        inside_value = False
                    elif name == S + 't':
                        inside_inline = False
                    elif name == S + 'c' and cell is not None:
                        if not cell['hidden']:
                            raw = ''.join(cell['value'])
                            kind = cell['type']
                            if kind == 's' and raw:
                                if not raw.isascii() or not raw.isdigit() or len(raw) > 8 or int(raw) >= len(shared):
                                    raise OoxmlError('xlsx 共享文本索引无效')
                                raw = shared[int(raw)]
                            elif kind == 'b' and raw:
                                if raw not in ('0', '1'):
                                    raise OoxmlError('xlsx 布尔值无效')
                                raw = 'TRUE' if raw == '1' else 'FALSE'
                            elif kind not in ('n', 's', 'str', 'inlineStr', 'b', 'e', 'd'):
                                raise OoxmlError('xlsx 单元格类型不受支持')
                            if cell['formula']:
                                raw = f'[公式缓存] {raw}' if raw else '[公式没有缓存值]'
                            elif kind == 'e' and raw:
                                raw = f'[单元格错误] {raw}'
                            if raw:
                                if not parts:
                                    append('数值和日期按文件原始值读取；公式结果为保存时的缓存，未重新计算。')
                                if not sheet_started:
                                    append(f'\n工作表：{title}')
                                    sheet_started = True
                                append(f"\n{cell['ref']}: {raw}")
                                visible_cells += 1
                        cell = None

                def sheet_text(value):
                    if cell is not None and not cell['hidden'] and (inside_value or inside_inline):
                        remaining = max_chars + 1 - cell['size']
                        if remaining > 0:
                            piece = value[:remaining]
                            cell['value'].append(piece)
                            cell['size'] += len(piece)

                try:
                    _parse_ooxml(document, S + 'worksheet', start_sheet, end_sheet, sheet_text)
                except _TextLimitReached:
                    truncated = True
                    break
            result = ''.join(parts)
            if not visible_cells and not truncated:
                raise OoxmlError('xlsx 未提取到可见单元格文本')
            return result if truncated else result.strip()
    except (BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError):
        raise OoxmlError('xlsx 文件无法读取') from None
