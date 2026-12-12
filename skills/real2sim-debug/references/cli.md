# 离线检查命令

`scripts/audit.py` 使用 Python 3.10+ 标准库。它读取本地 CSV 或 JSON，向标准输出写 JSON，不改文件、不联网。使用项目读取器将原始录制映射到下列字段。它不会解析视频、HDF5、模型或仿真器，也不会自动对齐时钟。先核对[回放约定](replay.md)。

在 Skill 目录运行 `python3 scripts/audit.py --help`。下列命令从源码仓库根目录执行。单独安装时将 `A` 改为本文件上一级目录中的 `scripts/audit.py`，输入改为实际文件。示例数字只用于演示。

```sh
A=skills/real2sim-debug/scripts/audit.py
python3 "$A" surface examples/surface.csv --tol-mm 5
python3 "$A" replay examples/replay.csv --steps 2 --tol-mm 5
python3 "$A" grasp examples/grasp.csv --hold 3 --max-dt-s 0.06
python3 "$A" norm examples/norm_stats.json --samples examples/samples.json --eps 1e-6 --min-width 1e-5
python3 "$A" policy examples/policy.json
python3 "$A" split examples/split.csv
python3 "$A" compare examples/baseline.csv examples/candidate.csv
```

返回码 `0` 表示计算完成，质量结论由证据和任务判据决定。`split` 发现交集仍输出报告，返回 `1`。`2` 表示输入、参数或读取错误，查看标准错误。CSV 使用 UTF-8、英文逗号和唯一表头。数值须有限，帧号与维度索引从 0 开始。`n` 为计数，`p50` 和 `p95` 在线性排序位置 `(n−1)p` 插值。缺失事件为 `null`。脚本面向单段轨迹和小型摘要，原始大文件请先按回合切分。

## surface

按点提供唯一 `point_id`、`x_m,y_m,ref_z_m` 和至少一种高度列 `visual_z_m,ray_z_m,contact_z_m`。所有坐标都以米表示，局部 Z 轴沿支撑面法向。射线列填命中点高度，接触列填静置后探针底面高度。空单元格表示尝试后没有有效读数，`skip` 表示该处没有安排采样。0 是有效高度。动态失稳或侧向漂移另行记录。

对每种高度分别统计尝试数、有效数、缺失和跳过的点数。输出相对基准的有符号误差、绝对误差分布与最大绝对误差所在点。`--tol-mm` 仅对有效值计数。`contact_minus_ray_mm` 只对两列均有效的同一点取差。示例中 5 个射线点均在容差内，3 个实际测量的接触点比射线高 8 mm，另 2 点未安排接触测量。

## replay 与 grasp

每个文件仅含一次连续回放或一次抓取尝试。`t_s` 是严格递增的统一时间，位置单位米，可附同一 `episode_id`。建议按项目时钟设置 `--max-dt-s`，超出间隔则拒算。未设时先看 `dt_s`，不可跨缺帧解释连续事件。

- `replay` 必需表头为 `t_s,real_x_m,real_y_m,real_z_m,sim_x_m,sim_y_m,sim_z_m`。可整组增加 `real_qx,real_qy,real_qz,real_qw,sim_qx,sim_qy,sim_qz,sim_qw`。`--steps h` 为正整数，至少需 h+1 帧。`initial_offset_mm` 的方向是仿真减真机，`motion_residual_mm` 为两端位置误差向量之差的长度，`window_ms` 为实际跨度。`--tol-mm` 只标记首个位置误差严格超限的帧。旋转按归一化四元数最短角，另报原始模长偏差。
- `grasp` 必需表头为 `t_s,close_cmd,pad_x_m,pad_y_m,pad_z_m,target_x_m,target_y_m,target_z_m`。关闭命令为 1，其他为 0。可加实际闭合度 `closure`，全开 0，全闭 1。`--hold N` 是正整数。`first` 为首次关闭请求，`sustained_start` 与 `confirmed` 分别是首个连续 N 帧段的起点和确认点，`half_feedback` 为首次请求起第一个闭合度至少 0.5 的采样。`starts_closed` 指首帧就有关闭请求。`closest_until_first` 在首次请求及之前找最近点，无请求时用全段。`dz_mm` 为指垫减目标，`speed_m_s` 用指垫三维后向差分。

## norm

传入包含特征名的对象，可外包一层 `norm_stats`。每个特征提供等长 `q01`、`q99` 数组。可用 `--samples` 给出同名特征的原始数值行，每行维度、顺序和单位必须与相应训练统计一致。

```json
{"norm_stats":{"state":{"q01":[-1,0],"q99":[1,0]}}}
```

```json
{"state":[[0.2,0.002],[0.1,0]]}
```

`zero_dims` 与 `narrow_dims` 区分零宽度和正宽度不超过 `--min-width` 的维度。默认只查零。`max_outside` 是逐维超出训练分位区间的最大距离，`changed_zero_dims` 标记实测值有变化的零宽度维。仅在公式匹配时提供正数 `--eps`，计算 `2(x−q01)/(q99−q01+eps)−1` 的未裁剪绝对峰值。混合单位时按维度解释。

## policy

输入 JSON 数组，每个对象是一个配对锚点。`id` 为唯一字符串，`rr,sr,rs,ss` 为等长的 T×3 平移动作，单位米，已按执行臂、坐标系和解码方式对齐。`start` 默认 0，`steps` 必填。计算半开区间 `[start,start+steps)`。可在同一次调用中给不同锚点指定各自实际执行窗。

```json
[{"id":"p","steps":1,"rr":[[0,0,0]],"sr":[[0.003,0,0]],"rs":[[0,0.004,0]],"ss":[[0.006,0.008,0]]}]
```

先对每个锚点算图像替换、状态替换、联合替换、向量交互的平移 RMSE，再按锚点汇总。上例依次为 3、4、10、5 mm。含义见[四路输入](transfer.md)。如需按录制等权，分别运行各来源再汇总。

## split 与 compare

- `split` 必需表头为 `episode_id,source_id,task,arm,split`。每个派生样本给唯一 `episode_id`，同一原始录制共享 `source_id`。`--by-layout` 额外要求全局一致的 `layout_id` 并检查布局交集。仅有一个集合时 `disjoint` 为 `null`。脚本只检查标识符，不能识别改名重复、相近姿态或输入中的未来信息。
- `compare` 输入两张表，表头均为 `task,arm,layout_id,seed,protocol,success,first_failure`。可给候选表加 `triggered`。前五列组成配对键，不能重复、缺局或跨协议。`seed` 可编码布局与策略两类种子。`protocol` 标识两组共享的评估条件，不包含待比较的干预本身。先核验实际配置和初始位姿，再分配 ID。
- `success`、`triggered` 用 0 或 1。成功时 `first_failure` 留空，失败时填最早失败阶段，不可判定填 `unknown`。结局本身未知的回合另报，勿强行填失败。`changes` 列出输赢互换，`by_candidate_trigger` 将同一批成对轨迹按候选是否触发分组。
