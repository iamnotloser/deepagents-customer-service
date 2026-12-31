import logging
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from .config import settings
from .models import ChatAttachment
from .ooxml import OoxmlError, docx_text, pptx_text, xlsx_text
from .pdf_extract import PdfExtractionError, pdf_text

logger = logging.getLogger(__name__)

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024
MAX_PARSED_CHARS = 20000
TRUNCATED_SUFFIX = '\n\n[内容超长已截断]'

TEXT_EXTENSIONS = frozenset({
    'md', 'txt', 'csv', 'tsv', 'json', 'xml', 'yaml', 'yml', 'toml', 'proto',
    'properties', 'ini', 'conf', 'cfg', 'log', 'env', 'sql', 'sh', 'bash', 'zsh',
    'bat', 'ps1', 'java', 'kt', 'kts', 'groovy', 'gradle', 'scala', 'py', 'js',
    'ts', 'jsx', 'tsx', 'vue', 'css', 'scss', 'less', 'c', 'h', 'cpp', 'hpp',
    'cs', 'go', 'rs', 'rb', 'php', 'swift', 'lua', 'r', 'dart',
})
BINARY_EXTENSIONS = frozenset({
    'html', 'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
    'png', 'jpg', 'jpeg', 'bmp', 'webp',
})
ALLOWED_EXTENSIONS = TEXT_EXTENSIONS | BINARY_EXTENSIONS
MIME_BY_EXT = {
    'md': 'text/markdown', 'txt': 'text/plain', 'csv': 'text/csv', 'json': 'application/json',
    'html': 'text/html', 'pdf': 'application/pdf', 'doc': 'application/msword',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xls': 'application/vnd.ms-excel',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'ppt': 'application/vnd.ms-powerpoint',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'bmp': 'image/bmp',
    'webp': 'image/webp',
}


class AttachmentValidationError(ValueError):
    """附件不满足上传前置条件，由接口转换成 400。"""


class AttachmentStorageError(RuntimeError):
    """附件字节或元数据无法确认保存。"""

class AttachmentParseError(ValueError):
    """附件已安全落盘，但当前解析器无法提取文本，记录为 FAILED。"""


class _HTMLTextExtractor(HTMLParser):
    _BLOCK_TAGS = {'address', 'article', 'aside', 'blockquote', 'br', 'div', 'dl', 'dt', 'dd', 'fieldset',
                   'figcaption', 'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'header',
                   'hr', 'li', 'main', 'nav', 'ol', 'p', 'pre', 'section', 'table', 'tr', 'ul'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self._BLOCK_TAGS:
            self.parts.append('\n')

    def handle_endtag(self, tag: str) -> None:
        if tag in self._BLOCK_TAGS:
            self.parts.append('\n')

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        raw_lines = ''.join(self.parts).splitlines()
        lines = [' '.join(line.split()) for line in raw_lines]
        return '\n'.join(line for line in lines if line).strip()


def _extension(file_name: str) -> str:
    dot = file_name.rfind('.')
    if dot < 0 or dot == len(file_name) - 1:
        return ''
    return file_name[dot + 1:].lower()


def _safe_message(error: Exception) -> str:
    message = str(error).strip()
    return message or error.__class__.__name__


def _parse_content(data: bytes, extension: str) -> str:
    if extension in TEXT_EXTENSIONS:
        return data.decode('utf-8', errors='replace')
    if extension == 'html':
        parser = _HTMLTextExtractor()
        parser.feed(data.decode('utf-8', errors='replace'))
        parser.close()
        return parser.text()
    if extension == 'pdf':
        try:
            return pdf_text(data, MAX_PARSED_CHARS)
        except PdfExtractionError as error:
            raise AttachmentParseError(str(error)) from None
    if extension in ('docx', 'pptx', 'xlsx'):
        try:
            parser = {'docx': docx_text, 'pptx': pptx_text, 'xlsx': xlsx_text}[extension]
            return parser(data, MAX_PARSED_CHARS)
        except OoxmlError as error:
            raise AttachmentParseError(str(error)) from None
    if extension in BINARY_EXTENSIONS:
        raise AttachmentParseError(f'parser unavailable for {extension}')
    raise AttachmentParseError(f'unsupported file type: {extension}')


def _truncate(text: str) -> str:
    if len(text) > MAX_PARSED_CHARS:
        return text[:MAX_PARSED_CHARS] + TRUNCATED_SUFFIX
    return text


def _store_bytes(data: bytes, attachment_id: str, extension: str) -> str:
    month = datetime.now().strftime('%Y%m')
    file_name = attachment_id if not extension else f'{attachment_id}.{extension}'
    storage_path = f'{month}/{file_name}'
    root = Path(settings.attachment_dir).expanduser().resolve()
    target = root.joinpath(*storage_path.split('/'))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.tmp')
    try:
        temporary.write_bytes(data)
        temporary.replace(target)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)
    return storage_path


def parse_and_store(db: Session, *, data: bytes, file_name: str, session_id: str | None,
                    uploader_id: str, channel: str = 'user_chat') -> ChatAttachment:
    """校验、落盘、解析并保存附件；解析异常落 FAILED，不把解析问题变成 500。"""
    if not data:
        raise AttachmentValidationError('empty file')
    if not file_name or not file_name.strip():
        raise AttachmentValidationError('missing file name')
    extension = _extension(file_name)
    if extension not in ALLOWED_EXTENSIONS:
        suffix = extension if extension else file_name
        raise AttachmentValidationError(f'unsupported file type: {suffix}')
    if len(data) > MAX_FILE_SIZE_BYTES:
        raise AttachmentValidationError(
            f'file too large: {len(data)} bytes, limit {MAX_FILE_SIZE_BYTES // (1024 * 1024)}MB'
        )

    attachment_id = uuid4().hex
    mime_type = MIME_BY_EXT.get(
        extension,
        'text/plain' if extension in TEXT_EXTENSIONS else 'application/octet-stream',
    )
    try:
        storage_path = _store_bytes(data, attachment_id, extension)
    except Exception:
        logger.error('attachment disk store failed, id=%s', attachment_id)
        raise AttachmentStorageError('附件暂时无法保存，请稍后重试') from None

    status = 'SUCCESS'
    parsed_text: str | None
    error_message: str | None
    try:
        parsed_text = _truncate(_parse_content(data, extension))
        error_message = None
    except Exception as error:
        status = 'FAILED'
        parsed_text = None
        error_message = _safe_message(error) if isinstance(error, AttachmentParseError) else 'parser failed'
        logger.warning('attachment parse failed, id=%s, error=%s', attachment_id, error_message)

    record = ChatAttachment(
        id=attachment_id,
        session_id=session_id or '',
        uploader_id=uploader_id,
        channel=channel,
        file_name=file_name,
        extension=extension,
        mime_type=mime_type,
        file_size=len(data),
        storage_path=storage_path,
        parse_status=status,
        parsed_text=parsed_text,
        error_message=error_message,
        created_at_ms=time.time_ns() // 1_000_000,
    )
    try:
        db.add(record)
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        # Commit failure may be ambiguous; preserve the file for later reconciliation.
        logger.error('attachment metadata persist failed, id=%s', attachment_id)
        raise AttachmentStorageError('附件保存结果暂未确认，请联系客服核对') from None
    return record


def attachment_response(record: ChatAttachment) -> dict:
    return {
        'id': record.id,
        'fileName': record.file_name,
        'content': record.parsed_text or '',
        'parseStatus': record.parse_status,
        'errorMessage': record.error_message,
    }