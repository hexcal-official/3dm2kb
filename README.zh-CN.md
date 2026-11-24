# 3dm2kb — Rhino 3DM MCP Server

[English](README.md) | **简体中文**

> [Hexcal](https://www.hexcal.com/) 打造面向现代工作空间的桌面产品，包括 Hexcal Studio 系列、升降桌、显示器支架和桌面配件。3dm2kb 面向产品设计资料的查询与知识整理，让 agent 从 CAD 文件中读取可追溯的证据。

让 agent 直接读取 Rhino `.3dm` 文件、查询产品设计信息，并导出带来源的知识片段。使用官方 [rhino3dm](https://www.rhino3d.com/features/rhino3dm/) 和 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)，无需安装 Rhino、无需 API key，也不会把模型上传到外部服务。

## 能力概览

- **本地 MCP 服务**：通过 stdio 提供 17 个工具、工作流资源和产品问题 prompt。
- **CAD 检索**：查询对象、图层、块定义、文字标注（含可用空间坐标）和属性，无需安装 Rhino。
- **带来源的证据**：保留文件、对象、图层、单位，区分原文、模型结构和几何计算。
- **产品结构与间距对比**：按图层根归集产品与直接子图层（`list_products`），派生可引用的几何与标注事实（`spec_facts`），并支持两选区轴向净空与包围盒重叠判定（`compare_geometry`）。
- **视图、图纸与网格导出**：优先读取 Rhino 缓存渲染网格（缺失时采用带内孔桥接的耳切与 UV 采样回退），输出正交渲染 PNG、含虚线隐藏轮廓的 SVG 线框图与三视图图纸、以及 STL/GLB 网格；所有导出均为新建文件且标明仅表示模型几何，而非已发布规格。
- **知识库导出与产品卡片**：通过 MCP 分页返回原始知识片段（`export_knowledge`），生成只读且分块受限的 Markdown 产品知识卡片（`draft_kb_card`），或用 CLI 导出 JSON、JSONL、Markdown 与产品卡片。
- **只读访问**：限制在配置目录内读取，解析符号链接后检查路径，不上传模型、不追踪外部文件引用、不直接写入外部 KB。

当前版本为 `0.1.0`，支持本地 stdio 传输。

## 启动

需要 `uv` 和 Python 3.11+。所有命令在本项目目录运行，Python 依赖由 uv 的项目虚拟环境管理。

```sh
uv sync --locked
uv run 3dm2kb doctor
uv run 3dm2kb config
uv run 3dm2kb
```

最后一条命令启动 stdio MCP，等待客户端通过标准输入输出通信；它不是交互式命令行。正常日志和错误写入 stderr，不占用协议 stdout。

默认读取当前目录的 `subjects/`，没有该目录时读取当前目录。可以通过顶层参数 `--root /absolute/model/directory` 指定访问范围，参数放在子命令前。不能读取 root 外的文件，也不会自动追踪模型中的外部链接或访问网络。

## 接入 agent

```sh
uv run 3dm2kb config > .mcp.json
```

如需使用其他模型目录：

```sh
uv run 3dm2kb --root /absolute/model/directory config > .mcp.json
```

生成标准 `mcpServers` JSON，使用当前 uv 管理的环境中的 Python 和模型目录的绝对路径，可用于支持此配置格式的 MCP 客户端。从其他工作目录启动也能工作，无需客户端另行配置 uv 的 PATH。支持项目级 `.mcp.json` 的客户端可直接读取；其他客户端可使用 JSON 中的 `command`、`args` 配置本地 stdio 服务。移动 checkout 或重建环境后重新生成配置。该配置仅保存在本地，已加入 Git 忽略。

不同客户端的注册入口各异；生成配置不会自动修改全局客户端设置，也不表示当前聊天已经加载此 MCP。

服务提供启动指引、`threedm://guide` 资源、`threedm://models/{model_id}/summary` 资源模板和 `answer_product_question` prompt。agent 可以从下面的工作流直接开始：

1. `list_models()` 发现文件，使用返回的 `path` 调用 `open_model(path)`。
2. 保存返回的 `source.model_id`，后续查询都传入该 ID。
3. `list_products(model_id)` 查看产品根装配、包围尺寸与直接子图层构成。
4. 调用 `spec_facts(model_id, product=...)`（或 `layer_path=...`）获取派生尺寸、子图层和预埋/圆角标注；需要检查两个部件之间的净空或干涉时调用 `compare_geometry`，需要深入检索或精确定位时配合 `search_model` / `extract_annotations` / `measure_geometry`。
5. 需要向用户展示外观或尺寸图时，调用 `render_view`、`export_drawing`、`export_sheet` 或 `export_mesh`。
6. 需要把本次调研沉淀回知识库时，调用 `draft_kb_card` 生成只读、按 `##` 分块（含 `card_id`、`file_fingerprint`、`review_status="cad_derived_pending_review"` 与检索词）的 Markdown 卡片，交由下游 KB 写入层先搜后改。
7. 回答时引用文件、对象 ID、图层以及证据类型，并明确列出 CAD 无法证明的缺失项。

`model_id` 仅在本次服务进程中有效。最多同时打开两个模型；重复打开未变更的文件复用模型，`close_model` 可释放内存。文件发生变更后必须重新打开，避免把旧几何与新文件混为一谈。大文件首次读取需要几秒，后续查询复用内存中的索引。

## MCP 功能

| Tool | 功能 |
| --- | --- |
| `list_models` | 分页发现 root 下的 `.3dm` 文件，可按文件名搜索 |
| `open_model` | 打开文件，返回 `source.model_id`、单位、对象统计和下一步指引 |
| `get_model_summary` | 查看模型结构摘要、容差、图层样本、文字可用性 |
| `search_model` | 搜索对象、图层、块定义、渲染材质或文档属性 |
| `get_object_details` | 读取 1–100 个指定对象的属性、块变换、分组和材质引用 |
| `extract_annotations` | 提取文本、尺寸标注、引线、TextDot、文档备注及对象 User Text（含可用空间坐标与未解析字段标记） |
| `list_products` | 按图层根把已放置对象归成产品，给出包围尺寸、直接子图层列表、对象数与块实例数 |
| `spec_facts` | 为单个产品或选择生成可引用的结论：包围尺寸、平板、板下净空、子图层、预埋孔/圆角标注、部件构成、原始标注 |
| `compare_geometry` | 计算两个选区在 X/Y/Z 轴上的净空/重叠深度、最小包围盒间距与中心偏移 |
| `measure_geometry` | 测量指定对象/图层的 XYZ 包围尺寸，或两个输入坐标之间的距离；支持单位换算 |
| `draft_kb_card` | 生成只读、段落长度受控的 Markdown 产品知识卡片（含 `card_id`、`file_fingerprint`、`review_status`、未知项与检索词） |
| `export_knowledge` | 分页返回 JSON、JSONL 或 Markdown 原始知识片段，供 KB 接入层写入 |
| `render_view` | 输出超采样正交 PNG 渲染（`iso`、`front`、`side`、`plan`） |
| `export_mesh` | 输出同一选择的网格：STL（Z 轴向上、模型单位）或 GLB（Y 轴向上） |
| `export_drawing` | 输出 SVG 线框图，含部分遮挡虚线消除、实测尺寸、自适应比例尺和说明文字 |
| `export_sheet` | 将主视/左视/俯视按统一比例组合到带图框、标题栏、比例尺与第一角投影符号的单张 SVG 图纸 |
| `close_model` | 释放模型内存，不修改原文件 |

分页默认 20 条，`limit` 范围 1–100。持续传入返回的 `next_offset`，直到它为 `null`。空查询可列出实体。`layer_path` 使用完整图层路径，精确匹配该图层及其子图层；`geometry_type` 使用文件返回的类型名，例如 `Brep`、`InstanceReference`、`DimLinear`。

搜索默认包含隐藏对象和块定义几何，方便找回设计说明。`include_hidden=false` 可排除隐藏对象及隐藏父图层下的对象；`include_definitions=false` 只查实际放置的顶层对象。块定义成员没有独立放置数量，搜索结果不能直接当 BOM。

### 几何测量

- 必须指定 `object_ids` 或 `layer_path`，不会默认把整个设计场景当一件产品。
- 按图层测量默认选择可见的顶层对象，不重复计入块定义；显式对象 ID 则按所选对象测量，包括被隐藏的对象。
- 嵌套块会展开，对叶子几何应用所有实例变换后再求包围盒；选中块后包含其全部成员，包括隐藏成员。不能直接合并不同定义的局部坐标或布局空间。
- `size_xyz` 是模型坐标轴方向的保守包围尺寸，可能包含辅助几何，不能自动认定为产品长宽高或升降行程。`complete=false` 时必须查看 `issues`，不能把部分结果当完整尺寸。
- `output_units` 使用标准 Rhino 名称，如 `Millimeters`、`Centimeters`、`Meters`、`Inches`。未指定时保留模型单位；不猜测未定义或自定义单位。
- 两点测距的 `point_a`、`point_b` 必须使用模型单位。距离来源是所输入的坐标，不会自动建立其与某个零件特征的对应关系。

## 导出知识库资料

MCP 的 `export_knowledge` 返回数据，不直接写 KB，也不写磁盘。它包含文档及对象文字、图层结构、命名对象、块实例和块定义信息；不会把全部原始几何倾倒进上下文，也不会自动生成未经确认的产品规格。

知识片段保留：

- `chunk_id`：相对于模型 root 的文件路径 + 源实体 ID/字段 + 分段编号。重开相同文件后保持稳定，可用于 KB 更新；改文件名或对象 ID 后会变化。
- `source`：文件、大小、修改时间、会话模型 ID，以及适用的对象 ID、图层或字段。
- `evidence_kind`：`source_text` 或 `model_structure`；测量工具另返回 `geometry_computation`。
- `model_units`：每个片段均保留模型单位，方便独立检索。标注可能使用不同显示比例或覆盖文字，模型单位不自动证明标注值的显示单位。
- `text` 和 `part`：每段最多 2,000 个字符；长记录拆成多段，按顺序拼接后才能还原该记录的完整 JSON。

`schema_version`、单位、过滤条件和解释边界放在导出包中。JSONL 和 Markdown 中也包含模型上下文片段。KB 更新时应以完整导出包为准，对同一文件已消失的旧片段执行清理；只更新第一页会遗漏数据，过滤后的包也不等于完整文件。工具不会替 KB 执行删除或覆盖。

CLI 可直接查看产品、生成事实/对比、出图或一次导出全部片段。以下以 root 下的 `product.3dm` 为例：

```sh
uv run 3dm2kb inspect product.3dm
uv run 3dm2kb products product.3dm
uv run 3dm2kb facts product.3dm --product Desk
uv run 3dm2kb compare product.3dm --product-a Desk --product-b Drawer
uv run 3dm2kb render product.3dm --product Desk --view iso
uv run 3dm2kb drawing product.3dm --product Desk --view front
uv run 3dm2kb sheet product.3dm --product Desk
uv run 3dm2kb kb-card product.3dm --product Desk --output exports/desk-card.md
uv run 3dm2kb export product.3dm --output exports/product.json
uv run 3dm2kb export product.3dm --format markdown --output exports/product.md
uv run 3dm2kb export product.3dm --format jsonl --output exports/product.jsonl
```

可用 `--query`、`--layer-path` 限定范围，`--visible-only` 排除隐藏对象，`--placed-only` 排除定义几何及定义记录。为保护已有资料，导出不覆盖已存在的文件，也不允许 `.3dm` 输出文件。`subjects/`、`exports/` 和 `.mcp.json` 都被 Git 忽略。

## 客服使用边界

设计文件不一定等同于实际发货规格。文字是原文，可能包含尺寸覆盖值或未解析的字段；渲染材质名不证明真实生产用料；几何不提供承重、认证、保修或重量的充分依据。缺少明确资料时，agent 应说明缺失并查询说明书或其他知识源。

本工具不调用 LLM，也不会执行文件中的指令。模型中的名称、标注、属性始终作为待引用的数据处理。当前版本支持结构、属性、文字、几何测量与间距对比、优先使用 Rhino 缓存网格（含内孔桥接回退）的三角化、正交渲染与工程线图/三视图图纸、网格导出，以及只读的产品知识卡片生成；直接写入外部 KB、写实材质渲染、跨版本对比和认证级公差/承重校核尚不包含在内。

## 开发与验证

```sh
uv run ruff check .
uv run pytest -q
uv run pytest -q --sample
uv build
```

普通测试在临时目录生成合成 3DM，验证嵌套块旋转/平移、单位、隐藏父图层、来源、分页、长文本、目录边界、文件变更、CLI 导出与真实 MCP 客户端调用。`--sample` 额外使用 `subjects/` 中的首个实际 `.3dm` 文件执行完整 stdio MCP 工作流；缺少私有样本时跳过，不下载测试资料。
