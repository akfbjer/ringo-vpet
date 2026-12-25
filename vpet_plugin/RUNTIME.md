# 运行时误触发调优（方案一）

> 面向的问题：模型离线指标很好，一戴上手却"动不动就触发"——日常抬手、走路、打字都被识别成手势。
>
> 一句话结论：**出厂的判决门限是 `(threshold, margin) = (0.0, 0.0)`，它等于把门限关掉了**，每个窗口都被放行、必须猜一个标签；再叠上"去抖只有一个推理间隔"，日常动作连续两帧被判成手势就立刻触发。把门限改成 `(0.7, 0.3)`、去抖从 `0.05 s` 放到 `0.25 s` 后，实测误触发从 **≈4 次/分钟** 降到 **≈0.03 次/分钟**（15 分钟真实负样本里 1 次），正样本命中率仍有 0.97。

## 1. 实测对比

口径：`tools/latency.py` 把真实录像**逐样本**喂进与 `recognize`/`demo` 完全相同的 `StreamRecognizer`；正样本前接真实负样本里最安静的静止 pre-roll（与实机一致），负样本原样回放，任何事件都算误触发。

| 模型 | 配置 | 正样本命中 | 提示→正确事件 中位 | 误触发（30 段真实负样本 ≈5 分钟/会话） |
| --- | --- | --- | --- | --- |
| 部署 CNN `vpet-deploy-aligned.npz` | 出厂 `(0.0, 0.0)` + `debounce 0.05` | s01 178/178、s02 180/180 | 0.152 s / 0.101 s（**多为错误标签先响**） | **s01 40 次（20/30 段触发）、s02 34 次（15/30 段）** |
| 同上 | `(0.7, 0.3)` + `debounce 0.25` | s01 172/178 = 0.966、s02 176/180 = 0.978 | 0.987 s | **s01 1 次（1/30）、s02 0 次（0/30）** |
| 同上 | `(0.8, 0.3)` + `debounce 0.25` | s01 178/178 = 1.000、s02 180/180 = 1.000 | 0.558 s / 0.355 s | s01 7 次（6/30）、s02 4 次（4/30） |
| IMUDINO `imudino-deploy.pt` | 出厂 `(0.0, 0.0)` + `debounce 0.05` | 0.958 | — | **5.50 次/分钟（10 分钟负样本、20/30 段触发）** |
| 同上，常量调过的 `imudino-deploy-tuned.pt` | `(0.8, 0.3)` + `debounce 0.20` | 1.000 | — | **0.30 次/分钟（3 次、2/30 段）** |

窗口级扫描（`tools/sensitivity.py`，45 段负样本 / 15 分钟）给出的取舍曲线：`(0.0, 0.0)` 3.86 次/分钟、`(0.5, 0.1)` 2.60、`(0.6, 0.2)` 2.00、`(0.7, 0.2)` 1.33、`(0.8, 0.3)` 0.67（都配 `debounce 0.05`）；去抖放到 0.20 s 后同一组变成 4.2 / 0.87 / 0.67 / 0.33 / 0.13 次/分钟。

## 2. 根因

三条，按影响排序：

1. **门限在出厂配置下恒真**（[dl.py:143-151](src/ring/apps/vpet/dl.py#L143-L151) 与 [dl.py:258-260](src/ring/apps/vpet/dl.py#L258-L260)）：判决条件是 `confidence >= threshold and confidence - runner_up >= margin`，取 `(0.0, 0.0)` 时任何 softmax 输出都满足，于是**每个窗口都返回 argmax**。模型只能靠"`negative` 恰好是 argmax"来拒绝，而负样本窗口里 `negative` 只占 84–93%（部署 CNN 16424/17587、IMUDINO 10761/…）。出厂的判决不是"没把握就拒绝"，而是"必须猜一个标签"。
2. **去抖等于一个推理间隔**（[gestures.py:107](src/ring/apps/vpet/gestures.py#L107) 默认 `debounce=.05`，判定在 [gestures.py:149](src/ring/apps/vpet/gestures.py#L149)）：窗口是 0.8 s、步长 0.05 s，相邻两帧重叠 96%，"同类连续两帧"几乎不构成额外证据 —— 等同于没有去抖。
3. **提示前的一次误触发会偷走真手势**（[gestures.py:152](src/ring/apps/vpet/gestures.py#L152)：`if label == self.last_label or ...: return None`）：出厂下正样本录像开头几乎都会先误报一次（负样本的 argmax 里 `wave` 就有 820 次），真手势来时标签相同，于是被这条规则吃掉。这既解释了"离线召回 0.73–0.87、运行时正确标签命中只有 0.45–0.68"的缺口，也解释了出厂配置下"延迟"看起来只有 0.15 s —— 那是**错误标签先响**。

为什么离线指标看不出来：离线按"不重叠窗口"计误触，而运行时每 0.05 s 打一次分、窗口重叠 96%，同一次手部动作被几十个窗口覆盖，一个误判窗口很容易变成一次用户能感觉到的事件。

## 3. 怎么改

### 路线 A：不改代码（队友直接用这个）

调好的部署模型已经把门限写进 npz 的 meta（`threshold 0.70 / margin 0.30 / cooldown 0.80`），插件、`recognize`、`demo` 都能直接加载：

```bash
# 实时识别（把 <戒指地址> 换成你的 Ringo）
PYTHONPATH=src python -m ring.apps.vpet recognize vpet_plugin/models/vpet-deploy-tuned.npz \
    --ring <戒指地址> --debounce 0.25

# 演示窗口
.venv\Scripts\python.exe -m ring.apps.vpet demo \
    --model vpet_plugin/models/vpet-deploy-tuned.npz --debounce 0.25
```

IMUDINO 的 `.pt` 需要走自己的 torch 运行时（插件加载不了，见 §5）：把 checkpoint 里的判决常量改成 `0.8 / 0.3`（路线 B 的 snippet），并把识别器的 `debounce` 放到 `0.20–0.25 s`。

### 路线 B：把常量写进模型文件

npz（自训 CNN，推荐做法）：

```python
from ring.apps.vpet.dl import NumpyModel          # 需要 PYTHONPATH=src
m = NumpyModel.load("data/vpet-deploy-aligned.npz")
m.threshold, m.margin = 0.70, 0.30
m.save("data/vpet-deploy-aligned-tuned.npz")
```

`.pt`（IMUDINO，权重不动，只改字典里的常量）：

```python
import torch
ck = torch.load("imudino-deploy.pt", map_location="cpu", weights_only=False)
ck["threshold"], ck["margin"] = 0.80, 0.30
ck["threshold_source"] = "tuned on the runtime replay (0.8/0.3, debounce 0.20)"
torch.save(ck, "imudino-deploy-tuned.pt")
```

只要识别器从 checkpoint 里读 `threshold/margin`，它就会自动用新值；`debounce` 是识别器的参数，要单独调。

### 路线 C：改代码默认值（想全局生效时）

- 把 `--debounce` 的默认值从 `.05` 改成 `.25`：[__main__.py:114](src/ring/apps/vpet/__main__.py#L114)、[demo.py:585](src/ring/apps/vpet/demo.py#L585)。
- 去掉 [gestures.py:152](src/ring/apps/vpet/gestures.py#L152) 的 `label == self.last_label` 分支，让"提示前的误触发"不再吃掉真手势（会略微增加重复触发，建议同时靠冷却兜住）。
- 还没实现、但更治本的两条：①**能量预门**——推理前先看窗口能量，低于阈值直接判 `negative`，不让模型在"明显没动"的窗口上猜；②**佩戴标定**——启动时采 2–3 s 静止求重力方向与幅值，等价于把 `--align-gravity` 与逐窗去静止搬到运行时。

## 4. 自己验证（两个工具，都在仓库里）

```bash
# 端到端（权威口径）：真实录像逐样本回放 + 真实 StreamRecognizer，事件级统计
PYTHONPATH=src python tools/latency.py vpet_plugin/models/vpet-deploy-tuned.npz s01 both \
    debounce=0.25 negative_limit=30

# 窗口级（快）：枚举 (threshold, margin, debounce) 网格，看命中与误触发的取舍
PYTHONPATH=src python tools/sensitivity.py vpet_plugin/models/vpet-deploy-tuned.npz \
    sessions=s01,s02 neg_limit=15 pos_limit=60 interval=0.05 label=vpet-tuned
```

读法：`latency.py` 输出里的 `false_events` = 误触发次数、`false_trials` = 触发过的负样本录像数、`cue_median` = 提示到**正确**事件的延迟（`fired` 只看有没有事件，不看标签）；`sensitivity.py` 每格给 `hit_rate`、`false_per_minute`、`triggered_recordings`，`studios` 里的 `negative_confidence` 是负样本 top1 置信度分布、`negative_argmax` 是模型把负样本窗口猜成了什么。判读顺序：**先看 `false_per_minute` 能否降到 <0.5，再看 `hit_rate` 是否还 ≥0.9**；若某个门限下 `hit_rate` 掉到 0.5 以下，说明这个模型的置信度分布不支持抬门限。

两个工具需要 `data/vpet_full` 的录像（采集方法与目录结构见 `vpet_plugin/README.md`）。用 IMUDINO 的 `.pt` 跑它们时，训练脚本要在 `PYTHONPATH` 上（默认找 `tmp/dl/`，可用 `RINGO_FINETUNE_DIR=<目录>` 指定）。

## 5. 边界与注意事项

1. 表中的 `(0.7, 0.3)`、`(0.8, 0.3)` 是在**同一批会话**（s01/s02）上选出来的，有轻度调参风险；**三折诚实评测的模型（有留出轮的那几份）不能靠抬门限救**——它们的正样本置信度 p90 只有 0.62–0.83，门限一抬命中率就从 0.45–0.68 掉到 0.16–0.39。也就是说，"抬门限"这一招的前提是模型在要工作的那头本来就有足够高的置信度。
2. 端到端只在 s01/s02 的负样本上验过（s03 只有窗口级数据）。"误触发 0 次"只说明低于可测下限（≈0.25 次/分钟），不等于 0。
3. 代价是延迟：`(0.7, 0.3)` + `debounce 0.25` 的提示→事件中位 **0.99 s**（出厂 0.15 s 是错误标签先响的假象）。想快一点用 `(0.8, 0.3)` + `0.25`（中位 0.36–0.56 s，误触发 4–7 次/5 分钟）。真正的延迟旋钮是 `--inference-interval`：0.05 → 0.02 把 p90 从 0.76 s 压到 0.52 s，CPU 约 ×2.5。
4. 缩短窗口**不降延迟**（窗口总以最新样本结尾），只降算力，并且会让误触发变差（窗口 0.6/0.4 的消融）。
5. 许可：IMUDINO 权重仓库是 GPL-3.0（论文 CC BY-NC-SA 4.0），公开分发前确认用途。
6. `vpet_plugin/models/vpet-deploy-tuned.npz` 只有 455 KB，直接进了仓库（`.gitignore` 的 `data/` 规则不覆盖它）；`.pt` 仍是 227 MB，走云盘（见 `vpet_plugin/MODELS.md`）。

## 6. 给队友的最短路径

1. 把模型换成 `vpet_plugin/models/vpet-deploy-tuned.npz`；
2. 命令里加 `--debounce 0.25`（`demo` 与 `recognize` 同名参数）；
3. 如果是你们自己的 IMUDINO 运行时：用 §3 路线 B 的 snippet 生成 `imudino-deploy-tuned.pt`，`debounce` 提到 0.20–0.25，然后跑 §4 的两条命令确认误触发率降到 <0.5 次/分钟。
