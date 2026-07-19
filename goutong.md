# goutong.md — 全栈 ↔ 核心引擎沟通日志

> 此文件用于"全栈侧"与"核心引擎侧"协同记录需要核心引擎同事处理的修改请求。
> 全栈侧自主范围：前端、后端 API、scenario_io.py 的 IO 层、UI、测试。
> 核心引擎侧负责：engine/core_types.py / combat.py / game.py 中纯算法部分（六边形数学、CRT 裁决、Dijkstra 寻路、状态机核心、单位/地形数据结构定义）。

---

## [2026-07-20 02:06] 撤退算法 `_find_retreat_hex` 的 score 符号反了

- **提出人**：全栈架构巡检（自动化）
- **需求描述**：
  `Adjudicator._find_retreat_hex`（engine/combat.py:526-592）按"远离攻方重心"为守方选择撤退格，但实际计算出的 score 排序方向相反，导致守方优先撤向 **朝向** 攻方重心的格子，与注释承诺相反。

  原代码：
  ```python
  # engine/combat.py:566-574
  candidates: List[Tuple[int, int, float]] = []
  for nq, nr in hex_neighbors(def_q, def_r):
      if not self.hex_map.has_hex(nq, nr):
          continue
      n_vec_q = nq - avg_q
      n_vec_r = nr - avg_r
      score = -(n_vec_q * (def_q - avg_q) + n_vec_r * (def_r - avg_r))
      candidates.append((nq, nr, score))
  candidates.sort(key=lambda x: x[2], reverse=True)
  ```

  推导：
  - `def_vec = (def_q - avg_q, def_r - avg_r)` 是从攻方重心指向守方的向量。
  - `n_vec · def_vec > 0` 表示候选格 n 在守方同侧（远离攻方重心的方向），是我们想要的。
  - `score = -(n_vec · def_vec)` 把这个量取负，同侧 score 为负。
  - `reverse=True` 排序后取最大 score → 优先选 score 最不负的格子 = `n_vec · def_vec` 最负的格子 = n 在 def 反方向（朝向攻方重心方向）。

- **最小复现脚本**（已跑通验证 bug 存在）：
  ```python
  from engine.core_types import Team, Unit, TerrainRegistry, HexMap, create_default_terrain_registry
  from engine.combat import Adjudicator, create_default_crt
  reg = create_default_terrain_registry()
  m = HexMap(reg)
  for (q,r) in [(0,0),(1,0),(2,0),(3,0),(4,0),(5,0),
                (0,1),(1,1),(2,1),(3,1),(4,1),(5,1),
                (0,2),(1,2),(2,2),(3,2),(4,2),(5,2),
                (0,3),(1,3),(2,3),(3,3),(4,3),(5,3),
                (0,4),(1,4),(2,4),(3,4),(4,4),(5,4)]:
      m.set_terrain(q,r,0)
  attacker = Unit('red_a','红A',Team.RED,q=1,r=3,steps=3,attack=4,defense=3,movement=2)
  defender = Unit('blue_x','蓝X',Team.BLUE,q=4,r=3,steps=4,attack=2,defense=3,movement=2)
  adj = Adjudicator(m, create_default_crt())
  ret = adj._find_retreat_hex(defender, [attacker], [attacker, defender], stacking_limit=1)
  # 期望：(5,3) 或 (5,2) —— 远离攻方重心 (1,3) 的东侧
  # 实际：(3,2) —— 朝向攻方重心的西侧，bug 确认
  ```

- **影响文件**：
  - engine/combat.py（核心算法，请同事修）
  - tests/test_integration.py（步骤 4 中 blue_x 退到 (3,2) 是 bug 的体现，当前测试只校验"重载一致"未校验"方向正确"，修复后该位置会变化，需同步更新测试断言）
  - tests/test_dual_format.py（同上）
- **建议方案**：
  方案 A（最小改动，推荐）：把 `score = -(n_vec_q * (def_q - avg_q) + n_vec_r * (def_r - avg_r))` 改为 `score = (n_vec_q * (def_q - avg_q) + n_vec_r * (def_r - avg_r))`（去掉负号），保持 `reverse=True`。这样同侧格子 score 为正且最大者优先。
  方案 B：保留负号但把排序改为 `reverse=False`（升序），语义等价于方案 A 但更易混淆。

  另注：测试 test_integration.py 步骤 4 中记录的 `saved_positions = {u.unit_id: (u.q, u.r) for u in engine.units}` 是动态读出来的，不依赖具体撤退位置，故修复后该测试仍会通过；但如果有任何测试硬编码了 "blue_x 应在 (3,2)"，需要同步改成 (2,3) 或其他正确格。

- **优先级**：高（影响所有触发撤退的战斗，让守方"自杀式"撤向攻方）
- **状态**：待核心引擎同事处理
- **回复**：（留空）
