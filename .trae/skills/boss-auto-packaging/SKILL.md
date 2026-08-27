---
name: "boss-auto-packaging"
description: "BossAuto 项目打包全流程：版本号→前端构建→PyInstaller→Inno Setup 安装包→产物验证。Invoke when user asks to 打包/package/release a new version of BossAuto."
---

# BossAuto 打包流程（v3.3.26 起固化）

## 第 0 步：改动检测（先判断哪些步骤可跳过）

```powershell
# 三个关键时间戳
$srcNewest  = (Get-ChildItem 'e:\desktop\简历\boss_auto\frontend\src' -Recurse -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
$frontDist  = (Get-Item 'e:\desktop\简历\boss_auto\frontend\dist\index.html').LastWriteTime
$exeTime    = (Get-Item 'e:\desktop\简历\boss_auto\dist\BossAuto\BossAuto.exe').LastWriteTime
$backendNewest = (Get-ChildItem 'e:\desktop\简历\boss_auto\backend\app','e:\desktop\简历\boss_auto\backend\config' -Recurse -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
```

判定规则（从上到下，命中即用该方案）：

| 改动情况 | 跳过 | 执行 |
|---|---|---|
| 只改了 docs/、.trae/、backend/tests/ | 全部 | 不用打包，问用户意图 |
| 只改了 build/boss_auto.iss | 1前端 2PyInstaller 4拷贝 | 5 Inno 直接编 |
| 只改了前端 | 3 PyInstaller 前先跑 1（重build） | 1 → 3 → 4 → 5 |
| 只改了后端/版本号 | 1 前端 | 1 升版本号 → 3 → 4 → 5 |
| 前后端都改 / 拿不准 | 无 | 全流程 |

判定依据：
- `srcNewest > frontDist` → 前端有未构建改动，**必须**重新 build
- `backendNewest > exeTime` 或 `frontDist > exeTime` → 后端/前端产物没打进 EXE，**必须**重跑 PyInstaller
- 版本号变化 → PyInstaller **必须**跑（default.yaml 要进包），Inno **必须**跑（文件名含版本）
- ⚠️ dist\BossAuto\BossAuto.exe 是上次拷贝时间，不是构建时间；判断构建新旧用 `build\dist\BossAuto\BossAuto.exe`

拿不准就全流程跑（总共才 3 分钟），不要为了省 20 秒打出旧代码的包。

## 完整步骤（按顺序执行）

### 1. 升版本号

```powershell
# backend/config/default.yaml 第 2 行
(Get-Content 'e:\desktop\简历\boss_auto\backend\config\default.yaml' -Raw -Encoding UTF8) `
  -replace 'version: "[\d.]+"', 'version: "3.3.XX"' `
  | Set-Content 'e:\desktop\简历\boss_auto\backend\config\default.yaml' -Encoding UTF8
```

只改这一个文件即可——版本号从构建资源（`_MEIPASS/config`）读取，不会冻结（v3.3.23 修复的坑）。

### 2. 前端构建

```powershell
cd e:\desktop\简历\boss_auto\frontend ; npm run build   # ~19s
```

⚠️ 用绝对路径写文件！沙箱终端的 cwd 与 `cd` 不一致时相对路径会写错位置（踩过：default.yaml 写到了 frontend\backend\config 下）。

### 3. PyInstaller 打 EXE

```powershell
cd e:\desktop\简历\boss_auto\build
E:\envs\boss_auto\python.exe -m PyInstaller boss_auto.spec --noconfirm   # ~85s
```

⚠️ **spec 文件在 `build\boss_auto.spec`，不在 backend 目录**（踩过：backend 下执行报 not found）。
产物在 `build\dist\BossAuto\`。

### 4. 同步到正式 dist

```powershell
cd e:\desktop\简历\boss_auto
Remove-Item 'dist\BossAuto' -Recurse -Force   # 先删旧
Copy-Item 'build\dist\BossAuto' 'dist\BossAuto' -Recurse
```

### 5. Inno Setup 编译安装包

```powershell
# 先升 iss 里两处版本号：AppVersion=3.3.XX / OutputBaseFilename=BossAuto_Setup_3.3.XX
cd e:\desktop\简历\boss_auto\build
(Get-Content 'installer\boss_auto.iss' -Raw -Encoding UTF8) -replace '旧版本号', '新版本号' `
  | Set-Content 'installer\boss_auto.iss' -Encoding UTF8
& 'C:\Users\q8775\AppData\Local\Programs\Inno Setup 6\ISCC.exe' 'installer\boss_auto.iss'   # ~66s
```

⚠️ **ISCC 在用户目录 `C:\Users\q8775\AppData\Local\Programs\Inno Setup 6\`，不在 Program Files**（踩过：找不到 exe）。
产物：`build\installer\BossAuto_Setup_3.3.XX.exe`（约 48 MB）。
安装包自带安装前 taskkill（v3.3.23 加的），用户可直接覆盖安装。

### 6. 产物验证（必须做）

```powershell
cd e:\desktop\简历\boss_auto\build ; E:\envs\boss_auto\python.exe verify_pkg.py
```

**每次打包前先把 verify_pkg.py 的特征字符串更新成本版新增代码的字符串常量**：
- 新增功能：挑功能代码里**独有的字符串常量**（日志消息/STEP消息/字典键）
- 删除功能：断言旧字符串**不存在**（如 `btn-verify`）

验证脚本的坑（都踩过）：
- `#` 注释**不进字节码**，只能验字符串常量/docstring
- **字典常量键编译成 tuple**（`BUILD_CONST_KEY_MAP`），walk 必须递归 tuple 否则字典键永远验不到
- 属性名（如 `self._current_plan`）在 co_names 不在 co_consts，验键名用 status() 返回的字典键字符串

### 7. 归档

- `docs/changelog.md`：该版本条目从「未打包」改为正式日期；如果还没条目则补
- 打包耗时参考：前端 19s + PyInstaller 85s + Inno 66s ≈ 3 分钟

## 环境常量

| 项 | 值 |
|---|---|
| Python | `E:\envs\boss_auto\python.exe` |
| 前端 | `e:\desktop\简历\boss_auto\frontend`（npm run build） |
| spec | `e:\desktop\简历\boss_auto\build\boss_auto.spec` |
| ISCC | `C:\Users\q8775\AppData\Local\Programs\Inno Setup 6\ISCC.exe` |
| EXE 产物 | `dist\BossAuto\BossAuto.exe`（约 7 MB） |
| 安装包 | `build\installer\BossAuto_Setup_版本.exe`（约 48 MB） |

## 打包前检查

- [ ] 已跑第 0 步改动检测，确认需要的步骤范围
- [ ] 后端改动测试全过（`backend/tests/` 下相关测试）
- [ ] 前端 `npm run build` 无 error（若需要）
- [ ] changelog.md 已有本版条目
