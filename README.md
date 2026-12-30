# PDF2R — 扫描版国家标准 PDF 高清矢量重构工作台

将老旧/正规扫描版国家标准（兼容国内行标 `JB/HG/DL/YD/JGJ`、地标 `DB`、团标 `T/`）转换为**模拟正版电子国标的高清重排矢量 PDF**：严格 1:1 锁定逻辑页码、内置 GB/T 1.1 版式、数学/化学公式、合并表格与工程图清洗/可选 SVG 矢量化，并配备本地双栏红框对照校对台与可选云端多模态 API 局部精修。

## 核心特性

- **E 盘全缓存隔离**：`.venv`、`pip`、`ModelScope`、`HuggingFace`、`PyTorch`、`MinerU`、`Typst` 与 `npm` 缓存全部固定在 `E:\work\PDF2R\.cache\`，不占用 `C:` 系统盘。
- **扫描件预处理（单文档可开关）**：A3 双页合扫自动中缝切分、投影法倾斜纠偏、黑边裁切、灰色斜体网站水印去除、红通道去公章（保护重叠黑字）。
- **插图保真增强**：去底灰/锐化透明底 PNG 嵌入，纯黑白工程线条图自动可选 **VTracer SVG 矢量化**，绝不 AI 重绘篡改图内尺寸与标注数字。
- **本地 RTX GPU 优先 + 可选云端精修**：默认基于 PyTorch CUDA 12.8+ 运行 **MinerU 4.5**（适配 RTX 5070 `sm_120`），并支持按需调用任意 **OpenAI 兼容多模态 API**（阿里云百炼 Qwen-VL / 硅基流动 / OpenAI / Gemini 代理等）执行单红框或整页重识别。
- **严格 1:1 锁页矢量重排**：采用 **Typst + 离线 MiTeX**，支持正文 GB/T 1.1 单页防溢出多档收敛、通用国内标准封面模板、异形页原坐标精确定位，整本单次编译共享字体子集并生成可点击多级 PDF 书签目录。
- **项目制持久化与断点续传**：支持批量导入与 200+ 页超大国标按批落盘检查点，关机重启可继续跑，历史项目随时重新打开修订与导出。

## 快速启动

1. **首次环境搭建**（如尚未安装依赖）：
   ```powershell
   .\scripts\setup_env.ps1
   ```
2. **启动本地 Web 工作台**（自动启动后端与托管前端并打开浏览器 `http://127.0.0.1:8765`）：
   ```powershell
   .\start.ps1
   ```

## 运行自动化测试

```powershell
$env:PYTHONPATH = "E:\work\PDF2R\backend"
# 全量测试（含 RTX 5070 真实 MinerU GPU 冒烟测试）
.\.venv\Scripts\pytest.exe backend\tests -v

# 仅非 GPU 单元测试（约 3 秒）
.\.venv\Scripts\pytest.exe backend\tests -v -m "not gpu"

# 前端类型检查与构建
cd frontend; npm run typecheck; npm run build
```
