# ============================================================================
# 无限地图引擎测试 —— 验证非矩形稀疏地图的 BFS / 移动 / 战斗
#
# 核心命题：map_data 本就是稀疏字典 {"q,r": terrain_id}，
# 引擎 HexMap 类 docstring 已明确"不强制矩形或菱形形状，完全自由布局"，
# passable_neighbors 已用 has_hex 过滤未分配地形的格。
# 本测试用 L 形 + 孤岛 + 负坐标验证这一承诺确实成立。
#
# 运行：python -m unittest tests.test_infinite_map -v
# ============================================================================

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from engine.game import WargameEngine
from engine.combat import Pathfinder
from engine.core_types import Team, Phase


def build_l_shape_scenario():
    """构造一个 L 形稀疏地图（非矩形）：
        (0,0)(1,0)(2,0)
        (0,1)
        (0,2)(1,2)
    外加一个孤岛 (5,5) —— 与主体不连续。
    """
    return {
        "meta": {
            "file_type": "wqs_scenario",
            "format_version": "1.1",
            "engine_version": "1.0.0",
            "scenario_name": "L形无限地图测试",
            "scenario_id": "L-SHAPE-TEST-001",
            "description": "非矩形稀疏地图，验证无限地图引擎支持",
            "initial_orientation": "HORIZONTAL",
            "starting_team": "RED",
            "stacking_limit": 1,
            "game_rules": {"enable_zoc": True,
                           "enable_weather": False,
                           "fog_of_war": False}
        },
        "terrain_registry": {
            "0": {"name": "平原", "move_cost": 1.0, "def_bonus": 0.0},
            "1": {"name": "山地", "move_cost": 2.0, "def_bonus": 2.0},
        },
        "map_data": {
            "0,0": 0, "1,0": 0, "2,0": 0,
            "0,1": 0,
            "0,2": 0, "1,2": 0,
            "5,5": 0,  # 孤岛
        },
        "initial_units": [
            {"unit_id": "red_a", "name": "红方A", "team": "RED",
             "q": 0, "r": 0, "steps": 3, "attack": 1, "defense": 3,
             "movement": 10, "initial_tags": "{}"},
            {"unit_id": "blue_x", "name": "蓝方X", "team": "BLUE",
             "q": 5, "r": 5, "steps": 3, "attack": 1, "defense": 3,
             "movement": 10, "initial_tags": "{}"},
        ],
        "crt": {"1:1": {"1": [2, 0], "2": [1, 1], "3": [1, 1],
                        "4": [0, 1], "5": [0, 1], "6": [0, 2]}},
        "victory_conditions": [
            {"condition_type": "eliminate_all", "beneficiary": "RED",
             "target_hexes": [], "description": "消灭所有蓝方"},
        ]
    }


class TestInfiniteMap(unittest.TestCase):
    """无限地图（稀疏非矩形）引擎行为测试。"""

    @classmethod
    def setUpClass(cls):
        cls.scenario_data = build_l_shape_scenario()
        cls.tmpdir = tempfile.mkdtemp(prefix="wqs_test_")
        cls.wqs_path = os.path.join(cls.tmpdir, "L形测试.wqs")
        with open(cls.wqs_path, "w", encoding="utf-8") as f:
            json.dump(cls.scenario_data, f, ensure_ascii=False, indent=2)

        cls.engine = WargameEngine()
        cls.engine.load_scenario_template(cls.wqs_path)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def _reachable_set(self, engine, start_q, start_r, max_cost=20.0):
        """用 Pathfinder 的 Dijkstra 逻辑计算从 start 出发可达的格集。
        （引擎没有现成的 compute_reachable，这里复刻前端 BFS 逻辑用于测试）"""
        reachable = set()
        blocked = set()  # 测试无敌军阻塞
        # Dijkstra
        import heapq
        open_set = [(0.0, (start_q, start_r))]
        cost_so_far = {(start_q, start_r): 0.0}
        while open_set:
            cur_cost, cur = heapq.heappop(open_set)
            for nq, nr in engine.hex_map.passable_neighbors(cur[0], cur[1]):
                terrain = engine.hex_map.get_terrain(nq, nr)
                if terrain is None:
                    continue
                new_cost = cur_cost + terrain.move_cost
                if new_cost > max_cost:
                    continue
                if (nq, nr) not in cost_so_far or new_cost < cost_so_far[(nq, nr)]:
                    cost_so_far[(nq, nr)] = new_cost
                    reachable.add((nq, nr))
                    heapq.heappush(open_set, (new_cost, (nq, nr)))
        return reachable

    def test_01_map_loaded_correctly(self):
        """地图加载后格数与构造一致（7 格，非 9 格矩形）。"""
        all_hexes = self.engine.hex_map.all_hexes()
        self.assertEqual(len(all_hexes), 7,
                         f"应有 7 格（L形6 + 孤岛1），实际 {len(all_hexes)}")

    def test_02_units_on_assigned_terrain(self):
        """单位只能站在已分配地形的格上。"""
        red_a = self.engine.get_unit("red_a")
        blue_x = self.engine.get_unit("blue_x")
        self.assertIsNotNone(red_a)
        self.assertIsNotNone(blue_x)
        self.assertEqual((red_a.q, red_a.r), (0, 0))
        self.assertEqual((blue_x.q, blue_x.r), (5, 5))

    def test_03_unassigned_hex_not_reachable(self):
        """未分配地形的格不可达（BFS 不会扩展到虚空）。"""
        reachable = self._reachable_set(self.engine, 0, 0)
        # (1,1) 是 (0,0) 的邻居但未分配地形
        self.assertNotIn((1, 1), reachable,
                         "(1,1) 未分配地形，不应可达")
        self.assertNotIn((2, 1), reachable,
                         "(2,1) 未分配地形，不应可达")

    def test_04_assigned_hex_reachable(self):
        """已分配地形的格可达（L 形主体内 BFS 畅通）。"""
        reachable = self._reachable_set(self.engine, 0, 0)
        for hex_coord in [(1, 0), (2, 0), (0, 1), (0, 2), (1, 2)]:
            self.assertIn(hex_coord, reachable,
                          f"{hex_coord} 已分配地形，应可达")

    def test_05_island_isolated(self):
        """孤岛 (5,5) 与主体不连续，red_a 无法到达。"""
        reachable = self._reachable_set(self.engine, 0, 0)
        self.assertNotIn((5, 5), reachable,
                         "孤岛 (5,5) 与主体不连续，red_a 不可达")
        # 反向同理
        reachable_blue = self._reachable_set(self.engine, 5, 5)
        for hex_coord in [(0, 0), (1, 0), (2, 0), (0, 1), (0, 2), (1, 2)]:
            self.assertNotIn(hex_coord, reachable_blue,
                             f"孤岛上的 blue_x 不可达主体 {hex_coord}")

    def test_06_move_to_unassigned_hex_rejected(self):
        """尝试移动到未分配地形的格应被拒绝。"""
        # 确保在移动阶段
        self.assertEqual(self.engine.game_state.current_phase, Phase.MOVE)
        ok, msg = self.engine.move_unit("red_a", 1, 1)  # (1,1) 不在 map_data
        self.assertFalse(ok, f"移动到未分配格应失败，但成功了: {msg}")
        red_a = self.engine.get_unit("red_a")
        self.assertEqual((red_a.q, red_a.r), (0, 0),
                         "移动失败后单位位置不变")

    def test_07_move_to_assigned_hex_succeeds(self):
        """移动到已分配地形的格应成功。"""
        ok, msg = self.engine.move_unit("red_a", 1, 0)  # (1,0) 在 map_data
        self.assertTrue(ok, f"移动到已分配格应成功，但失败: {msg}")
        red_a = self.engine.get_unit("red_a")
        self.assertEqual((red_a.q, red_a.r), (1, 0))

    def test_08_has_hex_negative_and_far(self):
        """has_hex 对未分配格（含负坐标、远坐标）返回 False。"""
        self.assertFalse(self.engine.hex_map.has_hex(-1, -1),
                         "(-1,-1) 未分配，has_hex 应 False")
        self.assertFalse(self.engine.hex_map.has_hex(100, 100),
                         "(100,100) 未分配，has_hex 应 False")
        self.assertTrue(self.engine.hex_map.has_hex(0, 0),
                        "(0,0) 已分配，has_hex 应 True")
        self.assertTrue(self.engine.hex_map.has_hex(5, 5),
                        "(5,5) 孤岛已分配，has_hex 应 True")

    def test_09_negative_coordinates_supported(self):
        """负坐标格应正常工作（验证无限地图向负方向扩展）。"""
        neg_scenario = {
            "meta": {
                "file_type": "wqs_scenario", "format_version": "1.1",
                "engine_version": "1.0.0",
                "scenario_name": "负坐标测试",
                "scenario_id": "NEG-COORD-001",
                "initial_orientation": "HORIZONTAL",
                "starting_team": "RED", "stacking_limit": 1,
                "game_rules": {"enable_zoc": True,
                               "enable_weather": False,
                               "fog_of_war": False}
            },
            "terrain_registry": {
                "0": {"name": "平原", "move_cost": 1.0, "def_bonus": 0.0}},
            "map_data": {"0,0": 0, "-1,0": 0, "-2,0": 0,
                         "0,-1": 0, "-1,-1": 0},
            "initial_units": [{
                "unit_id": "red_neg", "name": "红方负坐标",
                "team": "RED", "q": -2, "r": 0,
                "steps": 3, "attack": 1, "defense": 3,
                "movement": 10, "initial_tags": "{}"
            }],
            "crt": {"1:1": {"1": [2, 0], "2": [1, 1], "3": [1, 1],
                            "4": [0, 1], "5": [0, 1], "6": [0, 2]}},
            "victory_conditions": []
        }
        neg_path = os.path.join(self.tmpdir, "负坐标.wqs")
        with open(neg_path, "w", encoding="utf-8") as f:
            json.dump(neg_scenario, f, ensure_ascii=False)
        engine_neg = WargameEngine()
        engine_neg.load_scenario_template(neg_path)
        unit = engine_neg.get_unit("red_neg")
        self.assertEqual((unit.q, unit.r), (-2, 0))
        # BFS 应能到达 (0,0)
        reachable = self._reachable_set(engine_neg, -2, 0)
        self.assertIn((0, 0), reachable,
                      "负坐标起点应能 BFS 到正坐标格")

    def test_10_save_load_roundtrip_preserves_sparse_map(self):
        """稀疏地图存读档往返一致（map_data 不被矩形化）。"""
        wqss_path = os.path.join(self.tmpdir, "test_save.wqss")
        self.engine.save_savegame(
            wqss_path,
            scenario_id="L-SHAPE-TEST-001",
            scenario_ref="L形测试.wqs",
            save_name="无限地图测试存档"
        )
        engine2 = WargameEngine()
        engine2.load_game_from_save(wqss_path, scenario_dir=self.tmpdir)
        hexes1 = set(self.engine.hex_map.all_hexes())
        hexes2 = set(engine2.hex_map.all_hexes())
        self.assertEqual(hexes1, hexes2,
                         "存读档后地图格集合应一致")
        self.assertEqual(len(hexes2), 7,
                         "存读档后应仍是 7 格稀疏地图")


if __name__ == "__main__":
    unittest.main(verbosity=2)
