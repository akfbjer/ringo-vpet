# Ringo VPet 手势识别 · 训练产物清单（2026-12-24，已发布版）

链接：
<https://cloud.tsinghua.edu.cn/u/d/5a4528993d494b6d9a80/>（上传链接）
<https://cloud.tsinghua.edu.cn/d/3190da2f54494388a61b/>（下载链接）

仓库里不放权重：`.gitignore` 里写明不提交 checkpoint，而且单个 `.pt` 有 227 MB，超过 GitHub 单文件 100 MB 上限。仓库只保留代码、文档与报告里的数字（见 `vpet_plugin/README.md`）。

## 1. 部署模型（可直接用于演示与自用）

| 文件 | 说明 |
| --- | --- |
| `imudino-deploy.pt`（227 MB） | IMUDINO 85M 端到端微调，**全部三轮录音都进了权重**（`--unfreeze 8 --pos-windows 6 --neg-windows 12 --epochs 12 --batch 32`，门限/间隔 0.0/0.0 取自宽配置实测里各折独立选出的结果）。报告 `imudino-deploy.json` 里的 P 0.9963 / R 0.9888 **是 in-sample 数字**（模型见过全部数据），`approved` 恒为 `false`，唯一诚实的风险指标是运行时误触发率。 |
| `vpet-deploy-aligned.npz`（455 KB） | 自训 CNN 部署模型，`--epochs 8 --seed 0` + `--align-gravity`。**插件 / `recognize` / `demo` 可以直接加载**（纯 numpy 重放，不需要 torch）：in-sample P 1.0000 / R 0.9777 / 负样本误触 13 窗。 |
| `vpet-dl.npz`（455 KB） | 早先那版自训 CNN 部署模型（`--epochs 30 --align-gravity`），同样能被插件加载：in-sample P 1.0000 / R 0.9888 / 负样本误触 1 窗。两份 CNN 部署模型只有训练轮数不同（8 vs 30 轮），30 轮那版 in-sample 指标更好。 |
| `vpet-deploy-tuned.npz`（455 KB，**已进仓库**：`vpet_plugin/models/`） | 上表 `vpet-deploy-aligned.npz` 的**运行时调优版**：权重与训练完全一致，只把判决常量改成 `threshold 0.70 / margin 0.30`。出厂常量是 `0.0/0.0`（等于关掉门限），实测误触发 ≈4 次/分钟；换成这个版本 + `--debounce 0.25` 后降到 ≈0.03 次/分钟（15 分钟负样本 1 次），正样本命中 0.97。根因与数值见 `vpet_plugin/RUNTIME.md`。 |
| `imudino-deploy-tuned.pt`（227 MB，云盘） | 上表 `imudino-deploy.pt` 的同类调优版：`threshold 0.80 / margin 0.30`，权重未动。配合 `debounce 0.20`：误触发 5.50 → **0.30 次/分钟**（10 分钟负样本、2/30 段触发），命中 1.000。生成方式是一段 5 行的 `torch.load`/改字典/`torch.save`，见 `vpet_plugin/RUNTIME.md` §3 路线 B。 |

IMUDINO 权重的用法（需要 torch；插件运行时装的是 numpy 路径、Windows `.venv` 不含 torch）：

```python
import torch
ck = torch.load("imudino-deploy.pt", map_location="cpu", weights_only=False)
# ck 的键：backbone / unfreeze / head / window / rate / standardize / align / detrend
#        / state / head_state / test_session / threshold / margin / deploy / threshold_source
backbone.load_state_dict(ck["state"], strict=False)   # state 只含被解冻的子集，必须 strict=False
head.load_state_dict(ck["head_state"])
# 网络构造见 imudino_finetune.py 的 build_model()
```

CPU 单窗推理耗时（length 48 / rate 50）：批量 1 ≈ 20.3 ms、批量 8 ≈ 13.1 ms、批量 25 ≈ 10.5 ms；自训 CNN 的 numpy 路径是 4.3–4.8 ms。

## 2. 三折诚实评测权重（均值 P 0.965 / R 0.829）

| 文件 | 留出轮 | 精确率 | 召回率 | 负样本误触窗 | best_epoch |
| --- | --- | --- | --- | --- | --- |
| `imudino-ft8h-s01.pt`（227 MB） | s01 | 0.9574 | 0.7584 | 45 | 11/12 |
| `imudino-ft8h-s02.pt`（227 MB） | s02 | 0.9937 | 0.8778 | 37 | 11/12 |
| `imudino-ft8h-s03.pt`（227 MB） | s03 | 0.9444 | 0.8500 | 107 | 12/12 |

对应的报告是 `imudino-ft8h-s0*.json`（含逐轮历史、逐类正确/漏检/误触、窗口统计与完整配置）。这三份是**诚实评测**的权重：留出的测试轮从未参与训练，门限由不参与训练的选择集（`--holdout 4 --select-last`）选出，用满 12 轮。

## 3. 报告（全部实验的原始 JSON）

| 文件 | 说明 |
| --- | --- |
| `imudino-deploy.json` | 部署模型（in-sample） |
| `imudino-ft8h-s0*.json` | 第 2 节的三折 |
| `vpet-dl-report.json`、`vpet-deploy-aligned.json` | 自训 CNN 的部署报告 |
| `vpet-knn-s0*-report.json` | kNN 基线三折（单轮门限 0.895 / 0.719，两轮门限 0.894 / 0.700） |
| `vpet-tree-s0*-report.json` | 候选树三折（0.912 / 0.726，两轮门限 0.899 / 0.739） |
| `imudino-w08*-lr-s0*.json`、`imudino-w08*-mlp-s0*.json`、`imudino-w096-lr-s0*.json`、`imudino-nograv-*`、`imudino-rawimu-*` | 冻结特征 + 探针的全部消融（最好的两轮 LogisticRegression 为 0.956 / 0.810） |
| `imudino-ft-s0*.json`、`imudino-ft-wide-s0*.json` | 端到端微调，解冻 4 层（两轮 0.944 / 0.821） |
| `imudino-ft8-s0*.json`、`imudino-ft8-wide-s0*.json` | 端到端微调，解冻 8 层（单轮 0.896 / 0.672、两轮 0.945 / 0.805） |
| `imudino-ft4h-s0*.json` | 单轮拟合、12 轮的 strict 拆解（0.915 / 0.691），用来分开"预算"和"训练轮数"两个因素 |

## 4. 工具脚本（复现用）

`imudino_backbone.py`、`imudino_shim.py`、`imudino_features.py`、`imudino_probe.py`、`imudino_finetune.py`、`imudino_smoke.py`、`latency.py`、`summary.py`、`sweep.py`、`demo_self_test.py`、`upload.sh`。

跑这些脚本需要仓库源码（`PYTHONPATH=src`）和独立的 WSL venv `~/venvs/ringo-dl`（torch 2.16.0+cpu、scikit-learn 1.10、numpy 2.5）；完整命令与实验口径见 `vpet_plugin/README.md` 的「IMUDINO 基座模型」与「端到端微调」两节。

## 5. 数据与门槛（重要）

- 数据集 `data/vpet_full`：3 个会话 × 220 个 trial（198 MB、664,654 个 IMU 样本）。每个会话 7 类 × 30 个正样本，加 30 条负样本（10.0–17.5 分钟/会话，合计 44.5 分钟）。
- **没有任何方法通过安全门槛**：门槛要求「测试轮标签齐全」+「精确率 ≥0.9」+「召回 ≥0.85」+「负样本 ≥10 分钟」+「负样本误触窗 = 0」；实测最低误触窗是 1（CNN `--no-detrend` 的 s03），所以所有实验的 `approved` 都是 `false`。
- 风险在运行时侧：部署配置下每 20 秒日常手部动作会出现 1–4 次误触发，10 条负样本录像里 5–10 条至少触发一次（详见 README「运行时延迟与假触发实测」）。所以部署模型适合演示与自用，不适合无人值守。

## 6. 许可提醒

IMUDINO 权重仓库为 **GPL-3.0**（论文 CC BY-NC-SA 4.0），分发或商用前请确认用途是否被接受；本仓库自训的 `.npz` 模型不受此限。
