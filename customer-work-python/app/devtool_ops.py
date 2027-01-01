"""Local, bounded developer operations shared by the code-defined system tool registry."""
import base64
import calendar
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json as jsonlib
import os
import re
from urllib.parse import quote_plus, unquote_plus
from uuid import uuid4
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

from croniter import croniter, CroniterBadDateError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, padding as padding_ops, serialization
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from defusedxml import ElementTree as safe_xml
from langchain_core.tools import StructuredTool
import regex
import yaml

REGISTRY = {}


def operation(function):
    if function.__name__ in ('json_format','json_minify','json_validate'):
        # Preserve Java's parameter name "json" without shadowing BaseModel.json.
        properties={'json':{'type':'string'}}
        if function.__name__=='json_format': properties['indent']={'type':'integer','default':2}
        REGISTRY[function.__name__]=StructuredTool(name=function.__name__,description=function.__doc__,func=function,
            args_schema={'type':'object','properties':properties,'required':['json'],'additionalProperties':False})
    else:
        REGISTRY[function.__name__] = StructuredTool.from_function(function)
    return function


def dump(value, **options):
    return jsonlib.dumps(value, ensure_ascii=False, allow_nan=False, **options)


def parse(value):
    return jsonlib.loads(value, parse_constant=lambda _value: (_ for _ in ()).throw(ValueError('JSON 不支持 NaN 或 Infinity')))


@operation
def json_format(json: str, indent: int = 2) -> str:
    """美化 JSON；indent 仅支持 2 或 4。"""
    if indent not in (2, 4):
        raise ValueError('indent 仅支持 2 或 4')
    return dump(parse(json), indent=indent)


@operation
def json_minify(json: str) -> str:
    """压缩合法 JSON，移除多余空白。"""
    return dump(parse(json), separators=(',', ':'))


@operation
def json_validate(json: str) -> dict:
    """校验 JSON，返回 valid、errorMessage 和错误行列。"""
    try:
        parse(json)
        return {'valid': True, 'errorMessage': None, 'line': -1, 'column': -1}
    except jsonlib.JSONDecodeError as error:
        return {'valid': False, 'errorMessage': error.msg, 'line': error.lineno, 'column': error.colno}
    except ValueError:
        return {'valid': False, 'errorMessage': 'JSON 不支持特殊数字常量', 'line': -1, 'column': -1}


@operation
def json_escape(text: str) -> dict:
    """把原文转义为带双引号的 JSON 字符串。"""
    return {'result': dump(text)}


@operation
def json_unescape(text: str) -> dict:
    """还原 JSON 转义字符串，外层双引号可省略。"""
    value = text.strip()
    decoded = parse(value if value.startswith('"') and value.endswith('"') else '"' + value + '"')
    if not isinstance(decoded, str):
        raise ValueError('内容必须是 JSON 字符串')
    return {'result': decoded}


@operation
def json_unicode_decode(text: str) -> dict:
    """只解码文本中的 Unicode 转义序列，其余文本保持。"""
    value = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m[1], 16)), text)
    return {'result': value.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')}


def now():
    return datetime.now(timezone.utc)


@operation
def timestamp_convert(value: str, timezone: str = 'Asia/Shanghai') -> dict:
    """10 位秒/13 位毫秒时间戳与日期、ISO8601 互转，可指定 IANA 时区。"""
    zone = ZoneInfo(timezone or 'Asia/Shanghai')
    raw = value.strip()
    if raw.isascii() and raw.isdigit():
        if len(raw) not in (10, 13):
            raise ValueError('数字时间戳须为 10 或 13 位')
        date = datetime.fromtimestamp(int(raw) / (1000 if len(raw) == 13 else 1), zone)
    else:
        date = datetime.fromisoformat(raw)
        date = date.replace(tzinfo=zone) if date.tzinfo is None else date.astimezone(zone)
    return {'datetime': date.strftime('%Y-%m-%d %H:%M:%S'), 'timestampSeconds': int(date.timestamp()),
        'timestampMillis': int(date.timestamp() * 1000), 'timezone': zone.key,
        'dayOfWeek': ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'][date.weekday()]}


def decode_binary(text, encoding):
    encoding = (encoding or 'utf8').lower().replace('-', '').replace('_', '')
    if encoding == 'utf8':
        return text.encode('utf-8')
    if encoding == 'hex':
        return bytes.fromhex(text)
    if encoding == 'base64':
        value = text.strip()
        return base64.b64decode(value + '=' * (-len(value) % 4), validate=True)
    raise ValueError('编码仅支持 utf8/hex/base64')


def encode_binary(value, encoding):
    encoding = (encoding or 'base64').lower().replace('-', '').replace('_', '')
    if encoding == 'hex':
        return value.hex()
    if encoding == 'base64':
        return base64.b64encode(value).decode('ascii')
    if encoding == 'utf8':
        return value.decode('utf-8')
    raise ValueError('编码仅支持 utf8/hex/base64')


@operation
def base64_encode(text: str) -> dict:
    """UTF-8 文本转 Base64。"""
    return {'result': encode_binary(text.encode('utf-8'), 'base64')}


@operation
def base64_decode(text: str) -> dict:
    """Base64 转 UTF-8 文本。"""
    return {'result': decode_binary(text, 'base64').decode('utf-8', 'replace')}


@operation
def url_encode(text: str) -> dict:
    """URL 表单编码，UTF-8，空格转加号。"""
    return {'result': quote_plus(text)}


@operation
def url_decode(text: str) -> dict:
    """解码 URL 表单文本。"""
    if re.search(r'%(?![0-9a-fA-F]{2})', text):
        raise ValueError('URL 百分号编码无效')
    return {'result': unquote_plus(text)}


@operation
def hex_encode(text: str) -> dict:
    """UTF-8 文本转小写十六进制。"""
    return {'result': text.encode('utf-8').hex()}


@operation
def hex_decode(hex: str) -> dict:
    """十六进制转 UTF-8 文本，忽略空白。"""
    return {'result': bytes.fromhex(hex).decode('utf-8', 'replace')}


@operation
def text_hash(algorithm: str, text: str, hmacKey: str | None = None) -> dict:
    """计算 MD5/SHA-1/SHA-256/SHA-512 摘要；提供 hmacKey 则计算 HMAC。"""
    name = algorithm.lower().replace('-', '')
    if name not in ('md5', 'sha1', 'sha256', 'sha512'):
        raise ValueError('不支持的摘要算法')
    raw = text.encode('utf-8')
    return {'result': hmac.new(hmacKey.encode('utf-8'), raw, name).hexdigest() if hmacKey else hashlib.new(name, raw).hexdigest()}


@operation
def uuid_generate(count: int = 1) -> dict:
    """生成 1 至 20 个随机 UUID v4。"""
    if not 1 <= count <= 20:
        raise ValueError('count 必须在 1 到 20 之间')
    return {'result': [str(uuid4()) for _ in range(count)]}


def aes_parameters(key, keyEncoding, mode, padding, iv, ivEncoding, outputFormat, encrypt):
    raw_key = decode_binary(key, keyEncoding or 'utf8')
    if len(raw_key) not in (16, 24, 32):
        raise ValueError('AES 密钥须为 16/24/32 字节')
    mode = (mode or 'CBC').upper()
    if mode not in ('CBC', 'ECB', 'CTR', 'GCM'):
        raise ValueError('AES 模式仅支持 CBC/ECB/CTR/GCM')
    padding = (padding or ('PKCS7' if mode in ('CBC', 'ECB') else 'NONE')).upper()
    if padding not in ('PKCS7', 'NONE') or (mode in ('CTR', 'GCM') and padding != 'NONE'):
        raise ValueError('填充仅支持 PKCS7/NONE，CTR/GCM 必须为 NONE')
    outputFormat = (outputFormat or 'base64').lower()
    if outputFormat not in ('hex', 'base64'):
        raise ValueError('密文格式仅支持 hex/base64')
    ivEncoding = ivEncoding or 'base64'
    nonce = None
    if mode != 'ECB':
        size = 12 if mode == 'GCM' else 16
        if not iv and not encrypt:
            raise ValueError('解密必须提供 IV')
        nonce = decode_binary(iv, ivEncoding) if iv else os.urandom(size)
        if len(nonce) != size:
            raise ValueError('IV 长度与 AES 模式不一致')
    return raw_key, mode, padding, nonce, ivEncoding, outputFormat


def aes_process(value, key, keyEncoding, mode, padding, iv, ivEncoding, outputFormat, encrypt):
    key, mode, padding, nonce, ivEncoding, outputFormat = aes_parameters(key, keyEncoding, mode, padding, iv, ivEncoding, outputFormat, encrypt)
    raw = value.encode('utf-8') if encrypt else decode_binary(value, outputFormat)
    if mode == 'GCM':
        cipher = AESGCM(key)
        result = cipher.encrypt(nonce, raw, None) if encrypt else cipher.decrypt(nonce, raw, None)
    else:
        if encrypt and padding == 'PKCS7':
            padder = padding_ops.PKCS7(128).padder()
            raw = padder.update(raw) + padder.finalize()
        chosen = modes.ECB() if mode == 'ECB' else (modes.CBC(nonce) if mode == 'CBC' else modes.CTR(nonce))
        context = Cipher(algorithms.AES(key), chosen).encryptor() if encrypt else Cipher(algorithms.AES(key), chosen).decryptor()
        result = context.update(raw) + context.finalize()
        if not encrypt and padding == 'PKCS7':
            unpadder = padding_ops.PKCS7(128).unpadder()
            result = unpadder.update(result) + unpadder.finalize()
    if encrypt:
        return {'mode': mode, 'padding': padding, 'outputFormat': outputFormat,
            'ciphertext': encode_binary(result, outputFormat), 'iv': encode_binary(nonce, ivEncoding) if nonce is not None else None}
    return {'result': result.decode('utf-8', 'replace')}


@operation
def aes_encrypt(plainText: str, key: str, keyEncoding: str = 'utf8', mode: str = 'CBC', padding: str | None = None,
                iv: str | None = None, ivEncoding: str = 'base64', outputFormat: str = 'base64') -> dict:
    """用提供的密钥进行 AES 加密；CBC/ECB/CTR/GCM，缺省随机 IV。仅在用户明确要求时使用，密钥会进入模型上下文。"""
    return aes_process(plainText, key, keyEncoding, mode, padding, iv, ivEncoding, outputFormat, True)


@operation
def aes_decrypt(cipherText: str, key: str, keyEncoding: str = 'utf8', mode: str = 'CBC', padding: str | None = None,
                iv: str | None = None, ivEncoding: str = 'base64', outputFormat: str = 'base64') -> dict:
    """用用户提供的密钥、IV 和相同参数解密 AES；不尝试恢复密钥。仅在用户明确要求时使用。"""
    return aes_process(cipherText, key, keyEncoding, mode, padding, iv, ivEncoding, outputFormat, False)


@operation
def regex_test(pattern: str, text: str, flags: str = '') -> dict:
    """测试正则，flags 支持 i/m/s，返回分组及最多 100 条明细，有执行超时限制。"""
    bits = 0
    for flag in flags.lower():
        if flag not in 'ims':
            raise ValueError('正则 flags 仅支持 i/m/s')
        bits |= {'i': regex.I, 'm': regex.M, 's': regex.S}[flag]
    if len(pattern) > 4000:
        raise ValueError('正则表达式过长')
    matches, count = [], 0
    for match in regex.finditer(pattern, text, flags=bits, timeout=0.2):
        count += 1
        if count <= 100:
            matches.append({'start': len(text[:match.start()].encode('utf-16-le')) // 2,
                'end': len(text[:match.end()].encode('utf-16-le')) // 2, 'value': match[0], 'groups': list(match.groups())})
    return {'matchCount': count, 'truncated': count > 100, 'matches': matches}


def public_info(key):
    kind = type(key).__name__.replace('PublicKey', '').replace('_', '').upper()
    if hasattr(key, 'curve'):
        kind = 'EC'
    kind={'ED25519':'Ed25519','ED448':'Ed448'}.get(kind,kind)
    return kind, getattr(key, 'key_size', 256 if '25519' in kind else 448 if '448' in kind else None)


def extension(value, cls, default=None):
    try:
        return value.extensions.get_extension_for_class(cls).value
    except x509.ExtensionNotFound:
        return default


def sans(value):
    values = extension(value, x509.SubjectAlternativeName, [])
    prefixes = {x509.DNSName:'DNS', x509.IPAddress:'IP', x509.RFC822Name:'EMAIL', x509.UniformResourceIdentifier:'URI'}
    return [prefixes.get(type(item), type(item).__name__) + ':' + str(item.value) for item in values]


@operation
def cert_parse(pemContent: str) -> dict:
    """解析 X.509 证书链及 CSR，返回主体、有效期、SAN、公钥及指纹；不验证信任链，不回显 PEM。"""
    certificates, csrs = [], []
    for match in re.finditer(r'-----BEGIN (CERTIFICATE|(?:NEW )?CERTIFICATE REQUEST)-----.*?-----END \1-----', pemContent, re.S):
        raw = match[0].replace('NEW CERTIFICATE REQUEST', 'CERTIFICATE REQUEST').encode('ascii')
        is_cert = match[1] == 'CERTIFICATE'
        value = x509.load_pem_x509_certificate(raw) if is_cert else x509.load_pem_x509_csr(raw)
        kind, bits = public_info(value.public_key())
        info = {'subject': value.subject.rfc4514_string(), 'publicKeyAlgorithm': kind, 'publicKeyBits': bits,
            'sigAlgName': value.signature_algorithm_oid._name, 'subjectAlternativeNames': sans(value)}
        if is_cert:
            current = now()
            usages = extension(value, x509.KeyUsage)
            names = {'digital_signature':'digitalSignature','content_commitment':'nonRepudiation','key_encipherment':'keyEncipherment',
                'data_encipherment':'dataEncipherment','key_agreement':'keyAgreement','key_cert_sign':'keyCertSign','crl_sign':'cRLSign'}
            use = [label for attr, label in names.items() if usages and getattr(usages, attr)]
            if usages and usages.key_agreement:
                use += [label for attr,label in [('encipher_only','encipherOnly'),('decipher_only','decipherOnly')] if getattr(usages, attr)]
            constraints = extension(value, x509.BasicConstraints)
            info.update(issuer=value.issuer.rfc4514_string(), serialNumberHex=format(value.serial_number, 'x'),
                notBeforeMs=int(value.not_valid_before_utc.timestamp()*1000), notAfterMs=int(value.not_valid_after_utc.timestamp()*1000),
                expired=not value.not_valid_before_utc <= current <= value.not_valid_after_utc,
                daysRemaining=int((value.not_valid_after_utc-current).total_seconds()/86400), ca=bool(constraints and constraints.ca),
                keyUsages=use, sha1Fingerprint=value.fingerprint(hashes.SHA1()).hex(), sha256Fingerprint=value.fingerprint(hashes.SHA256()).hex())
        (certificates if is_cert else csrs).append(info)
    if not certificates and not csrs:
        raise ValueError('未识别到证书或 CSR PEM 块')
    return {'certificates': certificates, 'csrs': csrs}


@operation
def cert_match(certPem: str, privateKeyPem: str) -> dict:
    """校验证书与用户提供私钥是否配对。仅在用户明确要求时使用，不主动索取或复述私钥；输入会进入模型上下文。"""
    certificate = x509.load_pem_x509_certificate(certPem.encode('ascii'))
    private = serialization.load_pem_private_key(privateKeyPem.encode('ascii'), password=None)
    public = certificate.public_key()
    encoding, format = serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    matched = hmac.compare_digest(public.public_bytes(encoding, format), private.public_key().public_bytes(encoding, format))
    return {'matched': matched, 'publicKeyAlgorithm': public_info(public)[0], 'reason': '私钥与证书配对' if matched else '私钥与证书不配对'}


def cron_field(value, name):
    if value == '*': return '每' + name
    if value == '?': return '不指定（由另一个日期字段决定）'
    if value.startswith('*/'): return '每隔 ' + value[2:] + ' ' + name
    if '/' in value:
        start, step = value.split('/', 1)
        return '从 ' + start + ' 开始，每隔 ' + step + ' ' + name
    if value == 'L': return '最后一' + name
    if value.endswith('L'): return '本月最后一个星期' + value[:-1]
    if value.endswith('W'): return '最接近 ' + value[:-1] + ' 号的工作日'
    if '#' in value:
        day, nth = value.split('#', 1)
        return '本月第 ' + nth + ' 个星期' + day
    if ',' in value: return '第 ' + value.replace(',', '、') + ' ' + name
    if '-' in value: return '第 ' + value.replace('-', ' 到 ') + ' ' + name
    return '第 ' + value + ' ' + name


def special_cron_day(field, weekday=False):
    """Spring's L-offset/LW/nW/nL spellings differ from croniter's cron dialect."""
    predicates = []
    days = {'SUN':0,'MON':1,'TUE':2,'WED':3,'THU':4,'FRI':5,'SAT':6}
    for item in field.upper().split(','):
        if not weekday and item in ('L','LW'):
            def last(date, work=item=='LW'):
                end = calendar.monthrange(date.year,date.month)[1]
                last_date = date.replace(day=end)
                if work and last_date.weekday()>=5: end -= last_date.weekday()-4
                return date.day==end
            predicates.append(last)
        elif not weekday and re.fullmatch(r'L-\d+',item):
            offset=int(item[2:])
            if not 0<=offset<=30: raise ValueError('cron L 偏移超出范围')
            predicates.append(lambda date,n=offset:date.day==calendar.monthrange(date.year,date.month)[1]-n)
        elif not weekday and re.fullmatch(r'\d+W',item):
            number=int(item[:-1])
            if not 1<=number<=31: raise ValueError('cron W 日期超出范围')
            def nearest(date,n=number):
                end=calendar.monthrange(date.year,date.month)[1]
                if n>end: return False
                candidate=date.replace(day=n)
                if candidate.weekday()==5: n += 2 if n==1 else -1
                if candidate.weekday()==6: n += -2 if n==end else 1
                return date.day==n
            predicates.append(nearest)
        elif weekday and item.endswith('L'):
            number=days.get(item[:-1],int(item[:-1]) if item[:-1].isdigit() else -1)
            if not 0<=number<=7: raise ValueError('cron 最后星期取值无效')
            predicates.append(lambda date,n=number%7:(date.weekday()+1)%7==n and date.day+7>calendar.monthrange(date.year,date.month)[1])
        else:
            expression='0 0 * * '+item if weekday else '0 0 '+item+' * *'
            if not croniter.is_valid(expression): raise ValueError('cron 日期字段非法')
            predicates.append(lambda date,e=expression:croniter.match(e,date.replace(hour=0,minute=0,second=0,microsecond=0)))
    return lambda date:any(check(date) for check in predicates)


@operation
def cron_explain(expression: str, count: int = 5, timezone: str = 'Asia/Shanghai') -> dict:
    """解释六段 cron（秒 分 时 日 月 周）及未来 1 至 20 次执行时间。"""
    parts = expression.strip().split()
    if len(parts) != 6 or not 1 <= count <= 20:
        raise ValueError('cron 必须是六段（秒 分 时 日 月 周），count 为 1 到 20')
    zone = ZoneInfo(timezone or 'Asia/Shanghai')
    normalized = ' '.join(parts)
    computed=list(parts)
    predicates=[]
    if re.search(r'[LW]',computed[3],re.I):
        predicates.append(special_cron_day(computed[3])); computed[3]='*'
    if re.search(r'(?:\d|MON|TUE|WED|THU|FRI|SAT|SUN)L',computed[5],re.I):
        predicates.append(special_cron_day(computed[5],weekday=True)); computed[5]='*'
    # Spring cron combines date and weekday with AND, unlike POSIX's default OR.
    cursor=now().astimezone(zone)
    horizon=cursor+timedelta(days=366*50)
    expression=' '.join(computed)
    iterator = croniter(expression, cursor, second_at_beginning=True, day_or=False, max_years_between_matches=50)
    times = []
    while len(times)<count:
        try:
            candidate=iterator.get_next(datetime)
            if candidate>horizon: break
            if all(check(candidate) for check in predicates):
                times.append(candidate.strftime('%Y-%m-%d %H:%M:%S'))
            else:
                tomorrow=(candidate+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
                iterator=croniter(expression,tomorrow-timedelta(microseconds=1),second_at_beginning=True,day_or=False,max_years_between_matches=50)
        except CroniterBadDateError:
            break
    names = ['秒','分钟','小时','日','月','星期']
    ranges = ['0-59','0-59','0-23','1-31','1-12','0-7(0和7均为周日)']
    return {'expression': normalized, 'timezone': zone.key, 'nextTimes': times,
        'fields':[{'name':name,'value':part,'range':bound,'description':cron_field(part,name)} for name,part,bound in zip(names,parts,ranges)]}


@operation
def jwt_decode(token: str, secret: str | None = None, secretEncoding: str = 'utf8') -> dict:
    """查看 JWT 头和声明、有效期，可用用户提供的 HS* 密钥验证签名；不作为登录认证。令牌和密钥会进入模型上下文。"""
    parts = token.strip().split('.')
    if len(parts) != 3:
        raise ValueError('JWT 必须是三段')
    def segment(raw):
        return base64.b64decode(raw + '=' * (-len(raw) % 4), altchars=b'-_', validate=True)
    header, payload = (parse(segment(raw).decode('utf-8')) for raw in parts[:2])
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise ValueError('JWT header 和 payload 必须是对象')
    algorithm = header.get('alg')
    status = 'NOT_CHECKED'
    if secret:
        digest = {'HS256':'sha256','HS384':'sha384','HS512':'sha512'}.get(algorithm)
        if digest:
            expected = hmac.new(decode_binary(secret, secretEncoding), '.'.join(parts[:2]).encode('ascii'), digest).digest()
            status = 'VALID' if hmac.compare_digest(expected, segment(parts[2])) else 'INVALID'
        else:
            status = 'UNSUPPORTED_ALG'
    current = int(now().timestamp())
    def numeric(name):
        value = payload.get(name)
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    def date(value):
        return datetime.fromtimestamp(value, ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S') if value is not None else None
    expiry, before = numeric('exp'), numeric('nbf')
    return {'algorithm':algorithm, 'type':header.get('typ'), 'header':dump(header,indent=2),'payload':dump(payload,indent=2),
        'issuer':payload.get('iss'),'subject':payload.get('sub'),'audience':dump(payload['aud']) if 'aud' in payload else None,
        'jwtId':payload.get('jti'),'issuedAt':date(numeric('iat')),'notBefore':date(before),'expiresAt':date(expiry),
        'expired':expiry is not None and expiry <= current,'notYetValid':before is not None and before > current,
        'secondsRemaining':expiry-current if expiry is not None else None,'unsigned':str(algorithm).lower()=='none','signatureStatus':status}


@operation
def text_diff(oldText: str, newText: str, ignoreWhitespace: bool = False, ignoreCase: bool = False) -> dict:
    """按行比对文本，单侧最多 1500 行，可忽略首尾空白和大小写。"""
    from array import array
    old = re.split(r'\r\n|\r|\n', oldText) if oldText else []
    new = re.split(r'\r\n|\r|\n', newText) if newText else []
    if max(len(old), len(new)) > 1500:
        raise ValueError('文本比对单侧最多 1500 行')
    def key(line):
        line = line.strip() if ignoreWhitespace else line
        return line.lower() if ignoreCase else line
    a, b = list(map(key,old)), list(map(key,new))
    table = [array('H', [0]) * (len(b)+1) for _ in range(len(a)+1)]
    for i, left in enumerate(a, 1):
        for j, right in enumerate(b, 1):
            table[i][j] = table[i-1][j-1]+1 if left==right else max(table[i-1][j],table[i][j-1])
    i, j, rows = len(a), len(b), []
    while i or j:
        if i and j and a[i-1]==b[j-1]:
            rows.append({'type':'EQUAL','oldLineNo':i,'newLineNo':j,'content':old[i-1]}); i-=1; j-=1
        elif j and (not i or table[i][j-1] >= table[i-1][j]):
            rows.append({'type':'INSERT','oldLineNo':-1,'newLineNo':j,'content':new[j-1]}); j-=1
        else:
            rows.append({'type':'DELETE','oldLineNo':i,'newLineNo':-1,'content':old[i-1]}); i-=1
    rows.reverse()
    added = sum(row['type']=='INSERT' for row in rows)
    deleted = sum(row['type']=='DELETE' for row in rows)
    return {'identical':not(added or deleted),'addedLines':added,'deletedLines':deleted,'totalLines':len(rows),'truncated':len(rows)>3000,'lines':rows[:3000]}


def bounded_tree(value, depth=0, budget=None):
    budget = [10000] if budget is None else budget
    budget[0] -= 1
    if depth > 50 or budget[0] < 0:
        raise ValueError('数据结构超过深度或节点数限制')
    if isinstance(value, dict):
        return {str(k):bounded_tree(v,depth+1,budget) for k,v in value.items()}
    if isinstance(value, list):
        return [bounded_tree(v,depth+1,budget) for v in value]
    if value is None or isinstance(value,(str,int,float,bool)):
        return value
    raise ValueError('不支持的结构化数据类型')


@operation
def data_convert(content: str, sourceFormat: str, targetFormat: str, rootName: str = 'root') -> dict:
    """JSON/YAML/XML 互转；禁用 XML DTD 和外部实体。XML 无数值类型，同名子节点保留最后一项。"""
    source, target = sourceFormat.lower(), targetFormat.lower()
    if source not in ('json','yaml','xml') or target not in ('json','yaml','xml'):
        raise ValueError('格式仅支持 json/yaml/xml')
    if source == 'json':
        value = parse(content)
    elif source == 'yaml':
        documents = yaml.safe_load_all(content)
        try:
            value = next(documents, None)
        finally:
            documents.close()
    else:
        element = safe_xml.fromstring(content, forbid_dtd=True)
        def read(node, depth=0):
            if depth > 50: raise ValueError('XML 过深')
            if not len(node) and not node.attrib: return node.text or ''
            out = dict(node.attrib)
            if node.text and node.text.strip(): out[''] = node.text
            for child in node: out[child.tag] = read(child,depth+1)
            return out
        value = read(element)
    value = bounded_tree(value)
    if target == 'json':
        output = dump(value,indent=2)
    elif target == 'yaml':
        output = yaml.safe_dump(value,allow_unicode=True,sort_keys=False)
    else:
        if isinstance(value,list) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*',rootName):
            raise ValueError('XML 根名称非法或根数据为数组')
        root = ET.Element(rootName)
        def write(parent, item):
            if isinstance(item,dict):
                for name, child in item.items():
                    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*',name): raise ValueError('XML 字段名称非法')
                    for part in (child if isinstance(child,list) else [child]): write(ET.SubElement(parent,name),part)
            else:
                parent.text = '' if item is None else str(item).lower() if isinstance(item,bool) else str(item)
        write(root,value)
        ET.indent(root)
        output = ET.tostring(root,encoding='unicode')
    return {'sourceFormat':source,'targetFormat':target,'result':output}
