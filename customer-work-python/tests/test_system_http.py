from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading

import pytest

from app import system_http as http


@pytest.fixture
def local_http(monkeypatch):
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_args): pass
        def handle_request(self):
            data=self.rfile.read(int(self.headers.get('Content-Length','0')))
            calls.append((self.command,self.path,data,dict(self.headers)))
            if self.path=='/redirect':
                self.send_response(302); self.send_header('Location','http://169.254.169.254/metadata'); self.end_headers()
                return
            body=b'x'*(http.MAX_BODY+100) if self.path=='/large' else json.dumps({'method':self.command,'body':data.decode(),'host':self.headers['Host']}).encode()
            self.send_response(200); self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        do_GET=do_POST=do_PUT=do_DELETE=handle_request
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    monkeypatch.setattr(http,'settings',replace(http.settings,system_tool_http_allowed_hosts='127.0.0.1'))
    try:
        yield f'http://127.0.0.1:{server.server_port}',calls
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=3)


def test_all_five_http_methods_form_encoding_redirect_and_response_limit(local_http):
    origin,calls=local_http
    assert http.http_get(origin+'/get')['statusCode']==200
    assert http.http_post(origin+'/post','{"a":1}')['statusCode']==200
    assert http.http_put(origin+'/put','{"b":2}')['statusCode']==200
    assert http.http_delete(origin+'/delete')['statusCode']==200
    assert http.http_post_form(origin+'/form',{'a':'x y&中','b':2})['statusCode']==200
    assert [call[0] for call in calls]==['GET','POST','PUT','DELETE','POST']
    assert calls[-1][2]==b'a=x+y%26%E4%B8%AD&b=2'
    assert all('Authorization' not in call[3] for call in calls)
    assert calls[1][3]['Content-Type']=='application/json'
    assert calls[-1][3]['Content-Type']=='application/x-www-form-urlencoded'
    redirect=http.http_get(origin+'/redirect')
    assert redirect['statusCode']==302 and redirect['location']=='http://169.254.169.254/metadata'
    assert len(calls)==6  # A redirect never opens the metadata target.
    large=http.http_get(origin+'/large')
    assert large['truncated'] and len(large['body'])==http.MAX_BODY


def test_http_pins_validated_address_preserving_original_host(local_http,monkeypatch):
    origin,calls=local_http
    port=int(origin.rsplit(':',1)[1])
    original=socket.getaddrinfo
    resolutions=[]
    def resolve(host,service,*args,**kwargs):
        resolutions.append(host)
        if host=='pinned.example.test':
            # A second hostname lookup would return an unapproved address.
            address='127.0.0.1' if resolutions.count(host)==1 else '169.254.169.254'
            return original(address,service,*args,**kwargs)
        return original(host,service,*args,**kwargs)
    monkeypatch.setattr(http.socket,'getaddrinfo',resolve)
    monkeypatch.setattr(http,'settings',replace(http.settings,system_tool_http_allowed_hosts='pinned.example.test'))
    response=http.http_get(f'http://pinned.example.test:{port}/pin')
    assert response['statusCode']==200
    assert calls[0][3]['Host']==f'pinned.example.test:{port}'
    assert resolutions.count('pinned.example.test')==1
    assert '127.0.0.1' in resolutions


@pytest.mark.parametrize('address',['127.0.0.1','10.0.0.1','192.168.1.2','169.254.169.254','0.0.0.0','224.0.0.1','::1','::ffff:127.0.0.1'])
def test_default_policy_rejects_internal_or_reserved_answers(monkeypatch,address):
    monkeypatch.setattr(http,'settings',replace(http.settings,system_tool_http_allowed_hosts=''))
    monkeypatch.setattr(http.socket,'getaddrinfo',lambda *_args,**_kwargs:[(socket.AF_INET,socket.SOCK_STREAM,6,'',(address,80))])
    with pytest.raises(http.HttpPolicyError): http.target('http://public-looking.example.test/')


def test_allowlist_never_allows_metadata_mixed_dns_or_host_spoofing(monkeypatch):
    monkeypatch.setattr(http,'settings',replace(http.settings,system_tool_http_allowed_hosts='*.example.test'))
    monkeypatch.setattr(http.socket,'getaddrinfo',lambda *_args,**_kwargs:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('169.254.169.254',80))])
    with pytest.raises(http.HttpPolicyError): http.target('http://api.example.test/')
    with pytest.raises(http.HttpPolicyError): http.target('http://example.test.evil/')
    monkeypatch.setattr(http,'settings',replace(http.settings,system_tool_http_allowed_hosts=''))
    monkeypatch.setattr(http.socket,'getaddrinfo',lambda *_args,**_kwargs:[(socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,80)) for ip in ('93.184.216.34','10.0.0.1')])
    with pytest.raises(http.HttpPolicyError): http.target('https://api.example.test/')
    monkeypatch.setattr(http,'settings',replace(http.settings,system_tool_http_allowed_hosts='local.example.test'))
    monkeypatch.setattr(http.socket,'getaddrinfo',lambda *_args,**_kwargs:[(socket.AF_INET6,socket.SOCK_STREAM,6,'',('::1',80))])
    assert http.target('http://local.example.test/')[-1]==['::1']


@pytest.mark.parametrize('url',['file:///etc/passwd','http://user:pass@example.test/','https://example.test/#fragment','http://example.test\\@127.0.0.1/','https://example.test:0/','https://example.test/\r\nHost:x'])
def test_malformed_urls_are_rejected_before_connecting(url):
    with pytest.raises(http.HttpPolicyError): http.target(url)


def test_protected_headers_large_requests_tls_hostname_and_no_retry(local_http,monkeypatch):
    origin,calls=local_http
    for headers in ({'Host':'other'},{'Content-Length':'1'},{'X-Test':'bad\r\nHeader: x'}):
        with pytest.raises(http.HttpPolicyError): http.http_get(origin,headers)
    with pytest.raises(http.HttpPolicyError): http.http_post(origin,'x'*(http.MAX_REQUEST+1))
    assert calls==[]
    tls=[]
    class CheckedContext:
        def wrap_socket(self,connection,*,server_hostname):
            tls.append(server_hostname)
            raise OSError('synthetic verification failure')
    monkeypatch.setattr(http.ssl,'create_default_context',lambda:CheckedContext())
    result=http.http_post(origin.replace('http:','https:')+'/tls','{}')
    assert tls==['127.0.0.1'] and result['statusCode'] is None
    assert '待核实' in result['error'] and calls==[]
