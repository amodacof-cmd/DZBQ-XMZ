# 架构巡检记录 · 20260720_0150

## 审查范围

本轮通读以下关键文件（共 9 个）：

| 文件 | 行数 | 关注点 |
| --- | --- | --- |
| engine/core_types.py | 577 | 六边形数学、Unit/Team/Phase 数据结构 |
| engine/combat.py | 604 | CRT 裁决、状态机、Dijkstra 寻路 |
| engine/game.py | 676 | 引擎门面、钩子系统 |
| engine/scenario_io.py | 839 | 双文件分层 .wqs/.wqss 序列化 |
| server/app.py | 829 | REST API + GameSession |
| client/app.js | 1390 | 战场指挥台前端 |
| client/editor.js | 1154 | 编辑器前端 |
| client/index.html | 62 | 入口页结构 |
| tests/test_integration.py / test_dual_format.py | — | 回归测试基线 |

测试基线：`python tests/test_integration.py` ✓ / `python tests/test_dual_format.py` 55/55 ✓

## 本轮新发现的技术债

### A. 前端全局状态过多（紧耦合）

- `client/app.js` 顶部约 15+ 个 `let` 全局变量（state/scale/offsetX/offsetY/hoveredHex/dirty/localSelectedUnitId/attackGroups/currentGroupIdx/cachedReachable/chipClickTargets/animUnitId/animFrom/animTo/animT/animPathLine/stackAnimUnitId/stackAnimT/...）。
- `client/editor.js` 同样有 scenario/filename/dirty/activeModule/scale/offsetX/offsetY/canvas/ctx/hoveredHex/selectedHex/brushTerrainId/isPanning/panSX/panSY 等。
- 现状下任何渲染/交互函数都直接读写这些全局，难以拆分为可测试模块。
- 解耦建议：将相关变量聚合为 namespaced object（如 `const ViewState = {...}` / `const Interaction = {...}`），再分模块拆分。本轮先记录，留待后续 UI 组件化重构轮次处理。

### B. 长函数

- `client/app.js` 的 `drawEverything` 约 200 行，混合了清屏 / 地形层 / 动画矢量 / 选中准星 / 算子层 / SOLO 标识 / 连接遮罩 6 类职责。
- `client/editor.js` 的 `drawMap` 约 90 行，循环里嵌套多层条件。
- 建议：按"层"拆分为 `drawTerrainLayer / drawAnimationLayer / drawUnitsLayer / drawOverlayLayer` 等子函数，主函数只负责调度。

### C. scenario_io.py 局部重复导入

- 文件顶部已 `import json`（line 31），但 `unit_to_template_dict` / `unit_from_template_dict` / `unit_to_runtime_dict` / `apply_runtime_to_unit` 4 个函数内部又各自 `import json as _json`，是历史遗留冗余。
- 顶部 import core_types 时漏导 Team，导致 line 231 出现"迟到导入"，破坏阅读流。
- 均为非算法层面的 IO/整理工作，可在 IO 层自主处理（本轮已修复，见下方"持久化优化记录"）。

### D. server/app.py 的 _create_engine_legacy 硬编码 fallback

- 当 `scenarios/平原遭遇战.wqs` 缺失时回退到硬编码 5×4 战场，与"数据驱动、严禁硬编码"的项目原则相悖。
- 仅在最小部署场景下兜底用，保留可接受，但应在日志中加 WARN 标记。

### E. editor.js 的 openImportModal 状态变量误用（已记为 bug）

- line 1023-1024 使用未声明的 `currentFileName` / `isDirty`，应是 `filename` / `dirty`。
- 详见 `fixes/20260720_0150_editor_import_undefined_vars.md`。

## 持久化优化记录

### 优化 1：清理 scenario_io.py 局部 `import json as _json` 冗余

- 移除 4 个函数内的局部 `import json as _json`，统一使用顶部已存在的 `import json`。
- 顶部 `from engine.core_types import ...` 一次性把 `Team` 也导入，删除 line 231 的迟到导入。
- 单元运行行为不变（Python 模块缓存使两种写法等价），仅是阅读流和习惯统一。
- 验证：`python tests/test_integration.py` ✓ / `python tests/test_dual_format.py` 55/55 ✓

## 前端重构记录

本轮未做前端模块拆分，留待下一轮从"地图渲染层"切入。

## 新功能记录

### fog_of_war 半实现（详见 features/20260720_0156_fog_of_war.md）

- 调研：现代兵棋普遍将信息不对称作为核心机制（fog of war / hidden movement / ZOC / LOS）
- 现状：`engine/core_types.py` 中 `game_rules.fog_of_war` 字段已存在但未接线，前端永远拿到完整状态
- 本轮自主实施（不涉及核心引擎算法）：
  - `server/app.py#build_state_payload` 末尾增加 `fog_of_war` 遮蔽分支
  - 新增静态方法 `_mask_enemy_units`：敌方单位 `steps/attack/defense/movement/movement_remaining/tags` 置 `None`
  - `game_state` 输出新增 `game_rules` 字段（之前缺失，前端无法读取规则开关）
  - `client/app.js#renderChip` 5 处数值渲染加 `== null ? '?' : ...` 三元
- 真正的视野计算（哪些 hex 可见、未见的单位完全隐藏）属核心引擎职责 → 已写入 [goutong.md](file:///workspace/goutong.md) 待同事回复
- 验证：`python tests/test_integration.py` ✓ / `python tests/test_dual_format.py` 55/55 ✓ / `node --check client/app.js && node --check client/editor.js` JS_OK

## 沟通条目记录

本轮向 `/workspace/goutong.md` 追加 1 条核心引擎沟通条目：

- [2026-07-20 01:56] 战争迷雾（fog_of_war）真正的视野计算支持 —— 优先级：中，状态：待回复
