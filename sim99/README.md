# 离线 99 连战

[engine.py](engine.py) 是一个按事件推进的裁判。Python 评测和 [stdio 服务](backend.py) 都向同一个生成器提交动作。规则表来自本项目对 1.0.2.3104 的数值核对记录，已随仓库保存。模拟器不需要游戏、存档、UE4SS、GPU 或网络。

## 通过 MCP 对战

在仓库根目录创建 Python 3.12 虚拟环境，按[根目录说明](../README.md)安装 requirements.txt。把 MCP 客户端的启动命令改为以下命令，工作目录保持仓库根目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m sim99 --seed 5
```

每个进程从新的一局开始。默认按达成结局 5 后计算，用 `--before-ending-5` 可切换回达成前。`game_status` 返回 `backend=sim99`。工具名称和参数定义来自 [pgst_mcp/api.py](../pgst_mcp/api.py)，与实机共享。模拟器总是允许离线操作，绝不会回退到实机。

- 从 `battle_state` 取得候选动作。调用 `battle_act` 接受或更换提案，进入桌面后 `start_duel` 或选牌，再按 `choose_glass` 选择目标。硬币需要单独停币。弃牌逐张点亮后确认。
- 胜利或平局后由 `challenge_state` 给出对白、商店和高脚凳动作。败局有蜡烛则用 `retry_state` 及 `retry_act`。第 99 战平局单独核对两份 ID。结束时 `battle_state.terminal` 返回结果、实际胜数和回合数。
- 只实现 99 连战需要的交互。模拟器不复刻焦点导航、暂停菜单、动画和真实操作延迟。`timeout_ms` 与 `wait_ms` 在这里立即返回。只发送当前列出的候选动作，状态 ID 只在本进程内有效。不同会话同一种子的公开轨迹可复现，凭据会更新。

## 直接调用 Python

核心仅依赖标准库。下面在 Python 中演示第一次选杯。Python 杯位从 0 开始，MCP 的杯位从 1 开始。

```python
from sim99 import Move, campaign

steps = campaign(5)
menu = next(steps)
assert menu.kind == "offer"
print(menu.view.offer)
board = steps.send("accept")
assert board.kind == "board"
print(board.view.opened)
following = steps.send(Move(0, (0,)))
print(following.kind)
```

批量评测可调用 `play(seed, callback, through=99)`。回调只接收 `Prompt`。`view.worlds` 枚举基于提案和已开杯的所有可能排列，含重数。真实排列、随机流和未来补牌留在裁判内。

|事件 kind|回调返回值|
|---|---|
|rules、offer|字符串 `accept` 或 `change`，报价在 `view.price`|
|board|`Move(skill, target)`，查验、祝福与变杯使用一个整数目标，最终饮用使用杯位元组，0 为直接喝，8 为烈酒，−8 为水|
|discard|需弃掉的手牌索引序列，数量见 `count`|
|result、return|`None`，确认本场结果或从厕所回酒吧|
|mirror|是否花 10 金购买镜子魂|
|shop|选择 `stock` 中未出现在 `bought` 的可购魂 ID，或返回 `None` 结束探索|

返回的 `Outcome` 包含 `status`、`run`、`ledger` 和 `turns`。`through` 可限制目标胜数。通过 `start=...` 从已完成购物的战间 `Run` 接续，评测新开局时省略此参数。每场上限 192 回合，同一战最多 12 次尝试，超限单列，不能计为通关。

## 规则和边界

* 梵普通选杯在剩余杯中等概率。按场次、尝试、回合和事件分开取随机数。实际游戏与模拟器不共享 RNG。这里不会预测实机下一杯。
* 内置提案和兼容性、特殊酒与动态度数、双杯按补牌前权重抽取、技能税、上限损失、平局保留手牌和暂存经验、等级和魂对后续供给的影响。
* 胜局按最终醉度给探索次数。成功买魂扣金币并保留探索次数。平局重打保持该战难度，蜡烛落败回程使用普通难度。超出上限至少 10 且单方落败，再有可用蜡烛时，回程额外出局概率结局 5 后约 5%，之前为 50%。
* 以打满 99 战为范围，省略付费跳关、陪喝、兔子和剧情选择。假定硬币指令成功。局间位置、对白和按钮是抽象交互，实际异步回执、极少见的技能组合和游戏版本差异需另行核验。
