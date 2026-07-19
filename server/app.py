# -*- coding: utf-8 -*-
"""Wargame REST API Server — stateless adjudication layer (zero UI state)."""

from __future__ import annotations

import json
import os
import sys
import re
import random
import traceback
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Dict, List, Tuple, Optional, Any
from urllib.parse import urlparse

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

from engine.core_types import Team, Phase, Unit, hex_distance
from engine.combat import (
    VictoryCondition, GameState, Adjudicator,
    create_default_crt, snap_ratio_to_crt_column
)
from engine.game import WargameEngine, GameHooks


# ============================================================================
# GameSession — Pure adjudication forwarder (zero UI state)
# ============================================================================

class GameSession:
    """Stateless forwarder: validates input, delegates to engine, returns full state."""

    # 项目根目录
    PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # 初设目录（只读，编辑器编辑对象）
    SCENARIOS_DIR = os.path.join(PROJECT_ROOT, "scenarios")
    # 存档目录（读写，引擎自动产出）
    SAVES_DIR = os.path.join(PROJECT_ROOT, "saves")
    # 当前初设引用（存档时写入 scenario_ref，读档时从存档覆盖）
    DEFAULT_SCENARIO_REF = "平原遭遇战.wqs"

    # 存档命名规范
    SAVE_NAME_MAX_LEN = 40       # 存档名最长字符数（中英文均算一字）
    # 存档名只允许：中文 / 英文字母 / 数字 / 下划线 / 连字符
    SAVE_NAME_PATTERN = r"[^\w\u4e00-\u9fff\-]"

    def __init__(self) -> None:
        self.engine: WargameEngine = self._create_engine()
        self.log: List[str] = []
        # 占领阶段已删除 —— 战斗结算后直接推进
        # 当前加载的初设文件名 —— 存档时写入 scenario_ref
        self.current_scenario_ref: str = self.DEFAULT_SCENARIO_REF
        # 当前加载的初设身份代码 —— 存档时写入 scenario_id
        # 优先从引擎取（_create_engine 已同步），缺省回退空串
        self.current_scenario_id: str = getattr(
            self.engine, "current_scenario_id", ""
        ) or ""

    def reset(self) -> None:
        self.__init__()

    def _create_engine(self) -> WargameEngine:
        """
        从 scenarios/平原遭遇战.wqs 初设模板加载引擎（数据驱动）。

        若初设文件缺失则回退到硬编码初始化，保证 server 在无数据文件时仍可启动。
        双文件分层架构: 剧本内容由 .wqs 初设定义，server 不再硬编码战场。
        """
        template_path = os.path.join(self.PROJECT_ROOT, "scenarios", "平原遭遇战.wqs")
        if os.path.isfile(template_path):
            engine = WargameEngine()
            engine.load_scenario_template(template_path)
            # 记录初设身份代码（用于存档绑定 + 读档校验）
            self.current_scenario_id = getattr(engine, "current_scenario_id", "")
            return engine
        # 初设模板缺失 → 回退硬编码初始化（兼容最小部署场景）
        print(f"  [GameSession] ⚠ 初设模板不存在: {template_path}，回退硬编码初始化")
        return self._create_engine_legacy()

    def _create_engine_legacy(self) -> WargameEngine:
        """[兼容回退] 硬编码初始化 —— 与原 5×4 平原战场行为一致，供 .wqs 缺失时使用。"""
        engine = WargameEngine()
        engine.initialize_default()
        # 5 列交错网格: col 0,2,4 各 5 行; col 1,3 各 4 行 —— 全部平原 (terrain_id=0)
        battlefield = {
            (0, 0): 0, (0, 1): 0, (0, 2): 0, (0, 3): 0, (0, 4): 0,
            (1, 0): 0, (1, 1): 0, (1, 2): 0, (1, 3): 0,
            (2, 0): 0, (2, 1): 0, (2, 2): 0, (2, 3): 0, (2, 4): 0,
            (3, 0): 0, (3, 1): 0, (3, 2): 0, (3, 3): 0,
            (4, 0): 0, (4, 1): 0, (4, 2): 0, (4, 3): 0, (4, 4): 0,
        }
        engine.create_map_from_dict(battlefield)
        engine.add_unit(Unit(unit_id="red_a", name="红方突击队A", team=Team.RED,
                             q=0, r=4, steps=3, attack=1, defense=3, movement=10))
        engine.add_unit(Unit(unit_id="red_b", name="红方装甲营B", team=Team.RED,
                             q=0, r=0, steps=4, attack=3, defense=4, movement=10))
        engine.add_unit(Unit(unit_id="blue_x", name="蓝方守备团X", team=Team.BLUE,
                             q=4, r=3, steps=5, attack=2, defense=3, movement=10))
        engine.add_unit(Unit(unit_id="blue_y", name="蓝方测试兵", team=Team.BLUE,
                             q=3, r=1, steps=1, attack=1, defense=1, movement=10))
        engine.add_victory_condition(VictoryCondition(
            condition_type="occupy_hex", beneficiary=Team.RED,
            target_hexes=[(4, 3)], description="红方占领蓝方初始格即获胜"))
        engine.add_victory_condition(VictoryCondition(
            condition_type="eliminate_all", beneficiary=Team.RED,
            description="消灭所有蓝方单位即获胜"))
        engine.add_victory_condition(VictoryCondition(
            condition_type="eliminate_all", beneficiary=Team.BLUE,
            description="消灭所有红方单位即获胜"))
        return engine

    # ---------- Shared helpers ----------

    def _current_team(self) -> Team:
        return self.engine.game_state.current_team

    def _current_phase(self) -> Phase:
        return self.engine.game_state.current_phase

    def _check_ownership(self, unit_id: str) -> Optional[Dict[str, Any]]:
        """Validate unit exists, is alive, and belongs to current team.
        Returns error dict if invalid, None if OK."""
        unit = self.engine.get_unit(unit_id)
        if not unit or not unit.is_alive:
            return {"success": False, "message": "单位无效或已阵亡"}
        if unit.team != self._current_team():
            return {"success": False, "message": "该单位不属于当前行动阵营"}
        return None

    def _state(self) -> Dict[str, Any]:
        """Return fresh state payload after each action."""
        return self.build_state_payload()

    # ---------- State serialization (game truth only, no UI state) ----------

    def build_state_payload(self) -> Dict[str, Any]:
        """Serialize engine state — game_state, map, units, log. Zero UI fields."""
        e = self.engine
        gs = e.game_state
        map_cells = []
        for (q, r) in e.hex_map.all_hexes():
            t = e.hex_map.get_terrain(q, r)
            map_cells.append({
                "q": q, "r": r,
                "terrain_id": e.hex_map.get_terrain_id(q, r),
                "terrain_name": t.name if t else "未知",
                "def_bonus": t.def_bonus if t else 0,
                "move_cost": t.move_cost if t else 0,
            })
        units_data = []
        for u in e.units:
            units_data.append({
                "unit_id": u.unit_id, "name": u.name, "team": u.team.value,
                "q": u.q, "r": u.r, "steps": u.steps,
                "attack": u.attack, "defense": u.defense,
                "movement": u.movement, "movement_remaining": u.movement_remaining,
                "is_alive": u.is_alive, "tags": dict(u.tags),
            })
        # 战争迷雾半实现 —— 仅遮蔽敌方单位的敏感数值字段
        # （真正的视野计算属核心引擎职责，需走 goutong.md；此处只做信息过滤）
        if bool(gs.game_rules.get("fog_of_war", False)):
            units_data = self._mask_enemy_units(units_data, gs.current_team.value)
        logs_snapshot = list(self.log)
        self.log.clear()
        return {
            "scenario": {
                # 当前初设身份代码（前端存档/读档 UI 需展示）
                "scenario_id": self.current_scenario_id,
                "scenario_ref": self.current_scenario_ref,
            },
            "game_state": {
                "turn": gs.turn_number, "team": gs.current_team.value,
                "phase": gs.current_phase.value,
                "winner": gs.winner.value if gs.winner else None,
                "orientation": gs.orientation.value,
                "stacking_limit": gs.stacking_limit,
                "game_rules": dict(gs.game_rules),
            },
            "map": map_cells,
            "units": units_data,
            "logs": logs_snapshot,
        }

    @staticmethod
    def _mask_enemy_units(units_data: List[Dict[str, Any]],
                          current_team: str) -> List[Dict[str, Any]]:
        """
        战争迷雾信息遮蔽 —— 对非当前阵营单位的敏感数值字段置 None。

        保留: unit_id / name / team / q / r / is_alive
        遮蔽: steps / attack / defense / movement / movement_remaining / tags

        设计说明:
          ● 这是 fog_of_war 的「半实现」——只做已暴露单位的属性遮蔽。
          ● 真正的视野计算（哪些格子被己方单位看到、未看到的单位完全隐藏）
            涉及六角格距离 + 单位视野半径，属核心引擎职责，需走 goutong.md。
          ● 前端检测到 steps === null 时，渲染 '?' 替代兵力数字。
        """
        masked: List[Dict[str, Any]] = []
        for u in units_data:
            if u.get("team") == current_team:
                masked.append(u)
                continue
            masked.append({
                "unit_id": u["unit_id"],
                "name": u["name"],
                "team": u["team"],
                "q": u["q"], "r": u["r"],
                "is_alive": u["is_alive"],
                "steps": None,
                "attack": None,
                "defense": None,
                "movement": None,
                "movement_remaining": None,
                "tags": None,
            })
        return masked

    # ---------- Move ----------

    def action_move(self, unit_id: str, q: int, r: int) -> Dict[str, Any]:
        """POST /api/action/move  { unit_id, q, r }"""
        if self._current_phase() != Phase.MOVE:
            return {"success": False, "message": "不在移动阶段", "state": self._state()}

        # 正常移动
        err = self._check_ownership(unit_id)
        if err:
            err["state"] = self._state()
            return err
        unit = self.engine.get_unit(unit_id)
        before_q, before_r, before_mv = unit.q, unit.r, unit.movement_remaining
        ok, msg = self.engine.move_unit(unit_id, q, r)
        if ok:
            cost = before_mv - unit.movement_remaining
            self.log.append(
                f"[行军] {unit.name} → ({unit.q},{unit.r}) 消耗{cost}")
        return {"success": ok, "message": msg, "state": self._state()}

    # ---------- Attack ----------

    def action_attack(self, attacks: List[Dict[str, Any]]) -> Dict[str, Any]:
        """POST /api/action/attack  { attacks: [{attacker_ids: [], defender_id: ""}] }

        多目标总攻：一次性宣告所有攻击组，统一掷骰结算，然后推进到下一阵营移动阶段。
        占领阶段已删除 —— 防守方被歼灭后空格由移动阶段自然占据。
        """
        if self._current_phase() != Phase.ATTACK:
            return {"success": False, "message": "不在进攻阶段", "state": self._state()}

        if not attacks:
            return {"success": False, "message": "请提供至少一组进攻",
                    "state": self._state()}

        # 逐组校验 + 登记宣告
        for i, atk in enumerate(attacks):
            attacker_ids = atk.get("attacker_ids", [])
            defender_id = atk.get("defender_id", "")
            if not attacker_ids:
                return {"success": False,
                        "message": f"第{i+1}组进攻缺少攻击方",
                        "state": self._state()}
            defender = self.engine.get_unit(defender_id)
            if not defender or not defender.is_alive:
                return {"success": False,
                        "message": f"第{i+1}组目标无效或已阵亡",
                        "state": self._state()}
            for aid in attacker_ids:
                err = self._check_ownership(aid)
                if err:
                    err["state"] = self._state()
                    return err
                a = self.engine.get_unit(aid)
                if hex_distance(a.q, a.r, defender.q, defender.r) > 1:
                    return {"success": False,
                            "message": f"{a.name} 不与目标相邻",
                            "state": self._state()}
            # 掷骰 + 宣告（引擎内部会做二次校验）
            die_roll = random.randint(1, 6)
            ok, msg = self.engine.declare_attack(attacker_ids, defender_id, die_roll)
            if not ok:
                return {"success": False, "message": msg, "state": self._state()}

        # 全部宣告完成 → 推进到战斗结算
        self.engine.advance_phase()  # ATTACK → COMBAT_RESOLUTION
        results = self.engine.resolve_all_combats()

        # 收集战斗结果
        combat_results = []
        for cr in results:
            combat_results.append({
                "die_roll": cr.die_roll, "ratio_label": cr.ratio_label,
                "attacker_loss": cr.attacker_loss, "defender_loss": cr.defender_loss,
                "total_attack": cr.total_attack, "total_defense": cr.total_defense,
                "defender_destroyed": cr.defender_destroyed,
            })
            self.log.append(f"[裁决] CRT={cr.ratio_label} 骰={cr.die_roll} "
                            f"攻损={cr.attacker_loss} 守损={cr.defender_loss}")
            if cr.defender_destroyed:
                self.log.append(f"[围歼] 守方全军覆没")
            elif cr.retreat_hex:
                self.log.append(f"[撤退] → ({cr.retreat_hex[0]},{cr.retreat_hex[1]})")

        # 推进到下一阵营移动阶段
        self.engine.advance_phase()  # → CHECK_CONDITIONS
        winner = self.engine.check_victory()
        if winner:
            self.log.append(f"[胜利] ★ {winner.value} 方获胜！")
        self.engine.advance_phase()  # → TURN_END
        self.engine.advance_phase()  # → MOVE

        return {"success": True, "message": f"总攻完成 ({len(combat_results)}场战斗)",
                "combat_results": combat_results,
                "state": self._state()}

    # ---------- Phase control ----------

    def action_end_phase(self) -> Dict[str, Any]:
        """POST /api/action/end-phase  {}

        阶段推进，自动链过结算/检查/回合结束。
        占领阶段已删除，不再有 COMBAT_RES 死锁释放。
        """
        new_p = self.engine.advance_phase()

        if new_p == Phase.COMBAT_RESOLUTION:
            self.engine.resolve_all_combats()
            new_p = self.engine.advance_phase()

        if new_p == Phase.CHECK_CONDITIONS:
            winner = self.engine.check_victory()
            if winner:
                self.log.append(f"[胜利] ★ {winner.value} 方获胜！")
            new_p = self.engine.advance_phase()

        if new_p == Phase.TURN_END:
            new_p = self.engine.advance_phase()

        phase_names = {
            Phase.MOVE: "移动阶段", Phase.ATTACK: "进攻阶段",
            Phase.COMBAT_RESOLUTION: "战斗结算", Phase.CHECK_CONDITIONS: "条件检查",
            Phase.TURN_END: "回合结束",
        }
        label = phase_names.get(new_p, new_p.value)
        team_label = self._current_team().value
        self.log.append(f"[阶段] → {label} ({team_label}方)")
        return {"success": True, "message": f"阶段推进 → {label}",
                "state": self._state()}

    def action_reset(self) -> Dict[str, Any]:
        """POST /api/action/reset  {}"""
        self.reset()
        return {"success": True, "message": "引擎已重置", "state": self._state()}

    # ---------- 存档 / 读档 (Save / Load .wqss) ----------

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """
        清洗存档名 → 用于生成文件名主干。

        规则:
          ● 只保留: 中文、英文字母、数字、下划线、连字符
          ● 其余字符替换为下划线，合并连续下划线
          ● 最多 40 个字符，超长截断
          ● 阻断 .. 路径穿越
          ● 为空时返回 "untitled"
        """
        import re
        cleaned = re.sub(GameSession.SAVE_NAME_PATTERN, "_", name)
        # 合并连续下划线
        cleaned = re.sub(r"_+", "_", cleaned)
        # 去首尾下划线/连字符/空格
        cleaned = cleaned.strip("_ -")
        # 阻断路径穿越
        cleaned = cleaned.replace("..", "_")
        # 长度限制
        max_len = GameSession.SAVE_NAME_MAX_LEN
        if len(cleaned) > max_len:
            cleaned = cleaned[:max_len].rstrip("_")
        return cleaned or "untitled"

    @staticmethod
    def _make_save_filename(save_name: str) -> str:
        """
        生成存档文件名: {时间戳}_{清洗名}.wqss
        时间戳确保唯一性，清洗名确保可读性。
        """
        from datetime import datetime
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = GameSession._sanitize_filename(save_name)
        return f"{ts}_{stem}.wqss"

    def action_save(self, save_name: str,
                    description: str = "") -> Dict[str, Any]:
        """
        POST /api/save  { save_name, description? }

        将当前引擎运行时状态保存为 .wqss 存档文件。
        文件落盘到 saves/ 目录，文件名格式: {timestamp}_{存档名}.wqss
        存档 meta 同步写入 scenario_id + scenario_ref，加载时强校验。
        """
        if not save_name:
            return {"success": False, "message": "请提供存档名"}
        if not self.current_scenario_id:
            return {
                "success": False,
                "message": "当前初设缺少 scenario_id，无法存档（请使用 v1.1+ 初设）",
            }
        safe_name = self._make_save_filename(save_name)
        os.makedirs(self.SAVES_DIR, exist_ok=True)
        save_path = os.path.join(self.SAVES_DIR, safe_name)
        try:
            self.engine.save_savegame(
                file_path=save_path,
                scenario_id=self.current_scenario_id,
                scenario_ref=self.current_scenario_ref,
                save_name=save_name,
                description=description,
            )
        except Exception as e:
            return {"success": False, "message": f"存档失败: {e}"}
        self.log.append(f"[存档] 已保存: {safe_name}")
        return {
            "success": True,
            "message": f"存档已保存: {safe_name}",
            "filename": safe_name,
            "scenario_id": self.current_scenario_id,
            "scenario_ref": self.current_scenario_ref,
            "state": self._state(),
        }

    @staticmethod
    def _find_save_file(filename: str) -> Optional[str]:
        """
        在 saves/ 和 scenarios/ 两个目录下查找存档文件。
        返回完整路径，找不到返回 None。
        """
        for directory in (GameSession.SAVES_DIR, GameSession.SCENARIOS_DIR):
            cand = os.path.join(directory, filename)
            if os.path.isfile(cand):
                return cand
        return None

    def action_load(self, filename: str) -> Dict[str, Any]:
        """
        POST /api/load  { filename }

        从 .wqss 存档恢复引擎完整状态。
        先在 saves/ 后 scenarios/ 中查找文件。
        """
        if not filename:
            return {"success": False, "message": "请提供存档文件名"}
        # 基础安全清洗：去首尾空格 + 阻断路径穿越字符
        safe_name = filename.strip()
        if ".." in safe_name or "/" in safe_name or "\\" in safe_name:
            return {"success": False, "message": "文件名包含非法字符"}
        # 自动补 .wqss 扩展名
        if not safe_name.lower().endswith(".wqss"):
            safe_name += ".wqss"
        save_path = self._find_save_file(safe_name)
        if save_path is None:
            return {"success": False,
                    "message": f"存档不存在: {safe_name}"}
        try:
            from engine.scenario_io import ScenarioIO
            raw_meta = ScenarioIO.load_savegame(save_path)["meta"]
            new_ref = raw_meta.get("scenario_ref", self.DEFAULT_SCENARIO_REF)
            new_id = raw_meta.get("scenario_id", "")
            self.engine.load_game_from_save(save_path, scenario_dir=self.SCENARIOS_DIR)
            self.current_scenario_ref = new_ref
            self.current_scenario_id = new_id
        except Exception as e:
            traceback.print_exc()
            return {"success": False, "message": f"读档失败: {e}"}
        self.log.append(f"[读档] 已加载: {safe_name}")
        return {
            "success": True,
            "message": f"存档已加载: {safe_name}",
            "filename": safe_name,
            "scenario_id": self.current_scenario_id,
            "scenario_ref": self.current_scenario_ref,
            "state": self._state(),
        }

    # ── 切换剧本（游戏端选剧本功能）─────────────────────────────────────────
    def action_switch_scenario(self, filename: str) -> Dict[str, Any]:
        """POST /api/switch-scenario —— 加载另一个 .wqs 初设，重置引擎。"""
        safe_name = GameSession._sanitize_scenario_name(filename)
        fpath = os.path.join(self.SCENARIOS_DIR, safe_name)
        if not os.path.realpath(fpath).startswith(
                os.path.realpath(self.SCENARIOS_DIR)):
            return {"success": False, "message": "非法路径"}
        if not os.path.isfile(fpath):
            return {"success": False,
                    "message": f"初设文件不存在: {safe_name}"}
        try:
            new_engine = WargameEngine()
            new_engine.load_scenario_template(fpath)
            self.engine = new_engine
            self.current_scenario_ref = safe_name
            self.current_scenario_id = getattr(
                new_engine, "current_scenario_id", "")
            self.log.clear()
            self.log.append(
                f"[剧本切换] 已加载: {safe_name}"
                f" (ID: {self.current_scenario_id})")
            return {
                "success": True,
                "message": f"已切换剧本: {safe_name}",
                "state": self._state(),
            }
        except Exception as e:
            traceback.print_exc()
            return {"success": False, "message": f"切换剧本失败: {e}"}

    def action_upload_scenario(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """POST /api/upload-scenario —— 接收前端传来的 .wqs 文件内容并加载"""
        filename = data.get("filename", "uploaded_scenario.wqs")
        scenario_data = data.get("scenario", {})
        if not scenario_data:
            return {"success": False, "message": "剧本数据为空"}
        
        safe_name = GameSession._sanitize_scenario_name(filename)
        fpath = os.path.join(self.SCENARIOS_DIR, safe_name)
        try:
            with open(fpath, "w", encoding="utf-8") as f:
                json.dump(scenario_data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            traceback.print_exc()
            return {"success": False, "message": f"保存剧本文件失败: {e}"}
            
        return self.action_switch_scenario(safe_name)

    def action_upload_save(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """POST /api/upload-save —— 接收前端传来的 .wqss 存档内容并加载"""
        filename = data.get("filename", "uploaded_save.wqss")
        save_data = data.get("save", {})
        if not save_data:
            return {"success": False, "message": "存档数据为空"}
            
        safe_name = filename
        if not safe_name.endswith(".wqss"): 
            safe_name += ".wqss"
            
        fpath = os.path.join(self.SAVES_DIR, safe_name)
        try:
            with open(fpath, "w", encoding="utf-8") as f:
                json.dump(save_data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            traceback.print_exc()
            return {"success": False, "message": f"保存存档文件失败: {e}"}
            
        # 临时解除剧本锁，以便能加载任意属于其他剧本的存档
        if hasattr(self.engine, "current_scenario_id"):
            self.engine.current_scenario_id = None
            
        return self.action_load(safe_name)

    def action_list_saves(self) -> Dict[str, Any]:
        """GET /api/saves  ——  列出 saves/ + scenarios/ 下所有 .wqss 存档元信息。"""
        saves: List[Dict[str, Any]] = []
        # 搜索 saves/ 和 scenarios/ 两个目录
        for directory in (self.SAVES_DIR, self.SCENARIOS_DIR):
            if not os.path.isdir(directory):
                continue
            for fname in os.listdir(directory):
                if not fname.lower().endswith(".wqss"):
                    continue
                fpath = os.path.join(directory, fname)
                try:
                    stat = os.stat(fpath)
                    with open(fpath, "r", encoding="utf-8") as f:
                        raw = json.load(f)
                    meta = raw.get("meta", {})
                    saves.append({
                        "filename": fname,
                        "save_name": meta.get("save_name", fname),
                        "scenario_id": meta.get("scenario_id", ""),
                        "scenario_ref": meta.get("scenario_ref", ""),
                        "saved_at": meta.get("saved_at", ""),
                        "size_bytes": stat.st_size,
                        "mtime": int(stat.st_mtime),
                    })
                except (json.JSONDecodeError, OSError):
                    continue
        return {"success": True, "saves": saves,
                "saves_dir": self.SAVES_DIR}

    # ── 初设（.wqs）读写接口 ────────────────────────────────────────────────
    # 用于剧本编辑器：列出可用初设 / 读取初设完整 JSON / 写回初设
    # 编辑器只读写 .wqs，不碰 .wqss 存档（存档由引擎运行时产出）

    @staticmethod
    def _sanitize_scenario_name(name: str) -> str:
        """清洗初设文件名：只允许中文/英文/数字/下划线/连字符，强制 .wqs 后缀。

        防路径遍历：剔除 .. / \\ / / 等，合并连续下划线，去首尾标点。
        """
        import re
        # 去扩展名再重加，统一后缀
        base = re.sub(r'\.wqs$', '', name, flags=re.IGNORECASE)
        # 只保留 中文/英文/数字/下划线/连字符
        base = re.sub(r'[^\w\u4e00-\u9fff\-]', '_', base)
        # 合并连续下划线
        base = re.sub(r'_+', '_', base)
        # 去首尾标点
        base = base.strip('_.-')
        if not base:
            raise ValueError("初设名不能为空或仅含标点")
        return base + ".wqs"

    def action_list_scenarios(self) -> Dict[str, Any]:
        """GET /api/scenarios  ——  列出 scenarios/ 下所有 .wqs 初设元信息。"""
        scenarios: List[Dict[str, Any]] = []
        if not os.path.isdir(self.SCENARIOS_DIR):
            return {"success": True, "scenarios": [],
                    "scenarios_dir": self.SCENARIOS_DIR}
        for fname in sorted(os.listdir(self.SCENARIOS_DIR)):
            if not fname.lower().endswith(".wqs"):
                continue
            fpath = os.path.join(self.SCENARIOS_DIR, fname)
            try:
                stat = os.stat(fpath)
                with open(fpath, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                meta = raw.get("meta", {})
                # 统计地图格数与单位数，供编辑器列表展示
                map_count = len(raw.get("map_data", {}))
                unit_count = len(raw.get("initial_units", []))
                scenarios.append({
                    "filename": fname,
                    "scenario_name": meta.get("scenario_name", fname),
                    "scenario_id": meta.get("scenario_id", ""),
                    "description": meta.get("description", ""),
                    "starting_team": meta.get("starting_team", ""),
                    "map_cells": map_count,
                    "unit_count": unit_count,
                    "size_bytes": stat.st_size,
                    "mtime": int(stat.st_mtime),
                })
            except (json.JSONDecodeError, OSError):
                continue
        return {"success": True, "scenarios": scenarios,
                "scenarios_dir": self.SCENARIOS_DIR}

    def action_get_scenario(self, filename: str) -> Dict[str, Any]:
        """GET /api/scenario/{filename}  ——  读取初设完整 JSON（编辑器加载用）。

        返回完整 .wqs 内容，前端编辑器据此渲染各模块。
        """
        safe_name = self._sanitize_scenario_name(filename)
        fpath = os.path.join(self.SCENARIOS_DIR, safe_name)
        # 防路径遍历：确保解析后的真实路径仍在 SCENARIOS_DIR 内
        if not os.path.realpath(fpath).startswith(
                os.path.realpath(self.SCENARIOS_DIR)):
            return {"success": False, "message": "非法路径"}
        if not os.path.isfile(fpath):
            return {"success": False,
                    "message": f"初设文件不存在: {safe_name}"}
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                raw = json.load(f)
            return {"success": True, "filename": safe_name,
                    "scenario": raw}
        except (json.JSONDecodeError, OSError) as e:
            return {"success": False, "message": f"读取失败: {e}"}

    def action_save_scenario(self, filename: str,
                             scenario_data: Dict[str, Any]) -> Dict[str, Any]:
        """PUT /api/scenario/{filename}  ——  写回初设 JSON（编辑器保存用）。

        仅写 .wqs，不触发引擎重载。编辑器保存后若要让对局生效，
        需另调 /api/load 重新加载（或重启 server）。
        """
        safe_name = self._sanitize_scenario_name(filename)
        fpath = os.path.join(self.SCENARIOS_DIR, safe_name)
        if not os.path.realpath(fpath).startswith(
                os.path.realpath(self.SCENARIOS_DIR)):
            return {"success": False, "message": "非法路径"}
        # 基本结构校验：必须有 meta + map_data + initial_units
        for key in ("meta", "map_data", "initial_units"):
            if key not in scenario_data:
                return {"success": False,
                        "message": f"初设缺少必需字段: {key}"}
        try:
            # 确保目录存在
            os.makedirs(self.SCENARIOS_DIR, exist_ok=True)
            # 写临时文件再原子替换，避免写一半崩溃
            tmp_path = fpath + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(scenario_data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, fpath)
            return {"success": True, "filename": safe_name,
                    "message": f"已保存: {safe_name}"}
        except OSError as e:
            return {"success": False, "message": f"写入失败: {e}"}


# ============================================================================
# HTTP Request Handler
# ============================================================================

session = GameSession()

CLIENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "client")


class WargameHandler(BaseHTTPRequestHandler):
    """Routes HTTP requests to GameSession methods."""

    def log_message(self, fmt, *args):
        pass

    # --- Response helpers ---

    def _send_json(self, code: int, data: Dict[str, Any]) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _read_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        # UTF-8 优先；失败则降级 GBK（兼容 Windows GBK 终端发出的中文请求）
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("gbk", errors="replace")
        return json.loads(text)

    def _serve_static(self, filepath: str, content_type: str) -> None:
        abs_path = os.path.normpath(os.path.join(CLIENT_DIR, filepath))
        if not os.path.isfile(abs_path):
            self._send_json(404, {"error": f"File not found: {filepath}"})
            return
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with open(abs_path, "rb") as f:
            self.wfile.write(f.read())

    # --- Routing ---

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._serve_static("index.html", "text/html")
        elif path == "/style.css":
            self._serve_static("style.css", "text/css")
        elif path == "/app.js":
            self._serve_static("app.js", "application/javascript")
        elif path in ("/editor", "/editor.html"):
            self._serve_static("editor.html", "text/html")
        elif path == "/editor.css":
            self._serve_static("editor.css", "text/css")
        elif path == "/editor.js":
            self._serve_static("editor.js", "application/javascript")
        elif path == "/api/state":
            self._send_json(200, session.build_state_payload())
        elif path == "/api/saves":
            self._send_json(200, session.action_list_saves())
        elif path == "/api/scenarios":
            # 列出所有 .wqs 初设（编辑器导入用）
            self._send_json(200, session.action_list_scenarios())
        elif path.startswith("/api/scenario/"):
            # 读取单个初设完整 JSON：/api/scenario/{filename}
            filename = path[len("/api/scenario/"):]
            # URL 解码（文件名可能含中文）
            from urllib.parse import unquote
            filename = unquote(filename)
            self._send_json(200, session.action_get_scenario(filename))
        else:
            self._send_json(404, {"error": f"Not found: {path}"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            data = self._read_body()
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON"})
            return

        route_map = {
            "/api/action/move":      lambda: session.action_move(
                data.get("unit_id", ""),
                int(data.get("q", 0)), int(data.get("r", 0))),
            "/api/action/attack":    lambda: session.action_attack(
                data.get("attacks", [])),
            "/api/action/end-phase":  lambda: session.action_end_phase(),
            "/api/action/reset":      lambda: session.action_reset(),
            "/api/save":              lambda: session.action_save(
                data.get("save_name", ""),
                data.get("description", "")),
            "/api/load":              lambda: session.action_load(
                data.get("filename", "")),
            "/api/switch-scenario":   lambda: session.action_switch_scenario(
                data.get("filename", "")),
            "/api/upload-scenario":   lambda: session.action_upload_scenario(data),
            "/api/upload-save":       lambda: session.action_upload_save(data),
        }

        handler = route_map.get(path)
        if handler:
            try:
                result = handler()
                self._send_json(200 if result.get("success") else 400, result)
            except ValueError as ve:
                # 身份校验等业务级 ValueError → 4xx 响应,带 success 字段
                traceback.print_exc()
                self._send_json(
                    400,
                    {"success": False, "message": str(ve), "error": "validation_error"},
                )
            except Exception as e:
                traceback.print_exc()
                self._send_json(500, {"error": str(e)})
        else:
            self._send_json(404, {"error": f"Unknown route: {path}"})

    def do_PUT(self) -> None:
        """处理 PUT 请求（目前仅 /api/scenario/{filename} 编辑器保存初设）。"""
        path = urlparse(self.path).path
        if path.startswith("/api/scenario/"):
            from urllib.parse import unquote
            filename = unquote(path[len("/api/scenario/"):])
            try:
                data = self._read_body()
            except json.JSONDecodeError:
                self._send_json(400, {"success": False,
                                      "message": "Invalid JSON"})
                return
            result = session.action_save_scenario(filename, data)
            self._send_json(200 if result.get("success") else 400, result)
        else:
            self._send_json(404, {"error": f"Unknown route: {path}"})


def run_server(host: str = "0.0.0.0", port: int = 8080) -> None:
    """Start the wargame HTTP server."""
    server = HTTPServer((host, port), WargameHandler)
    url = f"http://localhost:{port}"
    print(f"\n  ========================================")
    print(f"  ⚔  Wargame server running at {url}")
    print(f"  Press Ctrl+C to stop.")
    print(f"  ========================================\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Server stopped.")
        server.server_close()


if __name__ == "__main__":
    run_server()
