"""Run bounded PDF extraction in a separate process with no inherited application secrets."""
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import BoundedSemaphore

MAX_PARALLEL_PDFS = 2
PDF_TIMEOUT_SECONDS = 12
_slots = BoundedSemaphore(MAX_PARALLEL_PDFS)
_ERRORS = {'PDF 资源限制不可用', 'PDF 加密文件暂不支持', 'PDF 页数超过限制',
           'PDF 未提取到文字，扫描件暂不支持 OCR', 'PDF 输入超过限制', 'PDF 文档无法解析'}


class PdfExtractionError(ValueError):
    pass


def pdf_text(data: bytes, max_chars: int) -> str:
    if not _slots.acquire(blocking=False):
        raise PdfExtractionError('PDF 解析繁忙，请稍后重试')
    try:
        # Keep only OS paths required to launch Python; API keys and database settings are excluded.
        safe_env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP') if key in os.environ}
        worker = Path(__file__).with_name('pdf_worker.py')
        try:
            result = subprocess.run([sys.executable, '-I', str(worker), str(max_chars)], input=data,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=PDF_TIMEOUT_SECONDS,
                                    env=safe_env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise PdfExtractionError('PDF 解析超时，请尝试较小的文件') from None
        except OSError:
            raise PdfExtractionError('PDF 解析进程不可用') from None
        if result.returncode != 0 or len(result.stdout) > max_chars * 6 + 1024:
            raise PdfExtractionError('PDF 文档无法安全解析')
        try:
            payload = json.loads(result.stdout.decode('utf-8'))
        except (UnicodeError, ValueError):
            raise PdfExtractionError('PDF 文档无法安全解析') from None
        if not isinstance(payload, dict):
            raise PdfExtractionError('PDF 文档无法安全解析')
        if 'error' in payload:
            error = payload['error']
            raise PdfExtractionError(error if isinstance(error, str) and error in _ERRORS else 'PDF 文档无法解析')
        text = payload.get('text')
        if not isinstance(text, str) or not text.strip() or len(text) > max_chars + 1:
            raise PdfExtractionError('PDF 文档无法安全解析')
        return text
    finally:
        _slots.release()
