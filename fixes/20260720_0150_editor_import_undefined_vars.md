# Bug 修复记录 · 20260720_0150

## 现象

`client/editor.js` 的 `openImportModal` 处理本地文件导入回调（line ~1020-1029）使用了
**未声明的** `currentFileName` 与 `isDirty` 两个变量，而该文件顶部声明的全局变量是
`filename`（line 58）与 `dirty`（line 59）。

```js
// 修复前
scenario = data;
currentFileName = file.name;            // ← 未声明 → 隐式挂到 window.currentFileName
$('bc-filename').textContent = currentFileName;
isDirty = false;                        // ← 未声明 → 隐式挂到 window.isDirty
$('btn-save').disabled = true;
setStatus('已加载本地初设: ' + file.name, 'success');
```

## 根因

- `filename` / `dirty` 是模块顶层的 `let` 变量。
- 在事件回调里直接赋值 `currentFileName = ...` / `isDirty = ...`，JS 不会报 ReferenceError，
  而是给全局 `window` 挂上同名的隐式属性，与原全局变量完全脱钩。
- 后续 `saveScenario`（line 978-989）用的是 `filename`：

  ```js
  async function saveScenario() {
      if (!scenario || !filename) return;
      ...
      const res = await apiSaveScenario(filename, scenario);
  ```

  → 用户的本地导入不会更新 `filename`，保存时仍按之前 `loadScenario(name)` 设置的旧文件名写入。

## 影响

**用户场景**：
1. 编辑器初始打开 → 自动 `openImportModal` → 选 `B.wqs` → `window.currentFileName='B.wqs'`，
   但 `filename` 仍是空串 → 此时 `saveScenario` 因 `!filename` 直接 return，无法保存。
2. 若用户先 `loadScenario('A.wqs')` 再用"导入"加载 `B.wqs`，
   `filename` 仍为 `'A.wqs'` → `saveScenario` 会把 B 的内容写到 `A.wqs`，
   造成 **A 的内容被静默覆盖**，数据丢失风险。

`isDirty` 同理：`markDirty()` / `markClean()` 改的是 `dirty`，而 `isDirty` 只在导入时被
赋过一次 false，之后任何编辑都不会同步到 `isDirty`。所幸代码后续从未读 `isDirty`，
所以这一半是死代码副作用，暂无功能影响。

## 定位过程

1. 通读 `client/editor.js`，注意到 line 1023-1024 出现 `currentFileName` / `isDirty`
   两个标识符，但全文搜索只有这一处出现 → 未在文件顶部声明。
2. 对照 line 58-59 顶部声明的 `let filename = ''` / `let dirty = false` 确认是变量名混淆。
3. `node --check client/editor.js` 不报错（因为 JS 允许隐式全局），但运行时行为错误。
4. 比对同文件中 `loadScenario(name)`（line 136-154）的正确写法确认应如何修。

## 修复方案

直接将 `currentFileName` → `filename`、`isDirty` → `dirty`，并参照 `loadScenario` 把
面包屑文案统一为 `'scenarios / ' + filename`。补充注释说明变量名选择，避免回归。

```js
// 修复后
scenario = data;

// 重置 UI 状态（注意：使用顶部声明的全局 filename / dirty，
//   不要误用 currentFileName / isDirty —— 那会是隐式 window 全局，
//   导致后续 saveScenario 仍按旧 filename 保存）
filename = file.name;
$('bc-filename').textContent = 'scenarios / ' + filename;
dirty = false;
$('btn-save').disabled = true;
setStatus('已加载本地初设: ' + file.name, 'success');
```

## 影响文件

- `client/editor.js`（仅 line ~1020-1029 的局部改动）

## 验证方式

- `node --check client/editor.js` ✓
- `node --check client/app.js` ✓
- `python tests/test_integration.py` ✓（前端改动不影响 Python 测试）
- `python tests/test_dual_format.py` 55/55 ✓
- 手动推理：导入本地 `B.wqs` 后 `filename === 'B.wqs'`，`saveScenario` 走
  `apiSaveScenario('B.wqs', scenario)` → PUT /api/scenario/B.wqs，写入正确文件。

## 验证结果

- 全部通过，未引入回归。
- 前端运行时行为需在浏览器中验证（CI 沙箱无浏览器），但 `node --check` 保证语法层正确。
