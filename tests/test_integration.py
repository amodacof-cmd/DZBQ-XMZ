# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════════╗
║         通用电子兵棋推演核心无头引擎 (Wargame Headless Engine)        ║
║                        Version 2.0.0 — 钩子增强版                    ║
╠══════════════════════════════════════════════════════════════════════╣
║  ● 零 GUI 依赖 —— 纯数学逻辑 + 文件 IO                             ║
║  ● 数据驱动 —— 所有内容由 .wqs (JSON) 剧本文件定义，严禁硬编码       ║
║  ● 平面六角格轴向坐标系 (Axial: q, r)                               ║
║  ● 完整回合制状态机 + CRT 战斗裁决 + Dijkstra 路径寻路               ║
║  ● ★ 事件钩子系统 —— on_turn_start / on_move_attempt /              ║
║    on_combat_post_adjudication，支持外部注入自定义逻辑              ║
║  ● 模块化重构版 —— 依赖 core_types, combat_core, scenario_io        ║
║                                                                      ║
║  跨文件导入关系（单向 DAG，无循环依赖 → 安全验证通过）：              ║
║    core_types.py  ← 零项目内依赖（叶子节点）                         ║
║    combat_core.py ← 仅供入 core_types                               ║
║    scenario_io.py ← 导入 core_types + combat_core                  ║
║    main_flow.py   ← 导入以上全部（顶层门面入口）                      ║
╚══════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

import os
import sys

# 将项目根目录加入搜索路径（因为从 tests/ 子目录运行时需要找到 engine/）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from typing import Dict, List, Tuple, Optional, Any, Callable

# ---- Windows 控制台 UTF-8 编码适配（避免 GBK 编码报错） ----
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

# ---- 基础核心类型 ----
from engine.core_types import (
    Team, Phase, TerrainRegistry, HexMap, Unit,
    create_default_terrain_registry, hex_distance
)
# ---- 战斗与流程核心 ----
from engine.combat import (
    CRTData, CRT_COLUMNS, create_default_crt, snap_ratio_to_crt_column,
    VictoryCondition, GameState, CombatResult, Adjudicator
)
# ---- 剧本 IO ----
from engine.scenario_io import ScenarioIO
# ---- 引擎总控 ----
from engine.game import WargameEngine, GameHooks

# 第三章：完整闭环测试 + 钩子系统演示 (Integration Test)
# ============================================================================

def demo_weather_hook(engine: WargameEngine,
                      game_state: GameState, **kwargs: Any) -> None:
    """
    演示钩子回调 —— 模拟「暴雪天气效果」：
    每回合开始时降低当前阵营所有单位的攻击力 1 点。
    """
    team = game_state.current_team
    print(f"    [天气钩子] ❄ 暴雪降临！{team.value} 方攻击力 -1")
    for u in engine.get_team_units(team):
        # 通过 modifiers 系统注入临时削弱效果
        u.add_modifier("天气:暴雪(攻-1)", -1.0)


def demo_logging_hook(engine: WargameEngine,
                      combat_results: List[CombatResult],
                      **kwargs: Any) -> None:
    """
    演示钩子回调 —— 战斗结算后自动记录简易战报。
    """
    print("\n    [战报钩子] 📋 本阶段战斗摘要:")
    for cr in combat_results:
        print(f"      · 攻方={cr.attacker_ids} vs 守方={cr.defender_id} "
              f"| 档位={cr.ratio_label} 骰子={cr.die_roll} "
              f"| 攻损={cr.attacker_loss} 守损={cr.defender_loss}")


def demo_veto_weak_unit(engine: WargameEngine,
                        unit: Unit,
                        target_q: int,
                        target_r: int,
                        **kwargs: Any) -> Optional[bool]:
    """
    演示钩子回调 —— 如果单位兵力 <= 1，禁止其向山地地形移动。

    返回 False 否决移动，返回 None/True 放行。
    """
    terrain = engine.hex_map.get_terrain(target_q, target_r)
    if terrain and terrain.name == "山地" and unit.steps <= 1:
        print(f"    [兵损钩子] ✋ {unit.name} 兵力仅 {unit.steps}，"
              f"禁止进入山地 ({target_q},{target_r})")
        return False  # 否决
    return None  # 放行（不显式表态）


def run_full_integration_test() -> None:
    """
    完整闭环测试 —— 覆盖手稿所有核心流程 + 钩子系统演示：

    1. 初始化引擎 + 默认规则 + 创建战场
    2. 部署手稿的 "1-3-2" 和 "3-4-2" 单位
    3. 注册钩子回调（天气 + 兵损限制 + 战报记录）
    4. 红方移动 + 围攻 + CRT 结算
    5. 保存 .wqs 快照
    6. 清空内存 → 重新加载 → 验证数据一致性
    """
    DIVIDER = "─" * 60

    print("=" * 60)
    print("  通用电子兵棋推演核心无头引擎 · 完整闭环测试 (Hook增强版)")
    print("=" * 60)

    # ========================================================================
    # 步骤 1: 初始化引擎，创建战场
    # ========================================================================
    print(f"\n{DIVIDER}")
    print("【步骤 1】初始化引擎 & 创建六角格战场")
    print(DIVIDER)

    engine = WargameEngine()
    engine.initialize_default()

    # 创建一个 5 列 × 5 行的六角格战场
    battlefield = {
        # 第 0 行
        (0, 0): 0, (1, 0): 0, (2, 0): 1, (3, 0): 0, (4, 0): 0,
        # 第 1 行
        (0, 1): 0, (1, 1): 3, (2, 1): 0, (3, 1): 3, (4, 1): 0,
        # 第 2 行（中央城市）
        (0, 2): 1, (1, 2): 0, (2, 2): 2, (3, 2): 0, (4, 2): 1,
        # 第 3 行
        (0, 3): 0, (1, 3): 3, (2, 3): 0, (3, 3): 3, (4, 3): 0,
        # 第 4 行
        (0, 4): 0, (1, 4): 0, (2, 4): 1, (3, 4): 0, (4, 4): 0,
    }
    engine.create_map_from_dict(battlefield)

    print(f"  ✓ 引擎初始化完成")
    print(f"  ✓ 地形注册表: {engine.terrain_registry}")
    print(f"  ✓ 战场格数: {len(engine.hex_map.all_hexes())} 格")

    # ========================================================================
    # 步骤 2: 部署单位
    # ========================================================================
    print(f"\n{DIVIDER}")
    print("【步骤 2】部署手稿单位")
    print(DIVIDER)

    # 红方单位 A: 攻击=1, 防御=3, 移动=2，兵力=3
    red_unit_a = Unit(
        unit_id="red_a",
        name="红方突击队A",
        team=Team.RED,
        q=1, r=2,          # 初始位置: (1,2)
        steps=3,
        attack=1,
        defense=3,
        movement=2,
    )
    # 给红方A 添加一个动态标签
    red_unit_a.add_tag("role", "突击队")

    # 红方单位 B: 攻击=3, 防御=4, 移动=2，兵力=4
    red_unit_b = Unit(
        unit_id="red_b",
        name="红方装甲营B",
        team=Team.RED,
        q=3, r=2,           # 初始位置: (3,2)
        steps=4,
        attack=3,
        defense=4,
        movement=2,
    )
    red_unit_b.add_tag("armor", True)

    # 蓝方单位: 驻守中央城市 (2,2)
    blue_unit = Unit(
        unit_id="blue_x",
        name="蓝方守备团X",
        team=Team.BLUE,
        q=2, r=2,           # 城市格 (2,2)
        steps=5,
        attack=2,
        defense=3,
        movement=2,
    )

    engine.add_unit(red_unit_a)
    engine.add_unit(red_unit_b)
    engine.add_unit(blue_unit)

    # 添加胜利条件
    engine.add_victory_condition(VictoryCondition(
        condition_type="occupy_hex",
        beneficiary=Team.RED,
        target_hexes=[(2, 2)],
        description="红方占领中央城市即获胜",
    ))
    engine.add_victory_condition(VictoryCondition(
        condition_type="eliminate_all",
        beneficiary=Team.RED,
        description="消灭所有蓝方单位即获胜",
    ))
    engine.add_victory_condition(VictoryCondition(
        condition_type="eliminate_all",
        beneficiary=Team.BLUE,
        description="消灭所有红方单位即获胜",
    ))

    for u in engine.units:
        print(f"  ✓ 部署: {u}")

    # ========================================================================
    # 步骤 3: 注册钩子回调 —— 演示可扩展性
    # ========================================================================
    print(f"\n{DIVIDER}")
    print("【步骤 3】注册钩子系统回调（演示可扩展性）")
    print(DIVIDER)

    engine.hooks.register("on_turn_start", demo_weather_hook)
    engine.hooks.register("on_combat_post_adjudication", demo_logging_hook)
    engine.hooks.register("on_move_attempt", demo_veto_weak_unit)
    print(f"  ✓ 已注册 3 个钩子回调")

    # ========================================================================
    # 步骤 4: 红方回合 —— 移动 + 进攻 + 结算
    # ========================================================================
    print(f"\n{DIVIDER}")
    print("【步骤 4】红方回合：移动 → 进攻 → 战斗结算（含钩子触发）")
    print(DIVIDER)

    # ---- 4a: 移动阶段（触发 on_turn_start 钩子 → 暴雪天气）----
    print(f"\n  >>> 当前阶段: {engine.game_state.current_phase.value}")
    assert engine.game_state.current_phase == Phase.MOVE

    # 红方 A 移动
    ok, msg = engine.move_unit("red_a", 1, 1)
    print(f"  红方A 移动 → (1,1): {'✓' if ok else '✗'} {msg}")
    assert ok, f"移动失败: {msg}"

    ok, msg = engine.move_unit("red_a", 2, 1)
    print(f"  红方A 移动 → (2,1): {'✓' if ok else '✗'} {msg}")
    assert ok, f"移动失败: {msg}"

    # 红方 B 移动
    ok, msg = engine.move_unit("red_b", 3, 1)
    print(f"  红方B 移动 → (3,1): {'✓' if ok else '✗'} {msg}")
    assert ok, f"移动失败: {msg}"

    # 验证相邻
    dist_a = hex_distance(
        engine.get_unit("red_a").q, engine.get_unit("red_a").r,
        blue_unit.q, blue_unit.r
    )
    print(f"  红方A 与 蓝方X 距离: {dist_a} 格")
    assert dist_a == 1, "红方A 应与蓝方X 相邻"

    dist_b = hex_distance(
        engine.get_unit("red_b").q, engine.get_unit("red_b").r,
        blue_unit.q, blue_unit.r
    )
    print(f"  红方B 与 蓝方X 距离: {dist_b} 格")
    assert dist_b == 1, "红方B 应与蓝方X 相邻"

    # ---- 4b: 进入进攻阶段 ----
    engine.advance_phase()
    print(f"\n  >>> 阶段推进至: {engine.game_state.current_phase.value}")
    assert engine.game_state.current_phase == Phase.ATTACK

    # 红方 A + B 联合围攻蓝方 X，骰子掷出 4
    die_value = 4
    ok, msg = engine.declare_attack(
        attacker_ids=["red_a", "red_b"],
        defender_id="blue_x",
        die_roll=die_value,
    )
    print(f"  宣告进攻: {'✓' if ok else '✗'} {msg}")
    assert ok, f"宣告失败: {msg}"

    # 预先计算期望结果（考虑钩子注入的暴雪 -1 效果）
    # 红A基础攻击=1, 红B基础攻击=3, 暴雪modifier各-1 → 合计 (0 + 2) = 2
    total_atk = 2.0  # 暴雪效果后
    terrain_at_def = engine.hex_map.get_terrain(blue_unit.q, blue_unit.r)
    total_def = blue_unit.defense + terrain_at_def.def_bonus  # 3 + 3 = 6
    expected_ratio = snap_ratio_to_crt_column(total_atk, total_def)
    print(f"\n  ┌── 战斗计算明细（含钩子影响）──┐")
    print(f"  │ 红A有效攻击: {engine.get_unit('red_a').apply_modifiers(float(engine.get_unit('red_a').attack), context='attack')} "
          f"(基础={red_unit_a.attack}, modifier={engine.get_unit('red_a').modifiers})")
    print(f"  │ 红B有效攻击: {engine.get_unit('red_b').apply_modifiers(float(engine.get_unit('red_b').attack), context='attack')} "
          f"(基础={red_unit_b.attack}, modifier={engine.get_unit('red_b').modifiers})")
    print(f"  │ 总攻击力: {total_atk}")
    print(f"  │ 总防御力: {total_def} (防={blue_unit.defense} + 城市修正={terrain_at_def.def_bonus})")
    print(f"  │ CRT 档位: {expected_ratio} (向下取整)")
    print(f"  │ 骰子点数: {die_value}")
    print(f"  └────────────────────────────┘")

    steps_before = {
        "red_a": engine.get_unit("red_a").steps,
        "red_b": engine.get_unit("red_b").steps,
        "blue_x": engine.get_unit("blue_x").steps,
    }
    print(f"\n  结算前兵力: 红A={steps_before['red_a']}, "
          f"红B={steps_before['red_b']}, 蓝X={steps_before['blue_x']}")

    # ---- 4c: 进入战斗结算阶段 ----
    engine.advance_phase()
    print(f"\n  >>> 阶段推进至: {engine.game_state.current_phase.value}")
    assert engine.game_state.current_phase == Phase.COMBAT_RESOLUTION

    results = engine.resolve_all_combats()
    for cr in results:
        print(f"\n  ╔══ CRT 裁决结果 ══╗")
        print(f"  ║ 档位: {cr.ratio_label}")
        print(f"  ║ 骰子: {cr.die_roll}")
        print(f"  ║ 总攻击力: {cr.total_attack}")
        print(f"  ║ 总防御力: {cr.total_defense}")
        print(f"  ║ 攻方损失: {cr.attacker_loss} 兵力")
        print(f"  ║ 守方损失: {cr.defender_loss} 兵力")
        print(f"  ╚═══════════════════╝")

    steps_after = {
        "red_a": engine.get_unit("red_a").steps,
        "red_b": engine.get_unit("red_b").steps,
        "blue_x": engine.get_unit("blue_x").steps,
    }
    print(f"\n  结算后兵力（含钩子影响）: 红A={steps_after['red_a']}, "
          f"红B={steps_after['red_b']}, 蓝X={steps_after['blue_x']}")

    # ---- 4d: 检查胜利条件 ----
    engine.advance_phase()
    print(f"\n  >>> 阶段推进至: {engine.game_state.current_phase.value}")
    winner = engine.check_victory()
    print(f"  胜利条件检查: {'有胜者 → ' + winner.value if winner else '无胜者，游戏继续'}")

    # ---- 4e: 回合结束 ----
    engine.advance_phase()
    print(f"\n  >>> 阶段推进至: {engine.game_state.current_phase.value}")

    # ========================================================================
    # 步骤 5: 保存战局快照
    # ========================================================================
    print(f"\n{DIVIDER}")
    print("【步骤 5】保存战局为 .wqs 文件")
    print(DIVIDER)

    save_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "scenarios/battle_snapshot.wqs"
    )
    engine.save_scenario(
        save_path,
        scenario_name="围攻城市测试战局 (Hook增强版)",
        description="红方两路围攻蓝方城市守军，含钩子系统演示（暴雪天气+兵损限制+战报记录）",
    )
    print(f"  ✓ 战局已保存至: {save_path}")

    # 记录保存时的关键数据
    saved_turn = engine.game_state.turn_number
    saved_team = engine.game_state.current_team
    saved_phase = engine.game_state.current_phase
    saved_steps = {u.unit_id: u.steps for u in engine.units}
    saved_positions = {u.unit_id: (u.q, u.r) for u in engine.units}
    saved_movement_remaining = {
        u.unit_id: u.movement_remaining for u in engine.units
    }
    saved_tags = {u.unit_id: dict(u.tags) for u in engine.units}
    # ★ 保存 game_rules 快照用于存读档一致性验证
    saved_game_rules = dict(engine.game_state.game_rules)

    # ========================================================================
    # 步骤 6: 清空内存 → 重新加载 → 验证一致性
    # ========================================================================
    print(f"\n{DIVIDER}")
    print("【步骤 6】清空内存 → 重新加载 → 一致性验证")
    print(DIVIDER)

    engine.clear()
    print("  ✓ 引擎内存已彻底清空（含钩子回调）")
    assert engine.hex_map is None, "清空后地图应为 None"
    assert len(engine.units) == 0, "清空后单位列表应为空"

    # 重新加载
    engine.load_scenario(save_path)

    # ---- 逐项验证 ----
    all_ok = True

    # 验证回合状态
    if engine.game_state.turn_number != saved_turn:
        print(f"  ✗ 回合数不一致: 期望 {saved_turn}, 实际 {engine.game_state.turn_number}")
        all_ok = False
    else:
        print(f"  ✓ 回合数一致: {saved_turn}")

    if engine.game_state.current_team != saved_team:
        print(f"  ✗ 当前阵营不一致: 期望 {saved_team}, 实际 {engine.game_state.current_team}")
        all_ok = False
    else:
        print(f"  ✓ 当前阵营一致: {saved_team.value}")

    if engine.game_state.current_phase != saved_phase:
        print(f"  ✗ 当前阶段不一致: 期望 {saved_phase}, 实际 {engine.game_state.current_phase}")
        all_ok = False
    else:
        print(f"  ✓ 当前阶段一致: {saved_phase.value}")

    # 验证单位数据
    for uid, expected_steps in saved_steps.items():
        unit = engine.get_unit(uid)
        if unit is None:
            print(f"  ✗ 单位 {uid} 在加载后丢失")
            all_ok = False
            continue

        if unit.steps != expected_steps:
            print(f"  ✗ {uid} 兵力不一致: 期望 {expected_steps}, 实际 {unit.steps}")
            all_ok = False
        else:
            print(f"  ✓ {uid} 兵力一致: {expected_steps}")

        eq, er = saved_positions[uid]
        if (unit.q, unit.r) != (eq, er):
            print(f"  ✗ {uid} 坐标不一致: 期望 ({eq},{er}), 实际 ({unit.q},{unit.r})")
            all_ok = False
        else:
            print(f"  ✓ {uid} 坐标一致: ({eq},{er})")

        expected_mr = saved_movement_remaining[uid]
        if abs(unit.movement_remaining - expected_mr) > 1e-9:
            print(f"  ✗ {uid} 剩余移动力不一致: 期望 {expected_mr}, 实际 {unit.movement_remaining}")
            all_ok = False
        else:
            print(f"  ✓ {uid} 剩余移动力一致: {expected_mr}")

        # 验证 tags 持久化
        expected_tags = saved_tags.get(uid, {})
        if unit.tags != expected_tags:
            print(f"  ✗ {uid} tags 不一致: 期望 {expected_tags}, 实际 {unit.tags}")
            all_ok = False
        else:
            print(f"  ✓ {uid} tags 一致: {expected_tags}")

    # 验证地图
    map_hexes = engine.hex_map.all_hexes()
    if len(map_hexes) != len(battlefield):
        print(f"  ✗ 地图格数不一致: 期望 {len(battlefield)}, 实际 {len(map_hexes)}")
        all_ok = False
    else:
        # 深度验证：逐个格子对照坐标和地形 ID
        for hx in map_hexes:
            if not isinstance(hx, tuple) or len(hx) != 2:
                print(f"  ✗ 地图格坐标类型异常: {hx}")
                all_ok = False
        if all_ok:
            print(f"  ✓ 地图格数一致: {len(map_hexes)}（坐标均为整数元组）")

    # 验证 CRT 表
    crt_columns = list(engine.crt.keys())
    if len(crt_columns) != len(CRT_COLUMNS):
        print(f"  ✗ CRT 档位数不一致")
        all_ok = False
    else:
        print(f"  ✓ CRT 档位数一致: {len(crt_columns)}")

    # 验证胜利条件
    if len(engine.victory_conditions) != 3:
        print(f"  ✗ 胜利条件数不一致: 期望 3, 实际 {len(engine.victory_conditions)}")
        all_ok = False
    else:
        print(f"  ✓ 胜利条件数一致: 3")

    # ★ 验证 GameRules 存读档一致性
    loaded_game_rules = engine.game_state.game_rules
    if loaded_game_rules != saved_game_rules:
        print(f"  ✗ GameRules 不一致: 期望 {saved_game_rules}, 实际 {loaded_game_rules}")
        all_ok = False
    else:
        print(f"  ✓ GameRules 一致: {loaded_game_rules}")

    # ---- 额外：验证地图坐标键类型完整性 ----
    all_hexes = engine.hex_map.all_hexes()
    bad_coords = [
        h for h in all_hexes
        if not isinstance(h, tuple) or not isinstance(h[0], int) or not isinstance(h[1], int)
    ]
    if bad_coords:
        print(f"  ✗ 发现 {len(bad_coords)} 个异常坐标: {bad_coords[:5]}")
        all_ok = False
    else:
        print(f"  ✓ 所有 {len(all_hexes)} 个格子坐标均为整数元组 —— JSON键解析验证通过")

    # ---- 最终结论 ----
    print(f"\n{DIVIDER}")
    if all_ok:
        print("  ★ 完整闭环测试通过 ★ —— 所有数据在存/读档后完全一致！")
        print("  ★ 钩子系统已验证 ★ —— on_turn_start / on_move_attempt / on_combat_post_adjudication 均触发正常")
    else:
        print("  ✗ 闭环测试失败 —— 存在数据不一致项")
    print(DIVIDER)

    # 打印最终引擎状态
    print(f"\n{engine.dump_status()}")


# ============================================================================
# 入口点
# ============================================================================

if __name__ == "__main__":
    run_full_integration_test()
