"""Local single-process login challenge, aligned with the original slider protocol."""
import base64
from collections import defaultdict, deque
import hashlib
import secrets
import struct
import threading
import time
import zlib

from fastapi import HTTPException

WIDTH, HEIGHT, PIECE = 320, 160, 56
TTL = 120


def _png(width: int, height: int, rows: list[bytes]) -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    raw = b''.join(b'\0' + row for row in rows)
    image = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
    return 'data:image/png;base64,' + base64.b64encode(image).decode('ascii')


def _puzzle(target: int, top: int) -> tuple[str, str]:
    """Draw an opaque gap and its matching crop, without exposing the target as a response field."""
    seed = secrets.randbelow(50)
    background, piece = [], []
    for y in range(HEIGHT):
        row, cropped = bytearray(), bytearray()
        for x in range(WIDTH):
            grid = 18 if x % 32 < 2 or y % 32 < 2 else 0
            rgb = (min(255, 55 + seed + x // 5 + grid), min(255, 65 + y // 3 + grid),
                   min(255, 145 + (x + y) // 8 + grid))
            if top <= y < top + PIECE and target <= x < target + PIECE:
                cropped.extend(rgb)
                border = x in (target, target + PIECE - 1) or y in (top, top + PIECE - 1)
                rgb = (220, 230, 250) if border else tuple(c // 3 for c in rgb)
            row.extend(rgb)
        background.append(bytes(row))
        if cropped:
            piece.append(bytes(cropped))
    return _png(WIDTH, HEIGHT, background), _png(PIECE, PIECE, piece)


class CaptchaStore:
    """Atomic process-local storage. Deployments with multiple workers require a shared store."""
    def __init__(self):
        self.lock = threading.Lock()
        self.clock = time.monotonic
        self.challenges: dict[str, tuple[str, float, int]] = {}
        self.proofs: dict[str, tuple[str, float]] = {}
        self.rates: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def _prune(self, now: float):
        self.challenges = {k: v for k, v in self.challenges.items() if v[1] + TTL > now}
        self.proofs = {k: v for k, v in self.proofs.items() if v[1] + TTL > now}
        for key in list(self.rates):
            bucket = self.rates[key]
            while bucket and bucket[0] + 300 <= now:
                bucket.popleft()
            if not bucket:
                del self.rates[key]

    def rate(self, action: str, ip: str, limit: int, window: int):
        now = self.clock()
        with self.lock:
            self._prune(now)
            key = (action, ip)
            if key not in self.rates and len(self.rates) >= 10000:
                raise HTTPException(429, '请求过于频繁，请稍后重试')
            bucket = self.rates[key]
            while bucket and bucket[0] + window <= now:
                bucket.popleft()
            if len(bucket) >= limit:
                raise HTTPException(429, '请求过于频繁，请稍后重试')
            bucket.append(now)

    def issue(self, fingerprint: str) -> dict:
        now, target, top = self.clock(), 64 + secrets.randbelow(193), 22 + secrets.randbelow(61)
        background, piece = _puzzle(target, top)
        identifier = secrets.token_urlsafe(16)
        with self.lock:
            self._prune(now)
            if len(self.challenges) >= 10000:
                raise HTTPException(503, '验证服务繁忙')
            self.challenges[identifier] = (fingerprint, now, round(target * 1000 / (WIDTH - PIECE)))
        return {'challengeId': identifier, 'ttlSeconds': TTL, 'backgroundImage': background,
                'puzzlePieceImage': piece, 'canvasWidth': WIDTH, 'canvasHeight': HEIGHT,
                'pieceWidth': PIECE, 'pieceHeight': PIECE, 'pieceY': top}

    def verify(self, identifier: str, fingerprint: str, placement: int, points: list[dict]) -> str:
        now = self.clock()
        with self.lock:
            state = self.challenges.get(identifier)
            if state and state[0] == fingerprint:
                del self.challenges[identifier]
            else:
                state = None
        if (not state or now < state[1] + .3 or now >= state[1] + TTL or abs(placement - state[2]) > 12
                or not _valid_track(points, placement)):
            raise HTTPException(400, '验证失败，请重新尝试')
        proof = secrets.token_urlsafe(32)
        key = hashlib.sha256(proof.encode()).hexdigest()
        with self.lock:
            self._prune(now)
            if len(self.proofs) >= 10000:
                raise HTTPException(503, '验证服务繁忙')
            self.proofs[key] = (fingerprint, now)
        return proof

    def consume(self, proof: str, fingerprint: str):
        key, now = hashlib.sha256(proof.encode()).hexdigest(), self.clock()
        with self.lock:
            state = self.proofs.get(key)
            if state and state[0] == fingerprint:
                del self.proofs[key]
            else:
                state = None
        if not state or now >= state[1] + TTL:
            raise HTTPException(400, '验证已失效，请重新验证')


def _valid_track(points: list[dict], placement: int) -> bool:
    if not 0 <= placement <= 1000 or not 6 <= len(points) <= 80:
        return False
    first, last = points[0], points[-1]
    if first['x'] > 20 or not 0 <= first['t'] <= 100 or abs(last['x'] - placement) > 12 or not 300 <= last['t'] <= 8000:
        return False
    previous = -1
    for point in points:
        if not 0 <= point['x'] <= 1000 or not -1000 <= point['y'] <= 1000 or not previous < point['t'] <= 8000:
            return False
        previous = point['t']
    distinct = len({p['x'] for p in points})
    intermediate = sum(20 < p['x'] < placement - 12 for p in points[1:-1])
    return distinct >= 5 and intermediate >= 4
