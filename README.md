# 桌面文件智能归档管家

实验报告名叫“实验三 · 递归与迭代.docx”，只记得上个月写过二叉树，该怎么找？在 **智能寻档** 输入“上个月写的二叉树实验报告”，可以按正文和修改时间找到它，再沿着共同关键词找到源码、笔记和课件。

**Windows x64 · v1.5.0**　[下载 MSI 安装版](https://github.com/ycmaiball/desktop-file-archiver/releases/download/v1.5.0/desktop-file-archiver-v1.5.0.msi) · [下载 EXE 便携版](https://github.com/ycmaiball/desktop-file-archiver/releases/download/v1.5.0/desktop-file-archiver-v1.5.0.exe) · [练习与说明材料](https://github.com/ycmaiball/desktop-file-archiver/releases/download/v1.5.0/desktop-file-archiver-v1.5.0-materials.zip) · [版本说明与校验值](https://github.com/ycmaiball/desktop-file-archiver/releases/tag/v1.5.0)

![智能寻档按二叉树找到 5 份资料。选中报告后可查看命中段落和 4 份关联材料。](docs/screenshot-finder.png)

## 一分钟体验智能寻档

1. 打开 **智能寻档 → 用示例试一试**，选择保存位置。程序在新目录写入 7 份虚构资料。
2. 确认练习目录、子目录和内容提取范围，点 **建立索引**。搜索“二叉树”应找到 5 份，选择 Word 报告，核对正文里高亮的词。
3. 点击 **上个月写的二叉树实验报告**，在右侧找到关联的 preorder.py，点 **定位文件**。再试试 **蓝色背景的活动海报**。
4. 换成自己的资料时，使用 **添加目录**。普通目录默认只收录本层文件信息。若要按内容查找，勾选正文提取。外部改动后点 **管理索引 → 刷新**，移除索引保留原文件。

全程可离线操作。开启内容提取会将正文片段以明文保存在本机。图片支持按边缘估计底色，扫描件不做 OCR。了解 [支持的格式、查询语法和隐私边界](docs/智能寻档.md)。

[首次使用](docs/screenshot-finder-start.png) · [选择范围](docs/screenshot-finder-consent.png) · [按时间和正文搜索](docs/screenshot-finder-report.png)

## 安装与智能归档

1. 在 Windows 10 或 11 x64 上运行 MSI。安装到当前账户，完成后启动，也可从开始菜单打开。选择便携版时，把 EXE 放到可写目录后双击。两种版本均需要 Edge WebView2 运行时。
2. 在首页点 **生成测试文件夹 → 同后缀对照**，选择一个存放位置。程序另建子目录，生成六份虚构文本。点 **立即扫描该目录**。在没有个人规则时，本地预览将其都归入“文档资料”。
3. 在 **规则与设置** 填入兼容 `/chat/completions` 的服务地址、模型名和必要的密钥，测试连接并保存。远程服务需要 HTTPS。本机已运行兼容模型服务时可用 `http://127.0.0.1:11434/v1` 这样的回环地址，模型名须与实际部署相符。安装包不附带模型或共享密钥。
4. 回到 **智能归档**，检查勾选范围和练习指令，点 **AI 智能分析**。选择允许读取摘要的方式，确认接收方与文件清单。通过 **查看分析步骤** 了解本次调用，用 **对比本地与 AI 建议** 核对资料归属。分类依据不足时可以保留原文件。
5. 修改目标目录或新文件名，保留原扩展名。点 **确认归档** 查看最终清单，再确认移动。之后可以从 **历史与统计** 撤回单个文件或整个批次。首次使用请先操作练习材料。

![同后缀练习的归档建议](docs/screenshot-plan.png)

截图来自实际界面，使用虚构文件和演示路径。归档演示使用固定模型答复，真实分类依赖所选模型。

[首次引导](docs/screenshot-home.png) · [本机预览](docs/screenshot-scan.png) · [发送确认](docs/screenshot-consent.png) · [分析步骤](docs/screenshot-steps.png) · [建议对照](docs/screenshot-comparison.png) · [归档报告](docs/screenshot-report.png) · [历史统计](docs/screenshot-history.png) · [规则与设置](docs/screenshot-settings.png) · [异常处理](docs/screenshot-fallback.png)

## 哪些信息会发送

| 操作 | 处理范围 |
| --- | --- |
| 建立索引、本地搜索、关联文件 | 本机 SQLite 检索。仅收录手动选择的目录，允许按名称检索，或额外读取支持的正文与图片底色。 |
| AI 扩展词 | 逐次确认后向配置的模型发送输入的搜索词和固定任务提示。程序不附加文件、路径、索引和结果。模型生成的词在本机匹配。 |
| 选择目录、本地规则整理 | 本机读取名称、大小、修改时间和文件标识，应用个人规则或后缀分类。扫描不会自动调用模型。 |
| 仅文件名 | 向确认的服务发送所选文件名、临时编号、本次指令和任务提示。不会提供正文、图片或内容比对。 |
| 按需读取摘要 | 除文件名和指令外可提供大小及修改时间。模型可以申请每份文档最多 500 字的正文节选及同组文件的相同内容编号。 |
| 仅本机模型 | 限制服务地址为 localhost、127.0.0.1 或 ::1。仍需自行确认该服务如何处理数据。 |
| 图片识别 | 在设置中开启视觉功能，并在本次分析单独勾选。仅在许可范围内按需发送压缩图片，每次最多 6 张。 |

程序不会把完整目录路径或整套本地规则作为模型的请求字段。文件名、指令、节选和图片本身可能含个人信息。请先核对内容及服务提供方的处理方式和费用。测试连接使用测试语句及可选示例图片。

**调用限制**　一次分析最多 100 份，按每组 20 份、最多 3 轮规划处理。每次可在本地比对最多 128 MiB 内容，跨组资料不会一起比对。停止会阻止后续轮次，已发出的请求可能需要等本轮结束。服务不可用时可重试或选择本地规则。离线规则无法根据正文理解分科、社团通知等要求。

**时间范围**　对“今天”“昨天”“本周”“上周”“最近 7 天”等明确的正向条件，先按本机时区的文件修改时间筛选。最近 N 天含今天，周一为每周第一天。否定或组合条件请检查分析前列出的文件，必要时手动取消勾选。

## 规则、报告与恢复

- 具体关键字优先于扩展名。关键字越长越优先，同等条件下较新的规则优先。规则与模型目录冲突时需单独核对。被指令跳过和未核对的条目不会因全选而自动加入。
- 手动改目录后，可在归档结果中检查候选规则匹配哪些原文件。扩展名可能覆盖整个类型，默认不勾选。保存后重扫即可验证。
- 采纳率以有完整模型建议且实际移动成功的文件为分母，目录和文件名都采用原建议才算采纳。重名自动加序号不扣分。这项指标描述采纳情况，分类正确性仍需对照原文判断。
- 移动前检查原件标识和目标路径。完全就位的文件直接跳过，同名冲突按设置加序号或提示失败。不会主动删除重复文件。已有文件请自行备份。
- 撤回会检查已归档文件。原位置重名时另存为 `_还原_N`。若文件被占用，关闭占用它的程序后重试。文件丢失、被替换或被修改时请先核对。删除历史会移除对应的撤回入口，保留磁盘文件。
- 默认跳过隐藏项、链接、部分系统和临时后缀及超过 200 MB 的文件。加密文档、旧式 Office 格式和扫描版 PDF 可能提取不到正文。

## 从旧版升级

v1.4.0 的历史和规则继续可用。原归档目录不会自动进入寻档。首次进入寻档时在原数据库旁建立独立的 `archiver.db.finder.sqlite3`。卸载保留本机数据，如需清理，请先在“管理索引”移除对应目录。

退出旧版，在 **规则与设置** 核对数据库位置并备份 `data`。继续使用便携版时把新 EXE 放在原程序目录。MSI 默认使用 `%LOCALAPPDATA%\DesktopFileArchiver\data`，不会主动搜索别处的便携库。如果要转移历史，先退出两个版本，复制备份到空的目标数据目录，避免覆盖已有库。旧记录缺少新版本的原件标识和决策快照，撤回前需自行核对。

新密钥优先存入 Windows 凭据管理器。旧密钥迁移成功后才会清空旧库字段，失败会在设置页提醒。系统凭据服务不可用时，新输入的密钥只在当前进程中使用。切换接口时需重新填写密钥。卸载保留本地数据，若要清除凭据，请在卸载前点击设置页的 **清除**。旧备份仍可能包含原来的密钥，勿将备份上传到公共仓库。

## 代码结构

| 路径 | 职责 |
| --- | --- |
| `main.py`、`api.py`、`ui/` | 桌面窗口、页面与本机接口，界面资源随包分发 |
| `scanner.py`、`sample_gen.py` | 扫描元数据、提取节选、压缩图片和生成三类练习 |
| `finder_index.py`、`finder_query.py`、`finder.py` | 管理本地索引，解释时间、类型和关键词，展示匹配和关联理由 |
| `review_session.py` | 保存本次预览，核对一次性授权、选择和修改，生成归档报告 |
| `planner.py`、`ai_client.py` | 日期筛选、按编号请求资料、分轮规划、校验建议、匹配本机规则 |
| `organizer.py`、`db.py` | 路径与身份核对，移动与撤回，五张 SQLite 表和旧库迁移 |
| `credentials.py`、`paths.py` | 接口地址与密钥、资源路径和数据目录 |
| `installer/`、`archiver.spec` | 每用户 MSI、便携版与独立测试机自检 |

## 运行、测试与构建

Windows x64 上建议使用 Python 3.12。在项目根目录运行以下 PowerShell 命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

```powershell
.\.venv\Scripts\python.exe -m unittest test_file_safety test_review test_finder
.\.venv\Scripts\python.exe smoke_test.py
.\.venv\Scripts\python.exe test_agent_vision.py
.\.venv\Scripts\python.exe build_exe.py
.\.venv\Scripts\python.exe installer\build_msi.py C:\tools\wix314
```

最后一步指定含 `candle.exe` 和 `light.exe` 的 WiX 3.14 工具目录。`build.bat` 可直接构建便携版，设置 WiX 安装根目录变量 `WIX` 后也会构建 MSI。`dist/` 生成的文件不提交到 Git。

界面测试需要 Node.js、Playwright 和 Edge。设置 `PYTHON_EXE` 为已装依赖的 Python 路径后运行 `node tests/ui.cjs`。脚本在临时目录通过标准输入连接真实 Python 接口，使用固定模型回复，覆盖授权、核对、纠偏、移动、撤回、故障与取消、寻档练习、关联跳转、扩词确认、索引管理及小窗口布局。浏览器打开 `ui/index.html?preview` 只加载演示数据。

[v1.5.0 Windows 运行记录](https://github.com/ycmaiball/desktop-file-archiver/actions/runs/52063753826)显示，45 个单元测试、64 项基础自检和 21 项指令与视觉检查均通过。测试机还验证了安装、开始菜单、WebView2 启动、8 份文档和 2 张图片的解析、PDF 正文检索、卸载及数据库保留。静默安装到启动自检完成用时 16.92 秒，仅代表该次运行。

## 课程材料

- [v1.5.0 智能寻档说明](docs/智能寻档.md) · [操作与验收](docs/演示与验收.md)
- v1.4.0 作品说明快照　[Word](docs/作品说明文档.docx) · [PDF](docs/作品说明文档.pdf)
- v1.4.0 AI 使用说明快照　[Word](docs/AI使用说明.docx) · [PDF](docs/AI使用说明.pdf)
- [版本记录](CHANGELOG.md) · [MIT 许可](LICENSE)

公开材料不含姓名、学号、私人视频或虚构试用反馈。课程提交时请在私人副本中补充本人核验结果和视频链接。
