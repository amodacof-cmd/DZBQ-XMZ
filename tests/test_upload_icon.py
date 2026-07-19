#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""单测：_handle_icon_upload 的 multipart 解析（不启动 server）"""
import sys
sys.stdout.reconfigure(encoding='utf-8')

# 直接 import + mock WargameHandler 实例化
from io import BytesIO
from server.app import WargameHandler

# 构造一个 1x1 PNG（最小合法 PNG，67 字节）
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108020000"
    "00907753de0000000c4944415478da6364000100000500010a0d8a"
    "330000000049454e44ae426082"
)

class FakeServer:
    def __init__(self): pass

class FakeHandler(WargameHandler):
    def __init__(self, body, content_type, content_length):
        self._body = body
        self._ct = content_type
        self._cl = content_length
        self.rfile = BytesIO(body)
        self.headers = {
            'Content-Type': content_type,
            'Content-Length': str(content_length),
        }
        self._sent = []
        # 绕过 HTTPServer 初始化
        self.rbufsize = -1
        self.wbufsize = 0
        self.wfile = BytesIO()

    def _send_json(self, code, data):
        import json
        self._sent.append((code, data))
        print(f'  → HTTP {code}: {json.dumps(data, ensure_ascii=False)[:120]}')

# 构造合法 multipart
def build_multipart(filename, content, file_field='file'):
    boundary = '----WargameTestBoundary12345'
    body = (
        f'--{boundary}\r\n'
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
        f'Content-Type: image/png\r\n\r\n'
    ).encode() + content + f'\r\n--{boundary}--\r\n'.encode()
    ct = f'multipart/form-data; boundary={boundary}'
    return body, ct, len(body)

body, ct, cl = build_multipart('test_icon.png', PNG_1X1)
print(f'构造 multipart：{cl} bytes, ct={ct}')
h = FakeHandler(body, ct, cl)
print('[_handle_icon_upload] PNG 测试:')
h._handle_icon_upload()
assert h._sent, '应有响应'
code, data = h._sent[-1]
assert code == 200, f'应 200，实际 {code}: {data}'
assert data.get('success') is True
assert data.get('url', '').startswith('/icons/')
assert data.get('filename', '').endswith('.png')
print(f'  ✔ 上传成功，url={data["url"]}')

# 测试2：过大文件拒绝
big = b'x' * (600 * 1024)  # 600KB
body2, ct2, cl2 = build_multipart('big.png', big)
h2 = FakeHandler(body2, ct2, cl2)
print('\n[_handle_icon_upload] 过大文件测试:')
h2._handle_icon_upload()
code, data = h2._sent[-1]
assert code == 400
assert '过大' in data.get('message', '')
print(f'  ✔ 过大文件被拒: {data["message"]}')

# 测试3：后缀不允许
body3, ct3, cl3 = build_multipart('hack.exe', b'fake')
h3 = FakeHandler(body3, ct3, cl3)
print('\n[_handle_icon_upload] 不支持的后缀测试:')
h3._handle_icon_upload()
code, data = h3._sent[-1]
assert code == 400
assert '不支持' in data.get('message', '')
print(f'  ✔ 不支持后缀被拒')

# 测试4：路径遍历
body4, ct4, cl4 = build_multipart('../../etc/passwd.png', b'fake')
h4 = FakeHandler(body4, ct4, cl4)
print('\n[_handle_icon_upload] 路径遍历测试:')
h4._handle_icon_upload()
code, data = h4._sent[-1]
# 这里后缀是 .png 会通过，但 sanitized filename 会被清洗
# 检查保存的文件名不含 .. 即可
if code == 200:
    fname = data['filename']
    assert '..' not in fname, f'文件名含 ..: {fname}'
    print(f'  ✔ 路径遍历被清洗: {fname}')
else:
    print(f'  → 拒绝: {data}')

# 清理
import os
icons_dir = os.path.join(os.path.dirname(__file__), '..', 'client', 'icons')
if os.path.isdir(icons_dir):
    for f in os.listdir(icons_dir):
        if f.startswith('2026') and 'WargameTest' in f or f.endswith('_test_icon.png'):
            try:
                os.remove(os.path.join(icons_dir, f))
                print(f'  清理: {f}')
            except: pass

print()
print('✔ multipart 解析全部正确（不再依赖已弃用的 cgi）')
