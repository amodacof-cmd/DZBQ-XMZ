# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════════╗
║        剧本构造与生成脚本 (Scenario Builder Script)                  ║
║                                                                      ║
║  ★ 本脚本是「剧本编辑器」的代码雏形 —— 演示如何用 Python 代码        ║
║    构造一个完整的兵棋剧本，并序列化为双文件分层架构:                  ║
║      ● .wqs  —— 初设模板（编辑器主编辑对象，静态定义）              ║
║      ● .wqss —— 存档文件（运行时快照，分层引用来源 .wqs）           ║
║                                                                      ║
║  用法:                                                               ║
║    cd 项目根目录                                                     ║
║    python scripts/build_demo_scenarios.py                            ║
║                                                                      ║
║  产出:                                                               ║
║    scenarios/平原遭遇战.wqs          —— 初设模板                     ║
║    scenarios/平原遭遇战_turn1.wqss   —— 第1回合开局存档              ║
╚══════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

import os
import sys

# ---- Windows 控制台 UTF-8 编码适配（避免 GBK 编码报错） ----
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

# 确保能从项目根导入 engine 包
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from engine.core_types import Team, Unit, Orientation
from engine.combat import VictoryCondition, GameState
from engine.game import WargameEngine


# ============================================================================
# 剧本定义 —— 全平原 23 格 + 4 单位 + 3 胜利条件
# （原 server/app.py 硬编码内容，现提取为数据驱动）
# ============================================================================

SCENARIO_NAME = "平原遭遇战"
SCENARIO_DESC = (
    "5×4 交错列平原战场，红蓝双方各两支单位对抗。"
    "默认剧本，用于演示双文件分层存档架构。"
)
# 身份代码 —— 加载存档时强校验,防止串台
SCENARIO_ID = "PLAINS-AMBUSH-001"

# 5 列交错网格: col 0,2,4 各 5 行; col 1,3 各 4 行 —— 全部平原 (terrain_id=0)
BATTLEFIELD = {
    (0, 0): 0, (0, 1): 0, (0, 2): 0, (0, 3): 0, (0, 4): 0,
    (1, 0): 0, (1, 1): 0, (1, 2): 0, (1, 3): 0,
    (2, 0): 0, (2, 1): 0, (2, 2): 0, (2, 3): 0, (2, 4): 0,
    (3, 0): 0, (3, 1): 0, (3, 2): 0, (3, 3): 0,
    (4, 0): 0, (4, 1): 0, (4, 2): 0, (4, 3): 0, (4, 4): 0,
}

# 初始单位部署 —— 静态属性定义（不含 movement_remaining，由 movement 派生）
INITIAL_UNITS = [
    Unit(unit_id="red_a", name="红方突击队A", team=Team.RED,
         q=0, r=4, steps=3, attack=1, defense=3, movement=10),
    Unit(unit_id="red_b", name="红方装甲营B", team=Team.RED,
         q=0, r=0, steps=4, attack=3, defense=4, movement=10),
    Unit(unit_id="blue_x", name="蓝方守备团X", team=Team.BLUE,
         q=4, r=3, steps=5, attack=2, defense=3, movement=10),
    Unit(unit_id="blue_y", name="蓝方测试兵", team=Team.BLUE,
         q=3, r=1, steps=1, attack=1, defense=1, movement=10),
]

# 胜利条件
VICTORY_CONDITIONS = [
    VictoryCondition(
        condition_type="occupy_hex", beneficiary=Team.RED,
        target_hexes=[(4, 3)],
        description="红方占领蓝方初始格即获胜"),
    VictoryCondition(
        condition_type="eliminate_all", beneficiary=Team.RED,
        description="消灭所有蓝方单位即获胜"),
    VictoryCondition(
        condition_type="eliminate_all", beneficiary=Team.BLUE,
        description="消灭所有红方单位即获胜"),
]


def build_engine() -> WargameEngine:
    """用上述数据驱动构造引擎实例（与原 server/app.py 行为一致）。"""
    engine = WargameEngine()
    engine.initialize_default()
    engine.create_map_from_dict(BATTLEFIELD)
    for unit in INITIAL_UNITS:
        engine.add_unit(unit)
    for vc in VICTORY_CONDITIONS:
        engine.add_victory_condition(vc)
    # 配置初始朝向（默认水平 / 起始红方）
    engine.game_state.orientation = Orientation.HORIZONTAL
    return engine


def main() -> None:
    scenarios_dir = os.path.join(_PROJECT_ROOT, "scenarios")
    saves_dir = os.path.join(_PROJECT_ROOT, "saves")
    os.makedirs(scenarios_dir, exist_ok=True)
    os.makedirs(saves_dir, exist_ok=True)

    template_path = os.path.join(scenarios_dir, f"{SCENARIO_NAME}.wqs")
    savegame_path = os.path.join(saves_dir, f"20260704_225800_开局存档.wqss")

    # ---- 步骤 1: 构造引擎并保存为初设模板 .wqs ----
    print("=" * 60)
    print("【步骤 1】构造引擎 → 保存初设模板 (.wqs)")
    print("=" * 60)
    engine = build_engine()
    engine.save_scenario_template(
        file_path=template_path,
        scenario_name=SCENARIO_NAME,
        description=SCENARIO_DESC,
        starting_team=Team.RED.value,
        scenario_id=SCENARIO_ID,
    )
    print(f"  ✓ 初设模板已生成: {template_path}")

    # ---- 步骤 2: 派生开局存档 .wqss (分层引用初设) ----
    print("\n" + "=" * 60)
    print("【步骤 2】派生开局存档 (.wqss) —— 分层引用初设")
    print("=" * 60)
    # 存档引用初设文件名（加载时据此在 scenarios/ 中查找）
    scenario_ref = f"{SCENARIO_NAME}.wqs"
    engine.save_savegame(
        file_path=savegame_path,
        scenario_id=SCENARIO_ID,
        scenario_ref=scenario_ref,
        save_name="第1回合 红方移动阶段（开局）",
        description="开局快照，单位均为初始部署态，无任何行动。",
    )
    print(f"  ✓ 存档已生成: {savegame_path}")
    print(f"    (scenario_ref → {scenario_ref})")

    # ---- 步骤 3: 摘要输出 ----
    print("\n" + "=" * 60)
    print("【摘要】双文件分层架构产物")
    print("=" * 60)
    print(f"  初设模板: {os.path.relpath(template_path, _PROJECT_ROOT)}")
    print(f"    file_type = wqs_scenario")
    print(f"    地形种类: {len(engine.terrain_registry.all_ids())}")
    print(f"    地图格数: {len(engine.hex_map.all_hexes())}")
    print(f"    初始单位: {len(engine.units)}")
    print(f"    胜利条件: {len(engine.victory_conditions)}")
    print(f"  存档文件: {os.path.relpath(savegame_path, _PROJECT_ROOT)}")
    print(f"    file_type = wqss_savegame")
    print(f"    scenario_ref = {scenario_ref}")
    print(f"    回合/阵营/阶段: {engine.game_state.turn_number} / "
          f"{engine.game_state.current_team.value} / "
          f"{engine.game_state.current_phase.value}")
    print("\n  ✔ 双文件生成完成。后续编辑器只需编辑 .wqs 即可。")


if __name__ == "__main__":
    main()
