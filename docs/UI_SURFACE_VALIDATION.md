# 导航选中面、卡片边线与底栏活动状态验收

2026-12-15，0.9.1b4 的界面收尾。不修改设置字段或任务数据。

## 范围

评审和交互稿中的信息架构已在此前版本落地：独立发现榜单、官网入口移入设置、侧栏 Bottom Dock、解析后才显示入队栏、剪贴板确认、上下文批量栏、任务详情 Inspector、任务缩略图、直播行内监控与写入速率图、引擎入口和高可读玻璃预览。本轮只处理仍然可见的三处差异：

- 主导航和工作区页签的选中态由品牌浅底改为原型的**中性抬升胶囊**，保留品牌色图标和文字。
- 卡片轮廓采用更接近原型的柔和浅色线，同时保留输入框、下拉框和复选框的清晰边界。
- 底栏下载／录制胶囊区分空闲、传输和录制状态，并显示实时速率。

验证过程中还发现并修复了状态栏临时消息与左侧工具／空间状态在首次显示或主题切换后重叠的问题。

## 实现

- 共用绘制函数绘制不透明 `surface` 胶囊、1px `card_border` 和轻微错位阴影。主导航保留现有淡入淡出和按下层，重新设置选中态时从当前进度继续。工作区页签在主槽上绘制同一胶囊，选中项的样式表底色和边框改为透明，避免双重描边。登录等普通 `QTabBar` 不变。
- 外观设置中的工作区预览改用同一绘制函数和颜色，侧栏选中项也使用品牌色文字。
- `card_border` 改为由 `surface` 与 `border` 按 24% 混合。它是容器线，不是控件边界；输入框、下拉框和复选框继续使用原 `border`，滚动条颜色未改。
- 底栏按钮新增内部 `activityTone` 属性。空闲显示「下载 N」「录制 N」；下载存在实际传输速率时显示「● 下载中 N · 速率」，只有排队、暂停或合并任务时仍显示「下载 N」；录制会话存在时显示「● 录制中 N」并追加可用的写入速率。可访问名称去掉装饰圆点，改为「下载中，N 项，总速率 …」「录制中，N 场，写入速率 …」。
- 状态栏记住通过 `addWidget` 加入的普通控件，并在临时消息、显示和样式变化后重新隐藏它们；消息清空后恢复显示。这样避免与左侧工具／空间信息叠字。没有增加定时器。

选中态同时依靠胶囊形状、细边、字重、品牌色图标和独立键盘焦点，不单独依赖颜色。

## 边界与对比度

交互控件边界继续保持非文本对比度要求；原型中的 `#dcd5e8` 未用于输入框、下拉框或复选框，因为它在白底上的对比度约 1.4:1。容器线保持更安静的层级：

| 配色／模式 | 控件边界与表面 | 卡片轮廓与表面 | 品牌选中文字与表面 |
|---|---|---|---|
| 星河浅色 | 3.72:1 | 1.30:1 | 6.15:1 |
| 星河深色 | 3.94:1 | 1.35:1 | 8.34:1 |
| 晴海浅色 | 3.84:1 | 1.31:1 | 5.99:1 |
| 晴海深色 | 4.11:1 | 1.34:1 | 7.32:1 |

选中胶囊在壁纸上保持不透明，因此选中文字的背景不随壁纸变化。录制活动态使用现有 `danger`／`danger_surface`，下载活动态使用品牌 `selection`／`active_text`。

## 验证截图

完整矩阵共 24 张，覆盖星河／晴海 × 浅色／深色：900px 紧凑侧栏的空闲与活动下载页、1120px 的下载／任务／直播页，以及带内置壁纸的任务页。截图使用离线演示数据，未读取 cookie、真实下载记录或网络。

![星河浅色下载页：选中导航、页签和实时活动胶囊](images/ui-surface/surface-star_trail-light-download-1120.png)
![任务中心：选中页签与活动底栏](images/ui-surface/surface-star_trail-light-tasks-1120.png)
![直播录制：选中页签与录制活动态](images/ui-surface/surface-star_trail-light-live-1120.png)
![星河浅色空闲下载页与紧凑侧栏](images/ui-surface/surface-star_trail-light-idle-900.png)
![星河浅色活动下载页与紧凑侧栏](images/ui-surface/surface-star_trail-light-compact-900.png)
![晴海深色任务中心](images/ui-surface/surface-bilibili_blue-dark-tasks-1120.png)
![壁纸上的选中导航、页签和活动底栏](images/ui-surface/surface-star_trail-light-wallpaper-tasks-1120.png)

`surface-checks.json` 记录四套配色下的空闲与活动文字、可访问名称。完整截图和该次运行的证据保存在 `build/surface-check/`。

README 与用户指南引用的六张界面截图（下载深浅、发现榜单、任务中心、直播录制、外观）也已使用同一离线脚本和当前界面刷新。

## 验证结果

- 新增 `tests/test_ui_surface.py` 的 17 项回归覆盖：控件与容器对比度、壁纸上的不透明胶囊、导航和页签的实际绘制像素、外观预览使用共用绘制函数、活动文案与可访问名称、属性变化才重新 polish、下载和录制状态组合、125%／150% 字体下的底栏容量，以及状态栏消息在显示和主题切换后的控件可见性。
- 相关界面回归：269 项通过、1 项跳过。
- 完整离屏回归：**1563 项通过、6 项跳过**，耗时 608.28 秒；跳过项与现有平台／环境条件相关，未新增跳过。
- macOS Cocoa 原生专项 `tests/test_ui_surface.py`：**17 项通过**。
- Ruff、源码编译和 `git diff --check` 均通过。

Windows 发布流水线首次运行时，大字体状态栏测试在样式切换后立即读取了控件可见区域，当时嵌套布局尚未完成。测试现已等待布局稳定后再断言，产品布局未改动。

## 复现

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_ui_surface.py
QT_QPA_PLATFORM=offscreen .venv/bin/python -m scripts.capture_docs_screenshots \
  --surface-only --output-dir build/surface-check
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
.venv/bin/ruff check bilibili_downloader tests packaging_hooks scripts
.venv/bin/python -m compileall -q bilibili_downloader tests scripts
git diff --check
```

本机为 macOS，离屏 Qt 6 后端；窗口截图不包含系统合成的标题栏按钮。Windows 原生字体、分数缩放和实际桌面合成仍以对应平台验证为准。
