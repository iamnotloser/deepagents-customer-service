import csv
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = Path(r'D:\AI_project\customer_work_clone')
METHODS = {'get', 'post', 'put', 'patch', 'delete'}

def write_csv(name, fields, rows):
    with (HERE / name).open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)

def short_schema(obj):
    if not isinstance(obj, dict):
        return ''
    if '$ref' in obj:
        return obj['$ref'].rsplit('/', 1)[-1]
    if obj.get('type') == 'array':
        return '数组<' + short_schema(obj.get('items', {})) + '>'
    return obj.get('type', '')

api_rows = []
for prefix, service, filename in [('C', '客服后端', 'java-customer-openapi.json'), ('A', '运营后台', 'java-admin-openapi.json')]:
    data = json.loads((HERE / filename).read_text(encoding='utf-8'))
    operations = [(path, method, val, node) for path, node in data.get('paths', {}).items() for method, val in node.items() if method in METHODS and isinstance(val, dict)]
    for index, (path, method, op, path_node) in enumerate(sorted(operations), 1):
        params = path_node.get('parameters', []) + op.get('parameters', [])
        parameter_desc = '; '.join(f"{p.get('in','')}:{p.get('name','')}{'*' if p.get('required') else ''}" for p in params if isinstance(p, dict) and p.get('name'))
        body = op.get('requestBody', {})
        contents = body.get('content', {}) if isinstance(body, dict) else {}
        body_desc = '; '.join(f'{kind}:{short_schema(v.get("schema", {}))}' for kind, v in contents.items() if isinstance(v, dict))
        responses = op.get('responses', {})
        success = '; '.join(f'{status}:{short_schema(media.get("schema", {}))}' for status, details in responses.items() if isinstance(details, dict) for media in details.get('content', {}).values() if isinstance(media, dict))
        api_rows.append({'编号': f'{prefix}-API-{index:03d}', '服务': service, '方法': method.upper(), '路径': path, '功能说明': op.get('summary', ''), '标签': ', '.join(op.get('tags', [])), '操作标识': op.get('operationId', ''), '参数（*必填）': parameter_desc, '请求体类型': body_desc, '响应类型': success, 'Java依据': '运行时 OpenAPI；业务行为未逐项验证', '目标': '接口及业务行为对齐', 'Python状态': '未开始', '差异及验证': '待核对鉴权、边界、字段、错误和回归'})
write_csv('接口逐项对照.csv', ['编号', '服务', '方法', '路径', '功能说明', '标签', '操作标识', '参数（*必填）', '请求体类型', '响应类型', 'Java依据', '目标', 'Python状态', '差异及验证'], api_rows)

raw = (SOURCE / 'customer-admin-web/src/layouts/pagePresentation.ts').read_text(encoding='utf-8')
matches = re.findall(r"'([^']+)':\s*\{\s*eyebrow:\s*'[^']*',\s*title:\s*'([^']*)',\s*description:\s*'([^']*)'", raw, re.S)
page_rows = [{'编号': f'ADMIN-PAGE-{i:03d}', '页面': title, '路由': path, 'Java页面用途': desc, '目标': '保留现有后台页面和操作；兼容原接口', 'Java验证状态': '源码已登记；运行交互待验证', 'Python状态': '未开始', '验收': '权限、页面、数据、操作、错误、接口'} for i, (path, title, desc) in enumerate(matches, 1)]
write_csv('运营后台页面对照.csv', ['编号', '页面', '路由', 'Java页面用途', '目标', 'Java验证状态', 'Python状态', '验收'], page_rows)

front = (SOURCE / 'customer-work-app/src/router/index.ts').read_text(encoding='utf-8')
userpages = re.findall(r"path:\s*'([^']+)'\s*,\s*name:\s*'([^']+)'\s*,\s*component:\s*\(\)\s*=>\s*import\('([^']+)'\)", front)
rows = [{'编号': f'USER-PAGE-{i:03d}', '页面名': name, '路由': path, 'Java前端组件': component, '目标': '保留移动端功能；新增电脑宽屏适配', 'Java验证状态': '路由源码已登记；交互待验证', 'Python状态': '未开始', '验收': '手机与电脑布局、业务操作、无横向溢出、原功能回归'} for i, (path, name, component) in enumerate(userpages, 1)]
write_csv('用户端页面对照.csv', ['编号', '页面名', '路由', 'Java前端组件', '目标', 'Java验证状态', 'Python状态', '验收'], rows)
print(f'接口 {len(api_rows)}；后台已登记页面 {len(page_rows)}；用户路由页面 {len(rows)}')
print('后台首页、登录、工作区和动态菜单须单独盘点；接口文档不覆盖 WebSocket 或所有运行行为。')
