import json
from pathlib import Path

root = Path(__file__).resolve().parent
methods = {'get', 'post', 'put', 'delete', 'patch'}
lines = ['# Java 版本接口清单', '', '由本地运行的 Java 服务 OpenAPI 自动生成；WebSocket、渠道、未暴露接口和业务行为需另行核对。', '']
for label, name in [('客服服务', 'java-customer-openapi.json'), ('运营管理服务', 'java-admin-openapi.json')]:
    doc = json.loads((root / name).read_text(encoding='utf-8'))
    entries = [(method.upper(), path, op.get('summary', ''), op.get('operationId', '')) for path, operations in doc.get('paths', {}).items() for method, op in operations.items() if method in methods and isinstance(op, dict)]
    lines += [f'## {label}：{len(entries)} 个 HTTP 接口', '', '| 方法 | 路径 | 说明 | operationId |', '|---|---|---|---|']
    for method, path, summary, operation in sorted(entries, key=lambda entry: (entry[1], entry[0])):
        cells = [method, path, summary, operation]
        lines.append('| ' + ' | '.join(str(cell).replace('|', '\\|').replace('\n', ' ') for cell in cells) + ' |')
    lines.append('')
    print(f'{label}: {len(entries)} HTTP operations')
(root / 'Java接口清单.md').write_text('\n'.join(lines), encoding='utf-8')
