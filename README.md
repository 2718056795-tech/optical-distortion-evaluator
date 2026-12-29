# 光机镜头畸变评估工具 V7.4

导入 Zemax OpticStudio 和 CODE V 畸变文本，在同一张图中比较多个工作距离的原始曲线和拟合曲线。支持按行切换波长，查看最大畸变、拐点个数、拟合偏差和畸变一致性，并导出 PNG 或 SVG。

## 下载和运行

从 [GitHub Releases](https://github.com/2718056795-tech/optical-distortion-evaluator/releases/latest) 下载 Windows x64 ZIP，完整解压后双击 `光机镜头畸变评估工具V7.4.exe`。请保持 EXE 和 `_internal` 文件夹在同一目录。系统缺少 Microsoft Visual C++ v14 运行库时，可从 [Microsoft 官网](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) 安装 x64 版本。

## 导入与查看

1. 点击 **载入示例**，可切换 440、460、480 nm。也可选择 TXT 文件或直接粘贴文本，填写图例备注后加入。
2. **Zemax** 支持场曲和畸变分析的 F-Tan(Theta) 文本。角度表使用首列视场角和末列畸变，按 `r = |tan(θ)|` 计算并归一化。建议保留波长、表头和单位。单位缺失或冲突时，按提示选择。
3. **CODE V** 支持 Field Curves (FIE) 的相对视场与畸变表。保留 `POSITION`、`WAVELENGTH` 和表头，即可一次导入多个工作距离。各位置单独成行，同一位置的波长可在该行切换。只有位置编号时，图例使用该编号，不推测实际距离。
4. 单击数据行查看该行指标，单击空白处恢复汇总。单击图例可切换曲线显隐，双击表格中的图例备注可改名。

## 两项评估

- **畸变一致性** 自动比较全部导入行，每行采用当前选择的波长。沿图上相同归一化半径，计算原始畸变最大值与最小值之差，再取共同覆盖范围内的最大差异。采样点之间线性插值，不外推。差异不超过 0.30 个百分点为较好，超过 0.30 且不超过 0.51 为需关注，超过 0.51 为较差。建议每次只导入同一镜头的不同工作距离。
- **线激光分段线性误差** 默认每 0.02 归一化视场为一段，对应 40 像素，两项均可修改。用段内原始采样点与两端连线的偏差计算最大畸变偏差、对应区间及像素误差。最大像素误差不超过 0.01 px 为合格。若段内没有采样点，请增加采样密度或调整分段宽度。

## 合成示例

- [CODE V 六个位置](examples/codev-positions.txt) 在 450 nm 下生成六行数据，最大差异为 0.50 个百分点。
- [405 nm 分段评估](examples/laser-405nm.txt) 在默认设置下的最大像素误差为 0.004356 px，位于 0.98–1.00 视场。

示例均为合成数据，仅供演示和验证软件。

## 源码运行和构建

在 Windows x64、Python 3.9.13 下执行以下命令。构建脚本会运行单元测试、打包，并核验打包后的界面、启动页和 Windows Qt 运行环境。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe .\src\qt_app.py
.\.venv\Scripts\python.exe -m unittest discover -s .\src -p 'test_*.py' -v
.\src\build.ps1 -Python (Resolve-Path .\.venv\Scripts\python.exe)
```

构建结果位于 `dist\optical-distortion-evaluator-v7.4`。

## 第三方组件

公开版使用思源宋体、Qt、PySide6 Essentials 和 Shiboken 6.9.3。许可证、对应源码和共享库替换方式见 [第三方组件说明](third-party/README.md)。
