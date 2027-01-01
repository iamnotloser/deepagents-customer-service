from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from uuid import UUID

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import jwt
import pytest

from app import devtool_ops as ops


@pytest.mark.parametrize('name,arguments,expected',[
    ('json_format',{'json':'{"a":1}'},'{\n  "a": 1\n}'),
    ('json_minify',{'json':' { "a": 1 } '},'{"a":1}'),
    ('json_escape',{'text':'中文\n"ok"'},{'result':'"中文\\n\\"ok\\""'}),
    ('json_unescape',{'text':'中文\\n\\"ok\\"'},{'result':'中文\n"ok"'}),
    ('json_unicode_decode',{'text':r'\u4e2d\u6587 \ud83d\ude00\n'},{'result':'中文 😀\\n'}),
    ('base64_encode',{'text':'中文'},{'result':'5Lit5paH'}),
    ('base64_decode',{'text':'5Lit5paH'},{'result':'中文'}),
    ('url_encode',{'text':'a b&中'},{'result':'a+b%26%E4%B8%AD'}),
    ('url_decode',{'text':'a+b%26%E4%B8%AD'},{'result':'a b&中'}),
    ('hex_encode',{'text':'中文'},{'result':'e4b8ade69687'}),
    ('hex_decode',{'hex':'e4 b8 ad e6 96 87'},{'result':'中文'}),
    ('text_hash',{'algorithm':'SHA-256','text':'abc'},{'result':hashlib.sha256(b'abc').hexdigest()}),
    ('text_hash',{'algorithm':'SHA-512','text':'abc','hmacKey':'key'},{'result':hmac.new(b'key',b'abc','sha512').hexdigest()}),
])
def test_java_developer_operation_examples(name,arguments,expected):
    assert ops.REGISTRY[name].func(**arguments)==expected


def test_json_validation_timestamp_uuid_regex_and_limits():
    assert len(ops.REGISTRY)==24
    assert set(ops.REGISTRY)=={'json_format','json_minify','json_validate','json_escape','json_unescape','json_unicode_decode',
        'timestamp_convert','base64_encode','base64_decode','url_encode','url_decode','hex_encode','hex_decode','text_hash',
        'uuid_generate','aes_encrypt','aes_decrypt','regex_test','cert_parse','cert_match','cron_explain','jwt_decode','text_diff','data_convert'}
    assert ops.json_validate('1')['valid']
    assert not ops.json_validate('NaN')['valid']
    invalid=ops.json_validate('{\n"bad": }')
    assert not invalid['valid'] and invalid['line']==2
    value=ops.timestamp_convert('2026-07-21 10:00:00')
    assert value['timezone']=='Asia/Shanghai' and value['dayOfWeek']=='Tuesday'
    assert ops.timestamp_convert(str(value['timestampMillis']))==value
    assert ops.timestamp_convert('2026-07-21T02:00:00Z')['timestampSeconds']==value['timestampSeconds']
    assert all(UUID(value).version==4 for value in ops.uuid_generate(20)['result'])
    match=ops.regex_test('(中)(文)','😀中文')['matches'][0]
    assert match=={'start':2,'end':4,'value':'中文','groups':['中','文']}
    assert ops.regex_test('a','a'*101)['truncated']
    with pytest.raises(TimeoutError): ops.regex_test('(a+)+$','a'*10000+'!')
    for function,args in [(ops.uuid_generate,(21,)),(ops.json_format,('{}',3)),(ops.timestamp_convert,('123',)),
            (ops.json_unescape,('{"a":1}',)),(ops.url_decode,('%XX',)),(ops.hex_decode,('0',))]:
        with pytest.raises((ValueError,TypeError)): function(*args)


@pytest.mark.parametrize('mode',['CBC','ECB','CTR','GCM'])
@pytest.mark.parametrize('output',['base64','hex'])
def test_aes_modes_roundtrip_and_binary_encoding(mode,output):
    arguments={'key':'00112233445566778899aabbccddeeff','keyEncoding':'hex','mode':mode,'outputFormat':output}
    encrypted=ops.aes_encrypt('中文测试',**arguments)
    assert ops.aes_decrypt(encrypted['ciphertext'],iv=encrypted['iv'],**arguments)=={'result':'中文测试'}
    if mode=='GCM':
        changed=bytearray(ops.decode_binary(encrypted['ciphertext'],output)); changed[-1]^=1
        with pytest.raises(Exception): ops.aes_decrypt(ops.encode_binary(changed,output),iv=encrypted['iv'],**arguments)


def test_aes_known_vector_and_invalid_inputs():
    actual=ops.aes_encrypt('Two One Nine Two','Thats my Kung Fu',mode='ECB',padding='NONE',outputFormat='hex')
    assert actual['ciphertext']=='29c3505f571420f6402299b31a02d73a'
    with pytest.raises(ValueError): ops.aes_encrypt('unaligned','Thats my Kung Fu',padding='NONE')
    with pytest.raises(ValueError): ops.aes_encrypt('text','short')
    with pytest.raises(ValueError): ops.aes_decrypt('AAAA','0123456789abcdef')


def test_certificate_chain_csr_and_private_key_pairing_without_disclosure():
    key=ec.generate_private_key(ec.SECP256R1())
    other=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'local.example.test')])
    current=datetime.now(timezone.utc)
    certificate=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(123).not_valid_before(current-timedelta(days=1)).not_valid_after(current+timedelta(days=5))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName('local.example.test')]),critical=False).sign(key,hashes.SHA256()))
    csr=x509.CertificateSigningRequestBuilder().subject_name(name).sign(key,hashes.SHA256())
    cert=certificate.public_bytes(serialization.Encoding.PEM).decode()
    request=csr.public_bytes(serialization.Encoding.PEM).decode()
    private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    wrong=other.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    parsed=ops.cert_parse(cert+request)
    assert len(parsed['certificates'])==len(parsed['csrs'])==1
    result=parsed['certificates'][0]
    assert result['subjectAlternativeNames']==['DNS:local.example.test'] and result['publicKeyAlgorithm']=='EC'
    assert not result['expired'] and 3<=result['daysRemaining']<=5
    assert result['sha256Fingerprint']==certificate.fingerprint(hashes.SHA256()).hex()
    assert ops.cert_match(cert,private)['matched']
    assert not ops.cert_match(cert,wrong)['matched']
    assert private not in str(parsed)+str(ops.cert_match(cert,private))


def test_jwt_claims_are_inspection_only_with_explicit_signature_status():
    secret='synthetic-inspection-key-at-least-32-chars'
    token=jwt.encode({'sub':'test','exp':1,'iat':0},secret,algorithm='HS256')
    assert ops.jwt_decode(token)['signatureStatus']=='NOT_CHECKED'
    decoded=ops.jwt_decode(token,secret)
    assert decoded['expired'] and decoded['signatureStatus']=='VALID' and decoded['subject']=='test'
    assert ops.jwt_decode(token,'wrong')['signatureStatus']=='INVALID'
    unsigned=jwt.encode({'sub':'test'},key='',algorithm='none')
    assert ops.jwt_decode(unsigned)['unsigned']
    assert ops.jwt_decode(unsigned,secret)['signatureStatus']=='UNSUPPORTED_ALG'


def test_cron_six_fields_and_spring_day_conjunction(monkeypatch):
    monkeypatch.setattr(ops,'now',lambda:datetime(2026,1,1,tzinfo=timezone.utc))
    value=ops.cron_explain('0 0 9 * * MON',2)
    assert value['nextTimes']==['2026-01-05 09:00:00','2026-01-12 09:00:00']
    both=ops.cron_explain('0 0 9 1 * MON',1)
    assert both['nextTimes']==['2026-06-01 09:00:00']
    assert ops.cron_explain('0 0 9 L * ?',1)['nextTimes']==['2026-01-31 09:00:00']
    assert ops.cron_explain('0 0 9 L-3 * ?',1)['nextTimes']==['2026-01-28 09:00:00']
    assert ops.cron_explain('0 0 9 LW * ?',1)['nextTimes']==['2026-01-30 09:00:00']
    assert ops.cron_explain('0 0 9 1W * ?',1)['nextTimes']==['2026-01-01 09:00:00']
    assert ops.cron_explain('0 0 9 ? * 5L',1)['nextTimes']==['2026-01-30 09:00:00']
    assert ops.cron_explain('0 0 9 ? * MON#2',1)['nextTimes']==['2026-01-12 09:00:00']
    with pytest.raises(ValueError): ops.cron_explain('* * * * *')


def test_text_diff_data_conversion_and_unsafe_structures():
    diff=ops.text_diff('one\ntwo','one\nthree')
    assert diff['addedLines']==diff['deletedLines']==1
    assert [row['type'] for row in diff['lines']]==['EQUAL','DELETE','INSERT']
    assert diff['lines'][1]['oldLineNo']==2
    assert ops.text_diff(' A ','a',True,True)['identical']
    with pytest.raises(ValueError): ops.text_diff('\n'*1500,'')
    assert json.loads(ops.data_convert('a: 1\nb: true','yaml','json')['result'])=={'a':1,'b':True}
    xml=ops.data_convert('{"a":1,"b":true}','json','xml')['result']
    assert json.loads(ops.data_convert(xml,'xml','json')['result'])=={'a':'1','b':'true'}
    assert json.loads(ops.data_convert('a: 1\n---\na: 2','yaml','json')['result'])=={'a':1}
    with pytest.raises(Exception): ops.data_convert('<!DOCTYPE a [<!ENTITY x SYSTEM "file:///must-not-read">]><a>&x;</a>','xml','json')
    with pytest.raises(ValueError): ops.data_convert('a: &a [*a]','yaml','json')
    with pytest.raises(ValueError): ops.data_convert('[]','json','xml')
