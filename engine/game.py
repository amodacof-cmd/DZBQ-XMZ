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


# ============================================================================
# 第一章：游戏事件钩子系统 (Game Hook System)
# ============================================================================

class GameHooks:
    """
    兵棋引擎事件钩子注册与调度中心。

    设计目的:
      允许外部脚本在不修改核心引擎代码的前提下，向关键节点注入自定义逻辑，
      例如天气效果、特殊技能、日志记录、成就系统等。

    当前支持的三个钩子点(均嵌入在回合机的主循环中):
      ● on_turn_start         —— 新回合开始时触发(MOVE 阶段入口)
      ● on_move_attempt       —— 单位移动尝试前触发(可返回 False 否决移动)
      ● on_combat_post_adjudication —— 战斗裁决完成后触发(查看/修改结果)

    预留:事件扩展点(目前未在 server 启用,server/app.py 未注册任何回调;
    仅 tests/test_integration.py 在演示中注册;引擎内 move_unit /
    resolve_all_combats / advance_phase 三个入口均已埋好触发点,
    以后要接天气、技能、成就、AI 裁判时直接 hooks.register(...) 即可)。
    """

    # 已注册事件名称及其回调列表
    SUPPORTED_EVENTS: List[str] = [
        "on_turn_start",
        "on_move_attempt",
        "on_combat_post_adjudication",
    ]

    def __init__(self) -> None:
        # 内部存储: {事件名: [回调函数列表]}
        self._listeners: Dict[str, List[Callable[..., Any]]] = {
            event: [] for event in self.SUPPORTED_EVENTS
        }

    def register(self, event: str, callback: Callable[..., Any]) -> None:
        """
        注册一个事件回调函数。

        同一个事件可以注册多个回调；触发时按注册顺序依次调用。

        Usage:
            hooks.register("on_turn_start", my_weather_effect)

        Args:
            event    : 事件名称（必须在 SUPPORTED_EVENTS 中）
            callback : 回调函数，可接收任意关键字参数
        """
        if event not in self._listeners:
            available = ", ".join(self.SUPPORTED_EVENTS)
            raise ValueError(
                f"[GameHooks] 不支持的事件 '{event}'。"
                f"可用事件: {available}"
            )
        self._listeners[event].append(callback)
        print(f"  [钩子系统] ✔ 已注册回调 '{callback.__name__}' → 事件 '{event}'")

    def unregister(self, event: str, callback: Callable[..., Any]) -> None:
        """移除一个已注册的回调。"""
        if event in self._listeners:
            self._listeners[event] = [
                cb for cb in self._listeners[event] if cb is not callback
            ]

    def trigger(self, event: str, **kwargs: Any) -> Dict[str, Any]:
        """
        触发指定事件，依次调用所有已注册的回调。

        ● on_turn_start      的回调典型签名: callback(engine, game_state, **kwargs)
        ● on_move_attempt    的回调典型签名: callback(engine, unit, target_q,
                                target_r, **kwargs) → 返回 True(允许) / False(否决)
        ● on_combat_post_adjudication 的回调典型签名:
                                callback(engine, combat_results, **kwargs)

        Returns:
            {
              "results": [各回调返回值列表],
              "vetoed": 是否被任一回调否决（仅对 on_move_attempt 有意义）
            }
        """
        results: List[Any] = []
        vetoed = False

        for callback in self._listeners.get(event, []):
            try:
                ret = callback(**kwargs)
                results.append(ret)
                # 如果是移动意图钩子且返回 False → 否决此次移动
                if event == "on_move_attempt" and ret is False:
                    vetoed = True
            except Exception as e:
                print(f"  [钩子系统] ⚠ 回调 '{callback.__name__}' 抛出异常: {e}")
                results.append(e)

        return {"results": results, "vetoed": vetoed}

    def clear_all(self) -> None:
        """清空所有已注册的回调。"""
        for event in self._listeners:
            self._listeners[event].clear()
        print(f"  [钩子系统] 所有回调已清空")

    def dump_listeners(self) -> str:
        """输出当前所有已注册的钩子回调信息（调试用）。"""
        lines = ["  [钩子系统] 已注册事件回调清单:"]
        for event in self.SUPPORTED_EVENTS:
            count = len(self._listeners.get(event, []))
            names = [cb.__name__ for cb in self._listeners.get(event, [])]
            lines.append(f"    {event}: {count}个 → {names}")
        return "\n".join(lines)


# ============================================================================
# 第二章：核心引擎总控 (Wargame Engine Facade — Hook-Aware)
# ============================================================================

class WargameEngine:
    """
    通用电子兵棋推演核心无头引擎 —— 顶层门面类。

    整合所有子系统，提供统一的 API 接口，并在关键流程中嵌入钩子调度。
    """

    def __init__(self) -> None:
        # ---- 子系统实例 ----
        self.terrain_registry: TerrainRegistry = TerrainRegistry()
        self.hex_map: Optional[HexMap] = None
        self.units: List[Unit] = []
        self.crt: CRTData = {}
        self.game_state: GameState = GameState()
        self.victory_conditions: List[VictoryCondition] = []
        self.adjudicator: Optional[Adjudicator] = None

        # ---- 钩子系统 ----
        self.hooks: GameHooks = GameHooks()

        # ---- 战斗宣告缓冲区（进攻阶段收集，结算阶段执行） ----
        # 格式: [(attacker_ids, defender_id, die_roll), ...]
        self._pending_combats: List[Tuple[List[str], str, int]] = []

    # ---- 初始化 & 配置 ------------------------------------------------------

    def initialize_default(self) -> None:
        """使用手稿默认规则初始化引擎（四种地形 + 默认 CRT）。"""
        print("\n  [引擎初始化] 使用默认规则初始化……")
        self.terrain_registry = create_default_terrain_registry()
        self.crt = create_default_crt()
        self.game_state = GameState(starting_team=Team.RED)
        self.hex_map = HexMap(self.terrain_registry)
        self.adjudicator = Adjudicator(self.hex_map, self.crt)
        self.units.clear()
        self.victory_conditions.clear()
        self._pending_combats.clear()
        print(f"  [引擎初始化] ✔ 完成 —— 地形={len(self.terrain_registry.all_ids())}种, "
              f"CRT={len(self.crt)}档, 起始阵营={Team.RED.value}")

    def create_map_from_dict(self, grid: Dict[Tuple[int, int], int]) -> None:
        """
        从字典批量设置地图格子。

        Args:
            grid: {(q, r): terrain_id} 格式的地图定义
        """
        if self.hex_map is None:
            raise RuntimeError("请先调用 initialize_default() 初始化引擎")
        for (q, r), tid in grid.items():
            self.hex_map.set_terrain(q, r, tid)
        # 刷新裁决器引用（确保使用最新地图）
        self.adjudicator = Adjudicator(self.hex_map, self.crt)
        print(f"  [地图] 已从字典创建 {len(grid)} 个格子")

    def add_unit(self, unit: Unit) -> None:
        """添加一个单位到战场。"""
        self.units.append(unit)
        print(f"  [部署] ✓ {unit}")

    def add_victory_condition(self, vc: VictoryCondition) -> None:
        """添加一个胜利条件。"""
        self.victory_conditions.append(vc)

    # ---- 单位查询 -----------------------------------------------------------

    def get_unit(self, unit_id: str) -> Optional[Unit]:
        """按 ID 查找单位。"""
        for u in self.units:
            if u.unit_id == unit_id:
                return u
        return None

    def get_units_at(self, q: int, r: int) -> List[Unit]:
        """获取指定坐标上所有存活单位。"""
        return [u for u in self.units if u.q == q and u.r == r and u.is_alive]

    def get_team_units(self, team: Team,
                       alive_only: bool = True) -> List[Unit]:
        """获取指定阵营的单位列表。"""
        return [
            u for u in self.units
            if u.team == team and (not alive_only or u.is_alive)
        ]

    # ---- 移动 API（含钩子 on_move_attempt）-------------------------------

    def move_unit(self, unit_id: str, target_q: int,
                  target_r: int) -> Tuple[bool, str]:
        """
        移动指定单位到目标格。

        流程：
          1. 阶段 / 阵营 / 存活合法性检查
          2. ★ 触发 on_move_attempt 钩子 —— 回调可返回 False 否决本次移动
          3. 裁决器执行移动

        Returns:
            (是否成功, 描述信息)
        """
        if self.adjudicator is None:
            return (False, "引擎未初始化")

        # 阶段检查
        if self.game_state.current_phase != Phase.MOVE:
            return (False, f"当前阶段为 {self.game_state.current_phase.value}，不在移动阶段")

        unit = self.get_unit(unit_id)
        if unit is None:
            return (False, f"未找到单位: {unit_id}")

        # 阵营检查
        if unit.team != self.game_state.current_team:
            return (False, f"当前是 {self.game_state.current_team.value} 方回合，"
                           f"无法移动 {unit.team.value} 方单位")

        if not unit.is_alive:
            return (False, f"单位 {unit_id} 已阵亡")

        # ★★★ 钩子注入点: on_move_attempt ★★★
        hook_result = self.hooks.trigger(
            "on_move_attempt",
            engine=self,
            unit=unit,
            target_q=target_q,
            target_r=target_r,
            all_units=self.units,
        )
        if hook_result["vetoed"]:
            print(f"  [钩子拦截] on_move_attempt 否决了 {unit.name} "
                  f"向 ({target_q},{target_r}) 的移动")
            return (False, f"移动被钩子系统否决: {unit.name} → ({target_q},{target_r})")

        # 执行移动
        ok, msg = self.adjudicator.execute_move(
            unit, target_q, target_r, self.units,
            stacking_limit=self.game_state.stacking_limit,
        )
        if ok:
            print(f"  [移动] ✓ {msg}")
        else:
            print(f"  [移动] ✗ {msg}")
        return (ok, msg)

    # ---- 战斗 API -----------------------------------------------------------

    def declare_attack(self, attacker_ids: List[str],
                        defender_id: str, die_roll: int) -> Tuple[bool, str]:
        """
        在进攻阶段宣告一次攻击（缓冲，等待结算阶段执行）。

        Args:
            attacker_ids : 参与攻击的单位 ID 列表
            defender_id  : 防守方单位 ID
            die_roll     : 骰子点数 (1-6)

        Returns:
            (是否成功登记, 描述信息)
        """
        if self.game_state.current_phase != Phase.ATTACK:
            return (False, f"当前阶段为 {self.game_state.current_phase.value}，不在进攻阶段")

        # 验证所有攻击方
        for aid in attacker_ids:
            a = self.get_unit(aid)
            if a is None:
                return (False, f"未找到攻击方单位: {aid}")
            if not a.is_alive:
                return (False, f"攻击方单位 {aid} 已阵亡")
            if a.team != self.game_state.current_team:
                return (False, f"单位 {aid} 不属于当前阵营")

        # 验证防守方
        d = self.get_unit(defender_id)
        if d is None:
            return (False, f"未找到防守方单位: {defender_id}")
        if not d.is_alive:
            return (False, f"防守方单位 {defender_id} 已阵亡")
        if d.team == self.game_state.current_team:
            return (False, "不能攻击己方单位")

        # 检查攻击方是否相邻防守方
        for aid in attacker_ids:
            a = self.get_unit(aid)
            dist = hex_distance(a.q, a.r, d.q, d.r)
            if dist > 1:
                return (
                    False,
                    f"攻击方 {aid} 距离防守方 {defender_id} "
                    f"为 {dist} 格，必须相邻（距离=1）"
                )

        self._pending_combats.append((attacker_ids, defender_id, die_roll))
        attacker_names = ", ".join(
            self.get_unit(aid).name for aid in attacker_ids
        )
        msg = f"进攻已登记: [{attacker_names}] → {d.name}，骰子={die_roll}"
        print(f"  [宣告进攻] ✓ {msg}")
        return (True, msg)

    def resolve_all_combats(self) -> List[CombatResult]:
        """
        结算所有已宣告的战斗（在 COMBAT_RESOLUTION 阶段调用）。

        结算完成后触发 on_combat_post_adjudication 钩子。

        Returns:
            所有战斗的结果列表
        """
        if self.game_state.current_phase != Phase.COMBAT_RESOLUTION:
            print(f"  [战斗结算] ⚠ 跳过 —— 当前阶段不为 COMBAT_RESOLUTION")
            return []

        results: List[CombatResult] = []
        for attacker_ids, defender_id, die_roll in self._pending_combats:
            attackers = [
                self.get_unit(aid) for aid in attacker_ids
                if self.get_unit(aid) and self.get_unit(aid).is_alive
            ]
            defender = self.get_unit(defender_id)

            if not attackers or defender is None or not defender.is_alive:
                print(f"  [战斗结算] ⚠ 跳过失效战斗: 攻方={attacker_ids}, 守方={defender_id}")
                continue

            result = self.adjudicator.resolve_combat(
                attackers, defender, die_roll,
                all_units=self.units,
                stacking_limit=self.game_state.stacking_limit,
            )
            results.append(result)
            print(f"  [战斗裁决] 档位={result.ratio_label}, 骰子={result.die_roll}, "
                  f"攻损={result.attacker_loss}, 守损={result.defender_loss}")
            # ★ 输出撤退/围歼信息
            if result.defender_destroyed:
                print(f"  [围歼] {defender.name} 全军覆没！空格=({result.vacated_hex[0]},{result.vacated_hex[1]})")
            elif result.retreat_hex:
                print(f"  [撤退] {defender.name} 撤退至 ({result.retreat_hex[0]},{result.retreat_hex[1]})")
            # ★ 输出占领资格
            if result.eligible_occupiers:
                print(f"  [占领] 可选单位: {result.eligible_occupiers}")

        self._pending_combats.clear()

        # ★★★ 钩子注入点: on_combat_post_adjudication ★★★
        if results:
            self.hooks.trigger(
                "on_combat_post_adjudication",
                engine=self,
                combat_results=results,
            )

        return results

    # ---- 流程控制（含钩子 on_turn_start）--------------------------------

    def advance_phase(self) -> Phase:
        """
        推进游戏阶段。

        在关键节点自动执行逻辑：
          - 进入 MOVE 阶段时：★ 触发 on_turn_start 钩子 + 重置移动力
          - 进入 COMBAT_RESOLUTION 时：由外部主动调用 resolve_all_combats()
          - 进入 CHECK_CONDITIONS 时：由外部主动调用 check_victory()

        Returns:
            新的当前阶段
        """
        old_phase = self.game_state.current_phase
        old_team = self.game_state.current_team
        new_phase = self.game_state.advance_phase()
        new_team = self.game_state.current_team

        print(f"\n  [阶段推进] {old_team.value}.{old_phase.value} "
              f"→ {new_team.value}.{new_phase.value} "
              f"(回合={self.game_state.turn_number})")

        # 进入新的 MOVE 阶段 → 触发钩子 + 重置单位移动力
        if new_phase == Phase.MOVE:
            # ★★★ 钩子注入点: on_turn_start ★★★
            print(f"  [钩子] 触发 on_turn_start → 阵营={new_team.value}, "
                  f"回合={self.game_state.turn_number}")
            self.hooks.trigger(
                "on_turn_start",
                engine=self,
                game_state=self.game_state,
            )
            # 重置当前阵营所有单位的移动力
            for u in self.get_team_units(new_team):
                u.reset_movement()
                print(f"  [重置] {u.unit_id} 机动={u.movement}(余{u.movement_remaining})")

        return new_phase

    def check_victory(self) -> Optional[Team]:
        """
        检查所有胜利条件，返回获胜方或 None。

        条件类型：
          - eliminate_all : 检查对方阵营是否全部兵力归零
          - occupy_hex    : 检查指定格是否被受益方占领
        """
        for vc in self.victory_conditions:
            if vc.condition_type == "eliminate_all":
                # 受益方获胜条件：对手所有单位阵亡
                opponent = vc.beneficiary.opponent()
                enemy_alive = any(
                    u.is_alive for u in self.units if u.team == opponent
                )
                if not enemy_alive:
                    self.game_state.winner = vc.beneficiary
                    print(f"  [胜利判定] ★ {vc.beneficiary.value} 方获胜: "
                          f"{vc.description}")
                    return vc.beneficiary

            elif vc.condition_type == "occupy_hex":
                # 受益方占领所有目标格（该格上有己方存活单位）
                all_occupied = True
                for hx in vc.target_hexes:
                    occupiers = self.get_units_at(hx[0], hx[1])
                    if not any(u.team == vc.beneficiary for u in occupiers):
                        all_occupied = False
                        break
                if all_occupied and len(vc.target_hexes) > 0:
                    self.game_state.winner = vc.beneficiary
                    print(f"  [胜利判定] ★ {vc.beneficiary.value} 方获胜: "
                          f"占领目标格 → {vc.description}")
                    return vc.beneficiary

        return None

    # ---- 剧本存档 / 读档 ---------------------------------------------------
    # ★ 双文件分层架构:
    #   .wqs  (初设模板) ← save_scenario_template / load_scenario_template
    #   .wqss (存档文件) ← save_savegame / load_game_from_save
    #   load_scenario 保持向后兼容，按 meta.file_type 自动分派

    def _apply_loaded_data(self, data: Dict[str, Any]) -> None:
        """将 ScenarioIO 返回的完整状态字典应用到引擎字段（内部复用）。"""
        self.terrain_registry = data["terrain_registry"]
        self.hex_map = data["hex_map"]
        self.units = data["units"]
        self.crt = data["crt"]
        self.game_state = data["game_state"]
        self.victory_conditions = data["victory_conditions"]
        self.adjudicator = Adjudicator(self.hex_map, self.crt)
        self._pending_combats.clear()

    def save_scenario_template(
        self, file_path: str,
        scenario_name: str = "未命名剧本",
        description: str = "",
        starting_team: Optional[str] = None,
        scenario_id: Optional[str] = None,
    ) -> None:
        """
        保存为【初设模板】.wqs —— 静态剧本定义（编辑器主编辑对象）。

        初设模板不含运行时状态，加载时恢复为开局态。

        Args:
            scenario_id: 初设稳定身份代码（如 "PLAINS-AMBUSH-001"），
                         存档绑定用。缺省时基于文件名生成。
        """
        print(f"\n  [存档] 正在保存初设模板至: {file_path}")
        ScenarioIO.save_scenario_template(
            file_path=file_path,
            terrain_registry=self.terrain_registry,
            hex_map=self.hex_map,
            units=self.units,
            crt=self.crt,
            game_state=self.game_state,
            victory_conditions=self.victory_conditions,
            scenario_name=scenario_name,
            description=description,
            starting_team=starting_team,
            scenario_id=scenario_id,
        )
        print(f"  [存档] ✔ 初设模板保存成功")

    def save_savegame(
        self, file_path: str,
        scenario_id: str,
        scenario_ref: str,
        save_name: str = "未命名存档",
        description: str = "",
    ) -> None:
        """
        保存为【存档文件】.wqss —— 仅存运行时动态状态，分层引用来源初设。

        Args:
            scenario_id: 来源初设的身份代码（来自初设 meta.scenario_id），
                         加载时与初设强校验。
            scenario_ref: 来源初设文件名（如 "平原遭遇战.wqs"），
                          加载时据此定位 .wqs 模板
        """
        print(f"\n  [存档] 正在保存存档至: {file_path} "
              f"(scenario_id={scenario_id}, ref={scenario_ref})")
        ScenarioIO.save_savegame(
            file_path=file_path,
            scenario_id=scenario_id,
            scenario_ref=scenario_ref,
            units=self.units,
            game_state=self.game_state,
            save_name=save_name,
            description=description,
        )
        print(f"  [存档] ✔ 存档保存成功")

    def load_scenario_template(self, file_path: str) -> None:
        """从 .wqs 初设模板恢复引擎至开局态。"""
        data = ScenarioIO.load_scenario_template(file_path)
        self._apply_loaded_data(data)
        # ★ 记录当前已加载初设的 scenario_id，供后续 load_game_from_save 校验
        self.current_scenario_id: str = data.get("meta", {}).get("scenario_id", "")
        print(f"  [读档] ✔ 引擎已从初设模板 {file_path} 恢复至开局态 "
              f"(scenario_id={self.current_scenario_id})")

    def load_game_from_save(
        self, file_path: str, scenario_dir: str = "scenarios",
    ) -> None:
        """
        从 .wqss 存档恢复完整引擎状态（自动合并来源初设）。

        加载时会校验存档 scenario_id 与初设 scenario_id 一致，
        否则拒绝加载（防止用错剧本的存档加载到当前初设）。
        """
        current_id = getattr(self, "current_scenario_id", None)
        data = ScenarioIO.load_game_from_save(
            file_path, scenario_dir, current_scenario_id=current_id,
        )
        self._apply_loaded_data(data)
        # 同步更新当前 scenario_id（合并后与初设一致）
        self.current_scenario_id = data.get("meta", {}).get("scenario_id", "")
        print(f"  [读档] ✔ 引擎已从存档 {file_path} 完整恢复（含初设合并）")

    def save_scenario(self, file_path: str,
                      scenario_name: str = "战局快照",
                      description: str = "") -> None:
        """[兼容] 保存为旧版混合快照。新代码请用 save_scenario_template。"""
        print(f"\n  [存档] 正在保存（旧版混合格式）至: {file_path}")
        ScenarioIO.save_legacy_snapshot(
            file_path=file_path,
            terrain_registry=self.terrain_registry,
            hex_map=self.hex_map,
            units=self.units,
            crt=self.crt,
            game_state=self.game_state,
            victory_conditions=self.victory_conditions,
            scenario_name=scenario_name,
            description=description,
        )
        print(f"  [存档] ✔ 保存成功")

    def load_scenario(self, file_path: str,
                      scenario_dir: str = "scenarios") -> None:
        """
        [通用] 按 meta.file_type 自动分派加载。

        自动识别:
          ● .wqs  (初设模板) → 恢复至开局态
          ● .wqss (存档文件) → 合并来源初设后恢复完整状态
          ● 旧版混合格式     → 兼容加载
        """
        data = ScenarioIO.load_auto(file_path, scenario_dir)
        # 自动分派时会做身份校验并填好 current_scenario_id
        if hasattr(data, "get") and data.get("meta", {}).get("scenario_id"):
            self.current_scenario_id = data["meta"]["scenario_id"]
        self._apply_loaded_data(data)
        print(f"  [读档] ✔ 引擎状态已从 {file_path} 完整恢复")

    def clear(self) -> None:
        """彻底清空引擎内存状态。"""
        self.terrain_registry = TerrainRegistry()
        self.hex_map = None
        self.units.clear()
        self.crt.clear()
        self.game_state = GameState()
        self.victory_conditions.clear()
        self.adjudicator = None
        self._pending_combats.clear()
        self.hooks.clear_all()
        print(f"  [清空] ✔ 引擎内存已彻底清空（含钩子回调）")

    # ---- 调试输出 -----------------------------------------------------------

    def dump_status(self) -> str:
        """生成引擎当前状态的可读文本摘要。"""
        lines = [
            "╔══════════════════════════════════════════════════╗",
            "║          兵棋引擎状态快照 (v2.0 Hook版)          ║",
            "╚══════════════════════════════════════════════════╝",
            f"  回合: {self.game_state.turn_number}",
            f"  阵营: {self.game_state.current_team.value}",
            f"  阶段: {self.game_state.current_phase.value}",
            f"  胜者: {self.game_state.winner}",
            f"  地图格数: {len(self.hex_map.all_hexes()) if self.hex_map else 0}",
            f"  存活单位:",
        ]
        for u in self.units:
            marker = "✓" if u.is_alive else "✗"
            tags_str = f" tags={u.tags}" if u.tags else ""
            mods_str = f" mods={len(u.modifiers)}" if u.modifiers else ""
            lines.append(
                f"    [{marker}] {u.unit_id}: {u.name} "
                f"({u.team.value}) @ ({u.q},{u.r}) "
                f"兵力={u.steps} 攻={u.attack} 防={u.defense} "
                f"机动={u.movement}(余{u.movement_remaining})"
                f"{tags_str}{mods_str}"
            )
        lines.append(self.hooks.dump_listeners())
        return "\n".join(lines)
