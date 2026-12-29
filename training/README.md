# 重建正式权重

执行器只加载一个文件 [checkpoint/guarded.pgst](../checkpoint/guarded.pgst)，SHA-256 为 `0c108487caae1b0c62a37ebf522ded2c70abaae5a5ea2fbdc8525c557a1c6f7b`。权重由阶段估值表、商店统计和一个买魂评分器组成。运行时按当前公开局面使用它们，没有模型选择菜单或联网下载。

## 从零重建参数

在仓库根目录新建独立的训练环境。训练无需安装游戏、Mod 或 MCP。输出目录必须尚不存在，防止覆盖现有结果。建议预留 1 GB 以上的磁盘空间。每个进程会另占内存，默认使用两个进程。

```powershell
py -3.12 -m venv .venv-train
.\.venv-train\Scripts\python.exe -m pip install -r training/requirements.txt
.\.venv-train\Scripts\python.exe -X utf8 -B -m training --out local/cpu-run --jobs 2
Get-FileHash -Algorithm SHA256 .\local\cpu-run\guarded.pgst
```

复现正式版本时，在已配置 CuPy 和可用 CUDA 的 Python 中执行下面的命令。`--gpu` 只用于训练买魂网络。其余表用 CPU 计算。本次复现使用 Windows、Python 3.12、NumPy 2.5.0、SciPy 1.18.0 和 CuPy 13.2。GPU 方式重建的完整包和正式文件逐字节一致。换机器或改用 CPU 时，浮点归约和压缩库可能产生差异。本机 CPU 重训网络的参数最大绝对差约为 `2.7e-7`。

```powershell
python -X utf8 -B -m training --gpu --jobs 7 --out local/gpu-run
Get-FileHash -Algorithm SHA256 .\local\gpu-run\guarded.pgst, .\checkpoint\guarded.pgst
```

单独重训买魂评分器可运行 `python -X utf8 -B -m training.merchant --out local/merchant.json`，使用 GPU 时追加 `--gpu`。单独打包已完成的训练目录可用 `python -X utf8 -B -m training.pack local/gpu-run local/repacked.pgst`。训练命令不会改写正式权重，也不会自动启用新输出。

## 数据和训练目标

本仓库从冻结的训练输入开始重建权重，包含重建所需的数值规则、统计和标注样本。生成这些输入时使用的历史策略、研究性评测和原始对局档案未随仓库分发。

|输入|内容及用途|
|---|---|
|[sim99/data/](../sim99/data/)|版本 1.0.2.3104 的数值规则。计算酒单、技能消耗、经验、牌组和奖励。|
|[first.json.gz](data/first.json.gz)|从种子 105000000 开始的 512 组首战后模拟。按钱包和经验对结果做保序回归，生成首战胜利后的效用曲线。|
|[merchant.json.gz](data/merchant.json.gz)|从种子 115000000 开始的 16,384 个模拟场景。14,156 个可比较的购物分组，66,932 个选择样本。每组用相同的后续随机流评估多种购买组合能否通过第 9 战。|
|[shop_counts.json](data/shop_counts.json)|酒池及上限组合的固定模拟胜场计数，每个格子 256 局。两组起始种子为 94000000 和 99700000。作为估值先验原样入包。|

[merchant.py](merchant.py) 按模拟起点将整组购买选择划入训练、验证、诊断三组，分别为 9,900、2,127、2,129 组。只用训练组计算归一化参数。以 54 个公开特征预测过第 9 战的概率，联合拟合单项结果和同一商店内的相对差异。评分器在推理时固定平均四个 32 隐单元小网络的输出，四个成员共同组成一套权重。训练随机种子从 115900001 开始，每个成员递增 419，最多 64 轮，按验证指标提前停止。诊断组的 Brier 分数衡量商店预测误差，不能解释为 99 战通关率。

[build.py](build.py) 固定全部动态规划任务和参数。共 39 张表，其中首战 1 张、普通酒池 7 张、初期估值 6 张、初期规则阶段 20 张、后期 2 张、特定酒池 3 张。首战使用迭代更新处理平局、回水和重赛，其余估值表按对手剩余酒量做反向递推。表只给未来局面估值，当前动作仍需通过公开信息和合法操作检查。

[pack.py](pack.py) 将表头、数值、商店统计和评分器封装成一个文件。每张表按字节位拆分并无损压缩。加载器先核对完整包的 SHA-256，再核对各表原始数值的摘要。`python -X utf8 -B -S -m runner.weights` 可一次读取并核验所有表，不需要训练依赖。
