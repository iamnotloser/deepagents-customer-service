"""Isolated PDF extraction worker. Reads a PDF on stdin and returns bounded JSON on stdout."""
from contextlib import redirect_stdout
import io
import json
import logging
import os
import sys

MAX_INPUT = 10 * 1024 * 1024
MAX_MEMORY = 256 * 1024 * 1024
MAX_PAGES = 100
MAX_STREAM = 8 * 1024 * 1024


def bounded_limit(maximum: int, hard_limit: int, infinity: int) -> int:
    result = maximum if hard_limit == infinity else min(maximum, hard_limit)
    if result <= 0:
        raise ValueError('resource limit unavailable')
    return result

def limit_resources() -> bool:
    if os.name != 'nt':
        try:
            import resource
            memory = bounded_limit(MAX_MEMORY, resource.getrlimit(resource.RLIMIT_AS)[1], resource.RLIM_INFINITY)
            cpu = bounded_limit(8, resource.getrlimit(resource.RLIMIT_CPU)[1], resource.RLIM_INFINITY)
            resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
            return True
        except (ImportError, OSError, ValueError):
            return False
    try:
        import ctypes
        from ctypes import wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]

        class BasicLimits(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                        ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD),
                        ('SchedulingClass', wintypes.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', BasicLimits), ('IoInfo', IoCounters),
                        ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                        ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            return False
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x00000100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        limits.ProcessMemoryLimit = MAX_MEMORY
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            return False
        if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            return False
        # Keep the job handle open for the lifetime of the worker process.
        global _job_handle
        _job_handle = job
        return True
    except Exception:
        return False


def extract(data: bytes, max_chars: int) -> str:
    from pypdf import PdfReader, overwrite_configuration
    # Bound decoding work and disable external image decoders; OS limits remain authoritative.
    overwrite_configuration(maximum_declared_stream_length=MAX_STREAM,
        array_based_stream_maximum_output_length=MAX_STREAM,
        jbig2_maximum_output_length=MAX_STREAM, lzw_maximum_output_length=MAX_STREAM,
        run_length_maximum_output_length=MAX_STREAM, zlib_maximum_output_length=MAX_STREAM,
        brotli_maximum_output_length=MAX_STREAM, ascii85_maximum_output_length=MAX_STREAM,
        image_maximum_buffer_size=MAX_STREAM, stream_filters_maximum_length=8,
        stream_decoding_work_maximum_length=MAX_STREAM * 2, stream_parsing_work_maximum_count=100000,
        page_tree_maximum_entries=1000, page_tree_maximum_page_entries=10000, jbig2dec_binary=None)
    reader = PdfReader(io.BytesIO(data), strict=False, root_object_recovery_limit=1000,
                       xref_stream_maximum_entries=10000, xref_rebuild_maximum_entries=10000)
    if reader.is_encrypted:
        raise ValueError('PDF 加密文件暂不支持')
    if len(reader.pages) > MAX_PAGES:
        raise ValueError('PDF 页数超过限制')
    chunks: list[str] = []
    count = 0
    for page in reader.pages:
        value = page.extract_text() or ''
        if chunks:
            value = '\n' + value
        remaining = max_chars + 1 - count
        chunks.append(value[:remaining])
        count += min(len(value), remaining)
        if count > max_chars:
            break
    text = ''.join(chunks)
    if not text.strip():
        raise ValueError('PDF 未提取到文字，扫描件暂不支持 OCR')
    return text if len(text) > max_chars else text.strip()


def main():
    output = sys.stdout.buffer
    if not limit_resources():
        output.write(json.dumps({'error': 'PDF 资源限制不可用'}, ensure_ascii=False).encode('utf-8'))
        return
    logging.disable(logging.CRITICAL)
    try:
        max_chars = int(sys.argv[1])
        data = sys.stdin.buffer.read(MAX_INPUT + 1)
        if not 1 <= max_chars <= 20000 or not data or len(data) > MAX_INPUT:
            raise ValueError('PDF 输入超过限制')
        with open(os.devnull, 'w', encoding='utf-8') as sink, redirect_stdout(sink):
            text = extract(data, max_chars)
        result = {'text': text}
    except ValueError as error:
        allowed = {'PDF 加密文件暂不支持', 'PDF 页数超过限制', 'PDF 未提取到文字，扫描件暂不支持 OCR', 'PDF 输入超过限制'}
        result = {'error': str(error) if str(error) in allowed else 'PDF 文档无法解析'}
    except Exception:
        result = {'error': 'PDF 文档无法解析'}
    output.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))


if __name__ == '__main__':
    main()
