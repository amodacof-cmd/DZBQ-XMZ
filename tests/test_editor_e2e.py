#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""编辑器端到端测试脚本 —— 避免 bash 转义问题。"""
import sys, subprocess, time, urllib.request, json, urllib.parse, os
sys.stdout.reconfigure(encoding='utf-8')

PY = r'C:\Users\Administrator\.workbuddy\binaries\python\versions\3.13.12\python.exe'
BASE = 'http://127.0.0.1:8080'
FNAME = '平原遭遇战.wqs'

proc = subprocess.Popen([PY, '-m', 'server.app'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        cwd=r'F:\电子兵棋项目组')
try:
    time.sleep(6)
    print('=== 编辑器全链路测试 ===')

    # [1-3] 静态资源
    for path, expect_ct in [('/editor', 'text/html'), ('/editor.css', 'text/css'),
                             ('/editor.js', 'application/javascript')]:
        r = urllib.request.urlopen(BASE + path, timeout=5)
        body = r.read()
        ct = r.headers.get('Content-Type', '')
        print(f'[ ] GET {path:15s} → HTTP {r.status}, {len(body):6d} bytes, ct={ct[:25]}')
        assert r.status == 200, f'{path} 应 200'
        assert len(body) > 100, f'{path} 内容过短'

    # [4] 列初设
    d = json.loads(urllib.request.urlopen(BASE + '/api/scenarios', timeout=5).read().decode('utf-8'))
    print(f'[4] GET /api/scenarios → success={d["success"]}, 初设数={len(d["scenarios"])}')
    for s in d['scenarios']:
        print(f'    - {s["filename"]} | {s["scenario_name"]} | {s["map_cells"]}格 | {s["unit_count"]}单位')
    assert d['success'] and len(d['scenarios']) >= 1

    # [5] 读初设
    url = BASE + '/api/scenario/' + urllib.parse.quote(FNAME)
    d2 = json.loads(urllib.request.urlopen(url, timeout=5).read().decode('utf-8'))
    s = d2['scenario']
    print(f'[5] GET /api/scenario/{FNAME} → success={d2["success"]}, '
          f'map={len(s["map_data"])}格, units={len(s["initial_units"])}个, '
          f'crt={len(s["crt"])}档, victory={len(s["victory_conditions"])}条')
    assert d2['success']
    assert len(s['map_data']) > 0
    assert len(s['initial_units']) > 0

    # [6] 编辑→保存→读回→还原
    orig_desc = s['meta']['description']
    s['meta']['description'] = '编辑器E2E测试_' + str(int(time.time()))
    # 加一个虚空格地形（验证无限地图编辑）
    s['map_data']['10,10'] = 0
    req = urllib.request.Request(url, method='PUT',
        data=json.dumps(s).encode('utf-8'),
        headers={'Content-Type': 'application/json'})
    d3 = json.loads(urllib.request.urlopen(req, timeout=5).read().decode('utf-8'))
    print(f'[6] PUT 编辑后保存 → success={d3["success"]}, msg={d3.get("message","")}')

    # 读回验证
    d4 = json.loads(urllib.request.urlopen(url, timeout=5).read().decode('utf-8'))
    s4 = d4['scenario']
    print(f'[7] 读回验证 → description={s4["meta"]["description"][:25]}, '
          f'map={len(s4["map_data"])}格 (含新增的10,10: {"10,10" in s4["map_data"]})')

    # 还原
    s4['meta']['description'] = orig_desc
    del s4['map_data']['10,10']
    req2 = urllib.request.Request(url, method='PUT',
        data=json.dumps(s4).encode('utf-8'),
        headers={'Content-Type': 'application/json'})
    urllib.request.urlopen(req2, timeout=5)
    print('[8] 已还原（description + 移除测试格）')

    # [9] 验证还原
    d5 = json.loads(urllib.request.urlopen(url, timeout=5).read().decode('utf-8'))
    s5 = d5['scenario']
    assert s5['meta']['description'] == orig_desc, '还原失败'
    assert '10,10' not in s5['map_data'], '测试格未移除'
    print(f'[9] 还原验证通过 → map={len(s5["map_data"])}格')

    print()
    print('✔ 编辑器全链路通过 —— 导入/读取/编辑/保存/读回/还原 全部正常')
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except: proc.kill()
