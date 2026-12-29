# PGST

在本地通过 stdio MCP 读取《PUKEY GODDESS SHOT TRICK》公开状态，并调用游戏已有的操作。实机支持 Windows x64、游戏 1.0.2.3104、中文界面和 UE4SS 4.0.0。游戏版本变化时需要重新验证读取位置和控件。

|入口|用途|
|---|---|
|[mod/](mod/) 与 [pgst_mcp/](pgst_mcp/)|实机 v6 桥接及 stdio 工具|
|[sim99/](sim99/README.md)|独立的 99 连战模拟器，支持同一组 MCP 工具和 Python 批量接口|

只做离线模拟可直接看[模拟器用法](sim99/README.md)，无需安装游戏或 UE4SS。

## 安装实机桥接

先退出游戏。准备 64 位 Python 3.12、PowerShell 和 [UE4SS 4.0.0 压缩包](https://github.com/UE4SS-RE/RE-UE4SS/releases/download/v4.0.0/UE4SS_v4.0.0.zip)。以下命令都在仓库根目录执行，路径按本机调整。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PGST_GAME_ROOT = "D:\Games\PUKEY_GODDESS_SHOT_TRICK"
$archive = "$HOME\Downloads\UE4SS_v4.0.0.zip"
.\mod\install.ps1 -CheckOnly -Archive $archive
.\mod\install.ps1 -GameRoot $env:PGST_GAME_ROOT -Archive $archive
```

- 游戏根目录下应有 `PUKEY_GODDESS_SHOT_TRICK\Binaries\Win64\PUKEY_GODDESS_SHOT_TRICK-Win64-Shipping.exe`。安装器校验 Lua 和 ZIP 的 SHA-256，再检查游戏文件版本及已有加载器。只校验本仓库的 Lua 可运行 `.\mod\install.ps1 -CheckOnly`。
- 首次安装会在该 `Win64` 下创建 `ue4ss\` 和 `dwmapi.dll`，并使用 `%LOCALAPPDATA%\PGST_MCP` 作为本地信箱。解压临时副本在仓库的 `local\`。仅使用这份安装器全新安装时，退出游戏并移走以上两个新增的加载器项目即可卸载。
- 已有加载器时安装器拒绝覆盖。若已确认是同版本 UE4SS，可在游戏关闭时备份旧插件，将 [mod/PGST](mod/PGST) 整个目录复制到 `ue4ss\Mods\PGST`，使脚本位于 `PGST\Scripts\main.lua`，确认 `Mods\mods.txt` 里有且只有一条 `PGST : 1`。不要覆盖其他插件的配置。

## 注册 stdio MCP

把工作目录设为此仓库。下面的配置默认只读，路径为示例。也可以直接运行 `.\.venv\Scripts\python.exe -X utf8 -m pgst_mcp --game-root $env:PGST_GAME_ROOT`。进程等待标准输入上的 MCP 消息。

```json
{
  "mcpServers": {
    "pgst": {
      "command": "C:/Tools/PGST/.venv/Scripts/python.exe",
      "cwd": "C:/Tools/PGST",
      "args": ["-X", "utf8", "-m", "pgst_mcp", "--game-root", "D:/Games/PUKEY_GODDESS_SHOT_TRICK"]
    }
  }
}
```

启动游戏进入存档可用的场景，再从 MCP 客户端检查 `game_status` 和 `bridge_status`。期望看到 `backend=game` 与 `message=connected_v6`。保持同一游戏只连接一个有操作权限的客户端。退出并重新打开服务会丢失未完成的购买和重试凭据。

仅在允许推进进度和消费游戏金币时，给服务追加 `--enable-actions`。服务不会自动选牌、寻找兔子或付费跳关。Mod 在游戏线程核对目标和时序，Python 读取本机指定版本进程，客户端无法提交任意地址或 Lua。

|工具|用途|
|---|---|
|`game_status`、`bridge_status`|检查后端、操作权限和连接|
|`card_collection`|读取当前图鉴、解锁和等级|
|`battle_state`、`battle_act`|查看提案、手牌和已开杯，提交一步操作|
|`challenge_state`、`challenge_act`|连战对白、购买及高脚凳的免费下一战|
|`retry_state`、`retry_act`|本进程亲历选杯和败局后核实蜡烛、镜子购买及免费回程|
|`final_draw_next`|仅在第 99 战双方同时爆量时推进一条对白|

每次动作取自最新的 `action_candidates`，带上对应的 `state_id`。终战平局另需当前 `battle_id`。杯位与控件从 1 开始，重复牌使用 `target` 指定牌 ID、`slot` 指定位置。暗杯不披露内容，提案只展示排序后的组合。冷静只能弃掉。回调返回后重新核对公开状态、硬币 `coin_result.verified` 和消费凭据。超时后不要盲目重发。

## 离线自检

```powershell
.\.venv\Scripts\python.exe -m pip install -r tests/requirements.txt
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -q
```

测试通过模拟的 UE 对象运行 Lua、验证输入和收据，并握手真实的 stdio 子进程。测试不会启动游戏或读写游戏存档。实机加载、动画时序及完整厕所回程仍需在对应版本游戏中确认。
