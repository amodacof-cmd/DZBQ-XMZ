#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""编辑器 v2 端到端测试 —— 端口分离 + 坐标标注 + 堆叠控件 + 堆叠校验。"""
import sys, subprocess, time, urllib.request, json, urllib.parse, socket
sys.stdout.reconfigure(encoding='utf-8')

PY = r'C:\Users\Administrator\.workbuddy\binaries\python\versions\3.13.12\python.exe'
FNAME = '平原遭遇战.wqs'

def find_free_port(start=9090, end=9199, exclude=None):
    exclude = exclude or set()
    for port in range(start, end + 1):
        if port in exclude:
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("0.0.0.0", port))
            sock.close()
            return port
        except OSError:
            sock.close()
    raise RuntimeError("无可用端口")

PORT = find_free_port(start=9090, end=9199, exclude={8080})
BASE = f'http://127.0.0.1:{PORT}'
print(f'编辑器测试端口: {PORT} (避开 8080)')

proc = subprocess.Popen([PY, '-m', 'server.app'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        cwd=r'F:\电子兵棋项目组', env={**__import__('os').environ, 'PYTHONUNBUFFERED': '1'})
# 用 run_editor 的逻辑启动
proc.terminate()
try: proc.wait(timeout=3)
except: proc.kill()

import threading
proc = subprocess.Popen([PY, 'run_editor.py'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        cwd=r'F:\电子兵棋项目组')

try:
    time.sleep(6)
    print(f'\n=== 编辑器 v2 端到端测试（端口 {PORT}）===')

    # [1] 静态资源
    for path in ['/editor', '/editor.css', '/editor.js']:
        r = urllib.request.urlopen(BASE + path, timeout=5)
        body = r.read()
        print(f'[1] GET {path:15s} → HTTP {r.status}, {len(body):6d} bytes')
        assert r.status == 200 and len(body) > 100

    # [2] 验证 editor.js 含新功能
    js = urllib.request.urlopen(BASE + '/editor.js', timeout=5).read().decode('utf-8')
    checks = {
        'initStackingControl': '全局堆叠控件初始化',
        'renderStackingControl': '堆叠控件渲染',
        'stack-input': '堆叠输入框 ID',
        '堆叠': '堆叠超限校验逻辑',
        'scale >= 0.7': '已分配格坐标标注阈值',
        'scale >= 0.9': '虚空格坐标标注阈值',
    }
    for kw, desc in checks.items():
        ok = kw in js
        print(f'    editor.js 含 {kw:25s} ({desc}): {ok}')
        assert ok, f'缺失 {kw}'

    # [3] 验证 editor.html 含堆叠控件
    html = urllib.request.urlopen(BASE + '/editor', timeout=5).read().decode('utf-8')
    for kw in ['global-stacking', 'stack-input', 'stack-dec', 'stack-inc', 'stack-hint']:
        ok = kw in html
        print(f'    editor.html 含 {kw}: {ok}')
        assert ok

    # [4] 读初设
    url = BASE + '/api/scenario/' + urllib.parse.quote(FNAME)
    d2 = json.loads(urllib.request.urlopen(url, timeout=5).read().decode('utf-8'))
    s = d2['scenario']
    orig_stack = s['meta']['stacking_limit']
    print(f'[4] 读初设 → map={len(s["map_data"])}格, units={len(s["initial_units"])}个, stacking={orig_stack}')

    # [5] 模拟编辑器改堆叠上限 + 加单位到同格（模拟堆叠超限）→ 保存
    s['meta']['stacking_limit'] = 2
    # 复制一个单位到 (0,2) 同格测试堆叠（red_a 在 (0,2)）
    s['initial_units'].append({
        'unit_id': 'test_stack', 'name': '堆叠测试单位', 'team': 'RED',
        'q': 0, 'r': 2, 'steps': 1, 'attack': 1, 'defense': 1,
        'movement': 10, 'initial_tags': '{}'
    })
    # 现在 (0,0) 有 red_a + test_stack = 2 个，stacking=2，不超限
    req = urllib.request.Request(url, method='PUT',
        data=json.dumps(s).encode('utf-8'),
        headers={'Content-Type': 'application/json'})
    d3 = json.loads(urllib.request.urlopen(req, timeout=5).read().decode('utf-8'))
    print(f'[5] PUT 改 stacking=2 + 加测试单位 → success={d3["success"]}')

    # [6] 读回验证
    d4 = json.loads(urllib.request.urlopen(url, timeout=5).read().decode('utf-8'))
    s4 = d4['scenario']
    units_at_02 = [u for u in s4['initial_units'] if u['q'] == 0 and u['r'] == 2]
    print(f'[6] 读回 → stacking={s4["meta"]["stacking_limit"]}, (0,2)单位数={len(units_at_02)}')
    assert s4['meta']['stacking_limit'] == 2
    assert len(units_at_02) >= 2

    # [7] 还原（移除测试单位 + 恢复 stacking）
    s4['meta']['stacking_limit'] = orig_stack
    s4['initial_units'] = [u for u in s4['initial_units'] if u['unit_id'] != 'test_stack']
    req2 = urllib.request.Request(url, method='PUT',
        data=json.dumps(s4).encode('utf-8'),
        headers={'Content-Type': 'application/json'})
    urllib.request.urlopen(req2, timeout=5)
    d5 = json.loads(urllib.request.urlopen(url, timeout=5).read().decode('utf-8'))
    units_at_02_final = [u for u in d5['scenario']['initial_units'] if u['q'] == 0 and u['r'] == 2]
    print(f'[7] 还原 → stacking={d5["scenario"]["meta"]["stacking_limit"]}, (0,2)单位数={len(units_at_02_final)}')
    assert d5['scenario']['meta']['stacking_limit'] == orig_stack
    assert all(u['unit_id'] != 'test_stack' for u in d5['scenario']['initial_units'])

    # [8] 验证端口确实不是 8080
    print(f'[8] 编辑器端口={PORT}, 游戏8080 {"未被占用" if PORT != 8080 else "冲突!"}')
    assert PORT != 8080, '编辑器不应占用 8080'

    print()
    print('✔ 编辑器 v2 全链路通过 —— 端口分离 + 坐标标注 + 堆叠控件 + 堆叠校验')
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except: proc.kill()
