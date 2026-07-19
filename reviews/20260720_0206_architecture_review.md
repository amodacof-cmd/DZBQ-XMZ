# 架构审查报告 — 2026-07-20 02:06 (Etc/GMT-8)

> 首次自动化巡检 · 范围：engine/ + server/app.py + client/app.js + client/editor.js + tests/

## 1. 本轮审查范围

| 模块 | 文件 | 行数 |
|------|------|------|
| 引擎核心 | engine/core_types.py | 577 |
| 引擎核心 | engine/combat.py | 604 |
| 引擎核心 | engine/game.py | 676 |
| 持久化 | engine/scenario_io.py | 839 |
| 后端 API | server/app.py | 829 |
| 前端 | client/app.js | 1390 |
| 前端 | client/editor.js | 1154 |
| 测试 | tests/test_integration.py | 513 |
| 测试 | tests/test_dual_format.py | 396 |

## 2. 架构亮点（保留勿动）

- **双文件分层架构** (.wqs 模板 / .wqss 存档) 设计清晰，meta.file_type 自动分派 + scenario_id 强校验防误读，是本仓库的招牌特性。
- **DAG 单向依赖**：core_types ← combat ← scenario_io ← game，无循环。
- **钩子系统** (on_turn_start / on_move_attempt / on_combat_post_adjudication) 接口设计干净，留出了 AI/天气/成就的扩展位。
- **状态机** PHASE_ORDER 显式声明，advance_phase 推进语义明确。
- **文件名清洗** (_sanitize_filename / _sanitize_scenario_name) 防路径穿越，安全意识到位。

## 3. 本轮新发现的技术债与 Bug

### 3.1 ★ 核心引擎 Bug（提交 goutong.md 沟通）★ — 撤退算法 score 符号反

**位置**：[engine/combat.py:572](file:///workspace/engine/combat.py#L572) `_find_retreat_hex`

**现象**：守方撤退时优先选 **朝向攻方重心** 的格子，与注释「远离攻方重心」相反。

**根因（已用最小复现脚本验证）**：

```python
score = -(n_vec_q * (def_q - avg_q) + n_vec_r * (def_r - avg_r))
candidates.sort(key=lambda x: x[2], reverse=True)
```

- `def_vec = def - avg`：从攻方重心指向守方的向量。
- `n_vec · def_vec > 0`：候选格在守方同侧（远离攻方重心的方向）。
- `score = -(n_vec · def_vec)`：守方同侧的格子 score 为负。
- `reverse=True` 取最大 score → 优先取 score 最不负的格子 = 朝向攻方重心方向。

**复现**：守方 blue_x @ (4,3)，攻方 red_a @ (1,3)，守方应往东侧 (5,3) 撤退，实际被算法引到西侧 (3,2)。

**影响**：所有 CRT 战斗中触发撤退的场景，守方都会朝攻方方向跑，被围歼概率虚高。

**职责判定**：属核心引擎算法（撤退算法），按协作规则写入 goutong.md，本轮不直接改。

---

### 3.2 前端 Bug — ATTACK 阶段相邻判断用了简化矩形规则

**位置**：[client/app.js:725-727](file:///workspace/client/app.js#L725-L727)

```javascript
const dx = Math.abs(u.q - def.q);
const dy = Math.abs(u.r - def.r);
const adj = (dx === 1 && dy === 0) || (dx === 0 && dy === 1) || (dx === 1 && dy === 1);
```

**现象**：用 `|dq|,|dr| ∈ {(1,0),(0,1),(1,1)}` 判断相邻，对六边形 offset 坐标系不正确。

**反例**：偶数列 (col=2, row=3) 的邻居集是 {(3,3),(3,2),(2,2),(1,2),(1,3),(2,4)}；候选 (3,4) 满足 (dx=1, dy=1) 被判为相邻，但**实际不是邻居**（它在偶数列下方一格）。

**影响**：玩家在 UI 上把"看似相邻但实际不相邻"的单位加入攻击组，提交后被后端 `hex_distance > 1` 拒绝，体验差。后端有兜底，不会数据错乱。

**修复方案（本轮直接修）**：复用文件顶部已有的 `DIRS_EVEN` / `DIRS_ODD` 邻居表，按攻方列奇偶计算六边形邻接。

---

### 3.3 持久化优化记录 — 死代码与重复读取

#### 3.3.1 死代码：`_validate_and_parse_map_data`

**位置**：[engine/scenario_io.py:79-110](file:///workspace/engine/scenario_io.py#L79-L110)

`_validate_and_parse_map_data` 定义后**全仓库零调用**（仅 grep 自身命中），其职责已被 `HexMap.from_dict` + `_parse_hex_key` + `_verify_hex_coord_integrity` 三层覆盖。建议直接删除以减少误导。本轮先记录，待下轮清理（避免本轮改动过多）。

#### 3.3.2 重复 JSON 解析：`action_load` 两次读 .wqss

**位置**：[server/app.py:429-432](file:///workspace/server/app.py#L429-L432)

```python
raw_meta = ScenarioIO.load_savegame(save_path)["meta"]   # 第 1 次读 + 解析
...
self.engine.load_game_from_save(save_path, scenario_dir=self.SCENARIOS_DIR)
# ↑ 内部第 2 次读 + 解析同一个 .wqss
```

同一文件被读两次 + JSON 解析两次 + 打印两次。建议改为：在 `load_game_from_save` 路径外暴露一个轻量 `peek_meta(file_path)` 静态方法只读 meta，或者让 `load_game_from_save` 返回 meta 后由 caller 复用。本轮先记录。

#### 3.3.3 `import json as _json` 散落

`scenario_io.py` 在 `unit_to_template_dict` / `unit_from_template_dict` / `unit_to_runtime_dict` / `apply_runtime_to_unit` 中各写一次 `import json as _json`，而文件顶部已 `import json`。冗余但不影响功能，待下轮清理。

---

## 4. 前端重构记录（候选清单，本轮不动手）

按"超长函数 > 100 行"标准扫描，识别出以下拆分候选：

| 函数 | 文件 | 行数范围 | 估算行数 | 拆分建议 |
|------|------|----------|----------|----------|
| `drawEverything` | app.js | 229-435 | ~200 | 抽出 `drawTerrainLayer` / `drawReachableLayer` / `drawAttackGroupLayer` 三个纯绘制函数 |
| `renderChip` | app.js | 444-584 | ~140 | 抽出 `drawUnitIcon` / `drawCancelButton` |
| `updateUI` | app.js | 1237-1352 | ~115 | 抽出 `updateTopBar` / `updateUnitDetail` / `updateButtons` |
| `drawMap` | editor.js | 453-544 | ~90 | 接近阈值，下轮评估 |
| `initCanvas` | editor.js | 600-699 | ~100 | 临界，下轮评估 |

**全局状态污染**：app.js 顶层有 14 个 `let` 全局变量（state/scale/offsetX/.../cachedReachable/attackGroups 等），紧耦合渲染与交互。建议下轮封装为 `WargameUI` 命名空间对象（不引入构建步骤，保持原生 ES6+）。

## 5. 持久化优化与重构纪律

本轮未对 scenario_io.py / app.py 做修改（保持小步）。识别出的优化项汇总：
- 删 `_validate_and_parse_map_data` 死代码
- 合并 `action_load` 的两次 JSON 读取
- 清理 `import json as _json` 冗余
- `save_legacy_snapshot` 与 `save_scenario_template` 在 `meta` 字段上有 6 行重复（initial_orientation/scenario_name/description/engine_version/format_version），可抽 `_build_meta()` helper

这些都不破坏向后兼容，下轮可一次性清理。

## 6. 新功能调研（本轮只调研，不实施）

参考现代兵棋特性关键词（fog of war / ZOC / supply line / morale / simultaneous turn / AI opponent / replay / stacking limit / command points / hidden movement），结合现有架构契合度：

| 特性 | 契合度 | 改动量 | 备注 |
|------|--------|--------|------|
| **ZOC（区域控制）** | 高 | 中 | GameState.game_rules 已有 `enable_zoc` 开关，留有钩子，最自然接入 |
| **Supply Line（补给线）** | 高 | 中 | TerrainRegistry 已有 "补给线" 地形 id=3，钩子系统可注入"切断补给"逻辑 |
| **Fog of War** | 中 | 高 | game_rules 有开关但前端无渲染层，需大改 client/app.js |
| **Simultaneous Turn** | 低 | 极高 | 现行状态机是 I-GO-U-GO，需重构 PHASE_ORDER，属核心引擎 |

**推荐下轮调研**：ZOC 系统。理由：开关已预留、改动可控、可见效果明显、与现有 CRT/堆叠/撤退算法正交。

## 7. 本轮巡检完成情况

- 审查文件数：9
- 发现 Bug 数：2（核心引擎 1 + 前端 1）
- 修复 Bug 数：1（前端相邻判断）
- 沟通条目数：1（追加到 goutong.md）
- 持久化优化：本轮仅识别，未动手
- 前端重构：本轮仅识别，未动手
