# -*- coding: utf-8 -*-
"""Wargame Headless Engine — Core Package."""

from engine.core_types import Team, Phase, Orientation, Unit, HexMap, TerrainRegistry
from engine.combat import (
    GameState, Adjudicator, CombatResult, VictoryCondition,
    create_default_crt, snap_ratio_to_crt_column
)
from engine.game import WargameEngine, GameHooks
from engine.scenario_io import ScenarioIO
