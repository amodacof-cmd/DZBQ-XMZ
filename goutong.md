# 核心引擎沟通记录（goutong.md）

> 本文件用于跨职责边界沟通：当全栈侧（前端 / 后端 API / IO 层 / UI / 测试）需要核心引擎同事
> 处理算法层面或数据结构扩展时，按下列格式追加条目，等同事回复后再实施。
>
> 条目格式：
> ```
> [YYYY-MM-DD HH:MM] 标题
> 提出人：全栈架构
> 需求描述：……
> 影响文件：……
> 建议方案：……
> 优先级：高 / 中 / 低
> 状态：待回复
> 回复：（留空，等核心引擎同事填写）
> ```

---

[2026-07-20 01:56] 战争迷雾（fog_of_war）真正的视野计算支持

提出人：全栈架构

需求描述：

本轮已在服务端 `server/app.py#build_state_payload` 与前端 `client/app.js#renderChip` 完成 fog_of_war 的「半实现」—— 当 `game_state.game_rules["fog_of_war"] = True` 时，对非当前阵营单位的 `steps / attack / defense / movement / movement_remaining / tags` 字段置 `None`，前端以 `?` 渲染。

但真正的战争迷雾需要核心引擎支持视野计算：

1. 给定当前阵营所有己方单位位置，计算哪些 hex 格处于"可见"状态
2. 视野半径建议基于单位属性（如新增 `Unit.vision_radius`，默认值可设 2，侦察类单位可设 3）
3. 视野计算应考虑地形遮挡（森林/山地可减少视野范围或完全遮挡）
4. 未被视野覆盖的敌方单位应完全不出现在 `engine.get_units()` 返回结果中（或单独标记 `is_visible=False`）
5. 已离开视野的敌方单位是否保留 `last_known_position`（建议作为下一阶段功能）

期望核心引擎提供如下接口（命名可调整）：

```python
# engine/combat.py 或 engine/game.py
def compute_visible_hexes(
    hex_map: HexMap,
    friendly_units: List[Unit],
    terrain_registry: TerrainRegistry,
) -> Set[Tuple[int, int]]:
    """返回当前阵营可见的所有 hex 坐标集合。"""

# 或在 WargameEngine 上
def get_visible_units(self, team: Team) -> List[Unit]:
    """返回该阵营当前可见的所有单位（含己方全部 + 视野内敌方）。"""
```

服务端拿到可见集合后，会自行过滤 `units_data`，未可见单位完全不出现在响应中。

影响文件：

- `engine/core_types.py`（可能扩展 `Unit` 数据结构，新增 `vision_radius` 字段）
- `engine/combat.py` 或 `engine/game.py`（新增视野计算函数）
- `engine/scenario_io.py`（序列化/反序列化 `vision_radius`，向后兼容旧存档）
- `server/app.py`（调用视野接口，过滤响应）
- `client/app.js`（对未可见敌方单位可选渲染"未知敌人?"占位算子）

建议方案：

- `Unit.vision_radius` 默认值 2，向后兼容（旧 `.wqs` 缺该字段时按默认值填充）
- 视野计算用六角格距离 + 简单地形遮挡（如森林减少 1 格视野，山地完全遮挡）
- 暴露 hook `on_visibility_calc` 允许外部覆盖默认视野规则
- 暂不实现 `last_known_position`，留作下一阶段

优先级：中

状态：待回复

回复：
