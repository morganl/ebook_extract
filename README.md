# book2text — PDF/图片电子书转纯文本，图表自动截图

把大量 PDF 或扫描图片电子书转成可检索的纯文本，同时把书里的插图、表格按原位置裁成 PNG 嵌回文档，输出 Markdown / TXT / DOCX 三种格式。

## 工作原理：按页路由

```
PDF 每一页
├─ 文字层可用（字符数、合法字符占比达标）
│   └─ PyMuPDF 直接取文字（无损、无 OCR 误差）
│       ├─ 标题/正文：按字号、加粗、章节名识别
│       ├─ 表格：find_tables() 取 bbox → 220 DPI 截图 + CSV
│       └─ 插图：get_image_info() 取 bbox → 220 DPI 截图
└─ 扫描页 / 纯图片
    └─ 渲染 300 DPI → RapidOCR（PP-OCR ONNX，中文）
        ├─ 文本行 + 坐标 → 分栏、分段、标题识别
        ├─ 题注（图1-1 / 表2-3 / Figure / Table）定位截图区域
        └─ 表格线检测 + 边缘密集区检测，补无题注的图表
```

结果按页缓存，中断后重跑自动续做；同一页只有配置或文件变化时才重新识别。

## 安装

要求 Python 3.10–3.12（本机 3.10.5 可用），Windows / Linux / macOS。

```bat
cd D:\dev\ebook_extract
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -U pip -i https://pypi.tuna.tsinghua.edu.cn/simple
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

用 `uv` 也可以：

```bat
uv venv --python 3.10 .venv
uv pip install -r requirements.txt --index-url https://pypi.tuna.tsinghua.edu.cn/simple
```

依赖说明：

| 包 | 用途 | 体积 |
|---|---|---|
| pymupdf | PDF 解析、文字层直取、裁图 | ~20 MB |
| rapidocr-onnxruntime | 中文 OCR（PP-OCR v4 ONNX，自带模型） | ~130 MB |
| opencv-python-headless + numpy | 表格线/插图区域检测 | ~60 MB |
| python-docx | DOCX 输出 | ~5 MB |
| pillow / pyyaml | 图片处理 / 配置 | — |

安装完成后完全离线可用。

## 使用

```bat
:: 单本书
python convert.py "D:\books\某本书.pdf" -o out

:: 一整个目录（递归找 PDF；若目录里是图片，则当成一本扫描书）
python convert.py "D:\books" -o out

:: 扫描图片目录
python convert.py "D:\scans\某书" -o out

:: 先抽样验证前 20 页，不生成 DOCX
python convert.py "D:\books\某本书.pdf" -o out --to-page 20 --formats md,txt

:: 只处理有文字层的页，跳过 OCR
python convert.py "D:\books\某本书.pdf" -o out --no-ocr

:: 忽略缓存全部重做
python convert.py "D:\books\某本书.pdf" -o out --force
```

自测（合成 PDF，不需要 OCR 模型）：

```bat
python tests/make_sample.py
python convert.py tests/sample.pdf -o tests/out --no-ocr
python tests/test_layout.py
```

## 输出

```
out/某本书/
├─ 某本书.md          # 带图片引用的 Markdown
├─ 某本书.txt         # 纯文本，图表位置写成［图：题注］
├─ 某本书.docx        # 图片内嵌、题注居中
├─ images/
│  ├─ p0001_f1.png    # 第 1 页第 1 张插图
│  └─ p0002_t1.png    # 第 2 页第 1 个表格
├─ tables/
│  └─ 某本书_p0002_t1.csv   # 表格文字的可搜索副本
├─ pages.jsonl        # 每页用了哪个引擎、置信度、告警
└─ .cache/            # 分页缓存和渲染图，可随时删除
```

`pages.jsonl` 里 `notes` 含 `low_confidence` 的页，建议人工抽查。

缓存键只包含源文件和 `config.yaml`，不含代码版本。改完处理逻辑后重跑，请加 `--force`。

## 配置

改 `config.yaml`，常用项：

- `ocr.dpi`：扫描页渲染分辨率。300 适合印刷体；古籍/小字可到 400，速度约慢一倍。
- `ocr.use_source_res`：整页就是一张扫描图时按原图像素识别，不做无谓放大（有些 PDF 页面单位是 point，按 300 DPI 会被放大 4 倍）。
- `ocr.max_side_px`：渲染长边上限，防止超大页面爆内存。
- `crops.dpi`：截图分辨率，220 在文档里已经清晰。
- `figures.detect_uncaptioned`：扫描页无题注插图的边缘检测。误检多时关掉，仅靠题注定位。
- `layout.drop_headers_footers`：自动去掉页眉、页脚、页码（按跨页重复率和页边区域判定）。

## 关于 OCR 引擎的选择

本机 Ollama 里的 `qwen3:8b` 是纯文本模型，没有视觉能力，不能做 OCR。要用 Ollama 做 OCR 必须另拉视觉模型（如 `qwen3-vl:8b`、`qwen2.5vl:7b`），但这类整页 VLM 输出的是 Markdown，**不返回文字坐标**，无法据此裁出插图和表格，而且长书逐页生成有幻觉风险。所以本项目默认用专用 OCR 引擎，LLM 只适合后续做错字校对。

引擎对比（2026 年现状）：

| 引擎 | 中文印刷体 | 版面/图表 bbox | 8 GB 显存 | 安装难度 |
|---|---|---|---|---|
| RapidOCR（本项目默认） | 好 | 表格线+题注启发式 | CPU 即可 | 一条 pip |
| MinerU 2.5/3.x | 很好 | 有，含公式/表格 | 可用（pipeline 可纯 CPU） | 模型约 20 GB，较重 |
| PaddleOCR-VL | 最好（竖排、繁体、印章） | 有 | 0.9B 模型轻松 | Paddle 运行库在 Windows 上较折腾 |
| olmOCR-2 | 英文强，中文弱 | 有 | 7B 需 12 GB+，不适合 | 需 GPU 推理栈 |

**什么时候该上 MinerU**：书里图表密集、多栏排版、公式多，或扫描质量差、RapidOCR 出来的分段和图表位置明显不对。MinerU 直接产出 `content_list.json`（含每个 block 的 bbox 和图片路径），可以替换本项目的 OCR 分支，输出格式和 DOCX 组装不用改。

## 已知局限

- 扫描页的图表定位是启发式：优先靠题注匹配；无题注时靠边缘密度，可能漏检或误检。复杂版面建议上 MinerU。
- 多栏排版只做了简单的左右两栏切分；竖排古籍、三栏以上不支持。
- 文字层 PDF 的插图依赖 PDF 内嵌图片对象；纯矢量画的图（部分统计图）不会被识别。
- OCR 结果没有逐字校对，数字和专有名词可能出错；可用 `pages.jsonl` 定位低置信度页人工复核。
