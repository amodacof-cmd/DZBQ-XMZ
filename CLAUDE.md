# CLAUDE.md — Wargame Platform Developer Guidelines

This document outlines the project structure, development commands, technical stack, and coding conventions for the Wargame Platform.

## Build and Run Commands
* **Run Server & Start Client (Windows)**: Double-click `一键双击启动平台.bat` or run:
  ```powershell
  python run.py
  ```
  This starts the backend on port `8080` and opens `http://localhost:8080` in your default browser.
* **Run Integration Tests**:
  ```powershell
  python tests/test_integration.py       # 旧版混合格式存读档闭环
  python tests/test_dual_format.py       # 双文件分层架构 (.wqs/.wqss) 验证
  ```
* **Generate Demo Scenarios** (`.wqs` template + `.wqss` savegame):
  ```powershell
  python scripts/build_demo_scenarios.py
  ```

## Technical Stack
* **Backend**: Pure Python 3 (built using the standard library's `http.server.BaseHTTPRequestHandler`, no external frameworks like Flask/FastAPI).
* **Frontend**: Vanilla HTML5, CSS3, and ES6+ JavaScript. No build steps, bundlers, or external UI frameworks.
* **Game Engine**: Python-based hexagonal grid board game engine (axial coordinates `(q, r)`), Dijkstra pathfinding, CRT (Combat Results Table) combat system, and JSON-based dual-file serialization: `.wqs` scenario templates (static definitions) + `.wqss` savegames (runtime snapshots, layered references to their source `.wqs`).

## Project Structure
* `run.py`: Entry point for launching the platform.
* `server/`: REST API implementation.
  * `app.py`: Simple HTTP server routing backend API calls to the engine.
* `client/`: Web frontend.
  * `index.html`: UI entry page.
  * `style.css`: UI styling.
  * `app.js`: Frontend logic, state, and HTTP interaction.
* `engine/`: Core simulation logic.
  * `core_types.py`: Axial coordinate hex grid maths, Team/Phase enums, Unit definitions.
  * `combat.py`: CRT adjudicator, victory conditions, and state machine.
  * `game.py`: Main engine entry, pathfinding, and hooks.
  * `scenario_io.py`: Dual-format JSON serializer — `.wqs` scenario templates (static) + `.wqss` savegames (layered, runtime-only) + legacy mixed-format compatibility + `load_auto` auto-dispatch.
* `scenarios/`: Scenario templates (`.wqs`) and savegames (`.wqss`).
* `scripts/`: Maintenance scripts (e.g. `build_demo_scenarios.py` — generates demo `.wqs`/`.wqss`, also a code-first scenario editor prototype).
* `tests/`: `test_integration.py` (legacy roundtrip) + `test_dual_format.py` (dual-format verification).

## Coding Style & Guidelines
* **Python**:
  * Use UTF-8 encoding declaration (`# -*- coding: utf-8 -*-`) on all source files.
  * Keep dependencies to the standard library only.
  * Handle Windows UTF-8 console output buffering (reconfigure sys.stdout if win32).
  * Use type hints where appropriate (`from __future__ import annotations`).
* **JavaScript**:
  * Write clean ES6+ JavaScript.
  * Keep DOM selectors and event listeners clean and scoped.
* **HTML/CSS**:
  * Keep the layout responsive and semantic.
  * Style using standard CSS variables and grid/flexbox layouts.
