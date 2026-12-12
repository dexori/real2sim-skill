# Real2Sim Debug

[English](README.en.md) · [下载 Skill](https://github.com/dexori/real2sim-skill/releases/latest/download/real2sim-debug.zip) · [排查指南](skills/real2sim-debug/SKILL.md) · [数据格式](skills/real2sim-debug/references/cli.md) · [Apache-2.0](LICENSE)

**机器人在仿真里能抓住，真机却总是抓空。第一处偏差在哪里？**

Real2Sim Debug 把机器人抓放与移动操作中的排查经验整理成一个 **Codex Skill** 和 **7 个可独立运行的 Python 命令**。给 Codex 一段失败记录和一条对照，它会定位最早出现差异的阶段，解释哪些证据支持这个判断，并设计只改一个因素的复测。也可以直接运行命令，从 CSV 或 JSON 中得到可核对的数值。

## 先看一个会改变质检结论的例子

同一条抓取示教，在线记录的闭爪高度是 **16 mm**，导出后却是 **32 mm**。两边的帧号都写着 3。为什么？

![合成轨迹中，关闭命令在第 3 帧开始连续出现，此时指垫高差为 32 mm。到第 5 帧才能确认已连续关闭三帧，此时高差为 16 mm。](docs/grasp-timing.svg)

运行这个例子只需 Python 3.10 或更新版本。脚本仅用标准库，无需 Codex、GPU、仿真器或模型权重。

```sh
git clone https://github.com/dexori/real2sim-skill.git
cd real2sim-skill
python3 skills/real2sim-debug/scripts/audit.py grasp examples/grasp.csv --hold 3
```

在[合成轨迹](examples/grasp.csv)中，`--hold 3` 表示连续三帧发出关闭命令才算持续闭爪。帧号从零开始。

| 输出字段 | 帧号 | 指垫高于抓取点 | 发生了什么 |
|---|---:|---:|---|
| `first` | 1 | 80 mm | 第一次请求关闭，下一帧中断 |
| `sustained_start` | 3 | 32 mm | 持续关闭段开始 |
| `confirmed` | 5 | 16 mm | 此时才知道第 3 至 5 帧满足条件 |
| `half_feedback` | 6 | 14 mm | 夹爪反馈首次达到半闭合 |

如果任务规定**持续段起点**的高差不能超过 25 mm，这一条应拒收。在线程序若在第 5 帧写入当前高度，同时把帧号回填成 3，就会误收。修正时分别保存起点和确认时刻的读数，再用同一段轨迹验证在线与导出都取到 32 mm。25 mm 只是示例容差。

## 在 Codex 中使用

克隆仓库后，在仓库根目录运行以下命令安装到当前用户的 Skill 目录。已有同名版本时先检查本地改动。

```sh
dest="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$dest"
cp -R skills/real2sim-debug "$dest/"
```

也可以将[独立安装包](https://github.com/dexori/real2sim-skill/releases/latest/download/real2sim-debug.zip)解压到该目录，确认文件位于 `real2sim-debug/SKILL.md`。独立包只含 Skill、脚本、指南和许可证。[示例数据](examples/)和测试在完整仓库中。

在仓库根目录新开 Codex 会话，试试这两个问题。

```text
$real2sim-debug 检查 examples/grasp.csv。在线和导出的持续闭爪高差分别是 16 mm 和 32 mm。
连续 3 帧算持续，起点上限 25 mm。应当接收吗？请给出证据和复测步骤。
```

```text
$real2sim-debug 对比 examples/baseline.csv 和 examples/candidate.csv。
候选策略增加了空夹重试。总成功数从 3/6 提高到 4/6，能归功于重试吗？
```

<details>
<summary>展开查看第二个问题的逐局对照</summary>

```sh
python3 skills/real2sim-debug/scripts/audit.py compare examples/baseline.csv examples/candidate.csv
```

| 布局 | 基线 | 候选 | 实际触发重试 |
|---|---|---|---|
| L1 | 抓取失败 | 成功 | 是 |
| L2 | 成功 | 搬运失败 | 是 |
| L4 | 放置失败 | 成功 | 否 |

其余三局成败未变。两局触发重试的试验一得一失，净增的一局来自未触发重试的 L4。**这批数据不足以证明重试有效。** 下一轮可以重复 L4 估计自然波动，固定布局与噪声种子，只切换重试开关，核对实际动作首次分叉的时间。

</details>

## 按症状选择检查

| 看到的现象 | 先查什么 | 命令与样例 |
|---|---|---|
| 物体悬空、穿桌或碰到空气 | [在同一位置对比视觉表面、碰撞射线和静置探针高度](skills/real2sim-debug/references/scene.md) | [`surface`](examples/surface.csv) |
| 静态抓偏，或运动中逐渐错位 | [分开量起始偏差、位置误差和短窗位移残差](skills/real2sim-debug/references/replay.md) | [`replay`](examples/replay.csv) |
| 提前闭爪、空夹、抓起后掉落 | [对齐关闭请求、实测闭合度和物体离面事件](skills/real2sim-debug/references/demos.md) | [`grasp`](examples/grasp.csv) |
| 真机离线 loss 突然升高 | [区分填充维度与真机会变化的零宽度通道](skills/real2sim-debug/references/transfer.md) | [`norm`](examples/norm_stats.json) |
| 想区分图像与状态对 VLA 动作的影响 | [冻结策略，比较四种输入组合在实际执行窗口内的动作](skills/real2sim-debug/references/transfer.md) | [`policy`](examples/policy.json) |
| 验证分数很好，换布局就失效 | [核对同源镜像、切片和布局有没有跨集合](skills/real2sim-debug/references/transfer.md) | [`split`](examples/split.csv) |
| 总分提高，目标任务却退化 | [按任务、执行臂、布局、种子和协议逐局配对](skills/real2sim-debug/references/experiments.md) | [`compare`](examples/candidate.csv) |

[查看全部命令、字段和返回码](skills/real2sim-debug/references/cli.md)

## 接入自己的数据

先从一个失败回合开始。例如，用项目现有的读取器将真实与仿真的工具中心点（TCP）转换到同一参考系，按同一控制时刻配对，导出如下 CSV。

```csv
t_s,real_x_m,real_y_m,real_z_m,sim_x_m,sim_y_m,sim_z_m
0.00,0.000,0,0,0.000,0,0.012
0.05,0.010,0,0,0.010,0,0.012
0.10,0.025,0,0,0.025,0,0.012
```

用仓库里的[完整回放样例](examples/replay.csv)验证格式，再把文件路径换成自己的。

```sh
python3 skills/real2sim-debug/scripts/audit.py replay examples/replay.csv --steps 2 --tol-mm 5
```

样例的 Z 轴始终偏高 **12 mm**，两步位移残差却是 **0 mm**。因为固定偏差在位移作差时抵消了。先查初始位姿、工具偏置和桌高，再决定是否需要调控制器。

脚本只读本地输入，将 JSON 报告写到标准输出。它不会自动对齐时钟、解码原始视频、启动仿真或控制真机。遇到缺失证据时保留未知状态。离线复算、仿真闭环和真机闭环的结果应分开报告。

## 测试与贡献

```sh
python3 -m unittest discover -s tests -v
```

仓库中的样例均为合成数据。欢迎在 [Issues](https://github.com/dexori/real2sim-skill/issues) 提交最小复现，附上运行命令、预期读数和实际读数。请先移除私有录制、个人路径和凭据。

本项目采用 [Apache License 2.0](LICENSE)。
