# 桌面文件智能归档管家

> 《数智编程技术基础及应用》个人标志性成果 · 桌面应用
> Python 3.10 + pywebview + SQLite + OpenAI 兼容大模型

一款完全离线可运行的本地桌面工具：扫描杂乱文件夹 → 读取文档正文摘要 → AI 给出分类 / 重命名 / 查重建议 → 人工确认后安全移动 → 全程入库、支持一键撤销。

---

## ⬇️ 直接下载（Windows 用户）

1. 打开本仓库的 [**Releases**](../../releases/latest) 页面；
2. 下载 `desktop-file-archiver-v1.0.1.exe`（后续版本为 `desktop-file-archiver-*.exe`）；
3. 双击运行即可，**无需安装 Python 或任何依赖**。

> 单文件绿色版，约 26 MB。首次运行会在 exe 同目录生成 `data/` 文件夹保存数据库与日志；卸载直接删除 exe 与该文件夹即可。
> 若 Windows SmartScreen 提示未知发布者（未做代码签名），点「更多信息 → 仍要运行」。
>
> ⚠️ **请把 exe 放在纯英文路径的文件夹**（例如 `C:\Users\<用户名>\Downloads`）。程序界面基于 .NET Framework 的 WebView2 内核，路径含中文时 .NET 程序集加载会失败、导致无法启动。
> 运行环境：Windows 10 / 11（自带 .NET Framework 4.7.2+ 与 WebView2 运行时）。

> 🐞 **v1.0.0 已知问题（已在 v1.0.1 修复）**：v1.0.0 打包时漏掉了 pywebview 的 JS 桥接文件（`webview/js/*.js`），表现为界面一直显示「检测中…」、所有按钮点击无反应或报「后端尚未就绪」。请下载 **v1.0.1 或更高版本**。

---

## 一、项目结构

```
desktop-file-archiver/
├── main.py              # 应用入口：创建 pywebview 窗口、注册 Python API
├── api.py               # 前后端桥接层：所有供前端调用的方法（统一异常兜底）
├── db.py                # SQLite 数据库：5 张表的初始化与完整增删改查
├── scanner.py           # 目录扫描 + 文档正文提取（PDF/Word/PPT/TXT/MD）
├── ai_client.py         # 大模型调用、System Prompt、JSON 容错、本地规则降级
├── organizer.py         # 路径安全校验、安全移动、批次回滚
├── sample_gen.py        # 冷启动「一键生成示例杂乱文件夹」
├── paths.py             # 资源目录 / 数据目录 / 数据库路径解析（兼容 PyInstaller）
├── requirements.txt     # 依赖清单
├── archiver.spec        # PyInstaller 打包配置（单文件 exe）
├── build_exe.py         # 打包入口：规避 Python 3.10.0 的 dis 模块缺陷
├── build.bat            # Windows 一键打包脚本（调用 build_exe.py）
├── run_dev.bat          # Windows 一键运行脚本
├── LICENSE              # MIT 开源协议
├── smoke_test.py        # 不依赖界面的端到端自检脚本
├── ui/
│   ├── index.html       # 界面结构（左侧导航 + 右侧工作区，全内联 SVG 图标）
│   ├── style.css        # 现代桌面端样式（零外网依赖）
│   └── app.js           # 前端逻辑：调用 pywebview.api，渲染表格 / 图表 / 弹窗
├── preview/
│   └── mock_api.js      # 仅供浏览器预览界面用的假后端（不参与打包）
└── data/                # 首次运行自动创建，存放 archiver.db 与 error.log
```

> 数据库文件默认位于 **程序同级 `data/archiver.db`**（打包后为 exe 同目录 `data/`）；若该位置不可写，自动回退到用户目录 `%LOCALAPPDATA%\DesktopFileArchiver\data\`。关闭重开数据不丢失。

---

## 二、功能一览

| 模块 | 能力 |
| --- | --- |
| 智能归档 | 选择目录 → 扫描过滤（隐藏/超大/忽略后缀）→ 提取前 500 字 → AI 分析 → 表格预览（可改目录/文件名、可取消勾选）→ 确认归档 |
| 安全执行 | 自动建子目录、`shutil.move` 移动、同名自动追加序号、逐条入库、单文件失败不中断整批 |
| 一键撤销 | 历史批次按 `new_path → original_path` 逐一还原，清理空目录，批次状态改为 `rolled_back` |
| 历史与统计 | 批次列表 / 明细 / 删除、文件名与分类检索、打开文件 / 在资源管理器中定位、分类分布柱状图 + 近 7 天趋势图（纯 CSS/SVG，无 CDN） |
| 规则与设置 | 自定义规则（关键字 / 扩展名，启用禁用删除）、AI 接口（Base URL / Key / Model / 测试连接）、忽略后缀、示例生成器 |

### AI 与降级
- System Prompt 要求模型**只输出纯 JSON**：`{"items":[{"file_id","target_folder","new_filename","is_duplicate","duplicate_group","reason"}]}`。
- 无法判断（纯图片、加密/损坏文件无摘要）时 `target_folder` 置为 `"待人工确认"`，不编造。
- 后端对返回做正则截取 `{...}` + `json.loads` 容错，模型多输出文字也不会崩溃。
- **断网 / Key 无效 / 超时**：捕获异常后保留已扫描文件，展示提示横幅，并提供「降级为本地规则整理」按钮继续走通。
- **文件被占用 / 无权限**：`PermissionError/OSError` 跳过该文件并标红，不影响整批。
- **文档损坏/加密**：解析失败记空摘要，回退为仅按文件名分析。

---

## 三、本地运行

```bash
# 1. 安装依赖（建议 Python 3.10+）
py -m pip install -r requirements.txt

# 2. 启动
py main.py
```
Windows 也可直接双击 `run_dev.bat`。

首次进入是空状态引导页，点「生成示例杂乱文件夹体验」→ 选一个目录 → 自动生成 10 个示例文件 → 自动扫描 → 生成建议 → 确认归档 → 去「历史与统计」查看并演示一键撤销。

---

## 四、PyInstaller 打包（Windows）

```bash
py -m pip install -r requirements.txt
py build_exe.py          # 等价于对 archiver.spec 执行 PyInstaller，并规避 Python 3.10.0 的 dis 缺陷
```
产物：`dist/桌面文件智能归档管家.exe`（单文件、无控制台黑窗，双击即可运行）。
也可直接双击 `build.bat` 一键完成。

> **为什么要 `build_exe.py` 而不是直接 `pyinstaller archiver.spec`？**
> Python 3.10.0 自带的 `dis` 模块在分析 Pillow `Image.py` 的超大常量表时会抛 `IndexError: tuple index out of range`，导致 PyInstaller 分析阶段崩溃。`build_exe.py` 在调用 PyInstaller 前做了安全兜底补丁，只影响打包期静态分析，不影响应用运行。使用 Python 3.10.1+ 则无此问题，可直接执行 `pyinstaller archiver.spec`。

> 本仓库已配置 GitHub Actions（`.github/workflows/release.yml`）：推送 `v*` 标签会自动在 Windows 上打包并把 exe 发布到 Releases，无需本地打包。

> macOS 打包：`pyinstaller --noconfirm --clean --windowed --add-data "ui:ui" --name 桌面文件智能归档管家 main.py`，产物在 `dist/桌面文件智能归档管家.app`。

---

## 五、功能测试与异常场景验证清单

**核心流程**
1. 点击「生成示例杂乱文件夹体验」→ 选择空目录 → 应出现约 10 个文件并自动扫描。
2. 扫描后表格应显示：原文件名、建议目标目录、建议新文件名、AI 理由、重复标记。
3. 修改某个「建议目标目录」为空或「待人工确认」→ 标记应变为「待确认」。
4. 取消勾选部分文件 → 底部「已选择 N/总数」同步变化 → 确认归档。
5. 归档结果弹窗显示 成功/失败/总数；目标目录下出现分类子文件夹且文件已移动。
6. 进入「历史与统计」→ 批次列表出现该批次、统计卡片与图表更新。
7. 点「一键撤销」→ 确认 → 文件回到原位、批次状态变为「已撤销」。
8. 「已归档文件检索」输入关键字 → 出现结果 → 「打开」「定位」可用。
9. 删除历史记录 → 列表减少且数据库同步。

**异常场景**
10. 设置页填入错误的 Base URL / Key → 点「测试连接」→ 提示失败但不崩溃。
11. 扫描时故意让 AI 未配置 → 自动降级本地规则，横幅提示「未检测到 AI 接口配置…」。
12. 将某文件在资源管理器中打开占用 → 归档 → 该行标红「正在被其他程序占用或无权限，已跳过」，其余文件正常移动。
13. 放入一个损坏的 PDF / 带密码的 Word → 扫描不中断，摘要为空，仍按文件名给建议。
14. 空目录扫描 → 显示「该目录没有需要整理的文件」空状态。
15. 历史为空 / 搜索无结果 → 分别显示对应空状态文案。

**离线验证**
16. 断开网络 → 界面字体、图标、图表全部正常（无任何 CDN 请求）。

---

## 六、3 分钟演示建议脚本

1. **30s**：打开应用，讲定位——「本地桌面工具，数据全部存在本机 SQLite，不上传云端」。
2. **40s**：点「生成示例杂乱文件夹」→ 选目录，展示 10 个杂乱文件生成。
3. **50s**：自动扫描+分析，讲表格三要素：AI 分类理由、可编辑的目标目录/文件名、重复文件标记。
4. **30s**：确认归档，展示文件真实移动到分类子文件夹。
5. **20s**：历史与统计看板，讲累计数量与分类分布图。
6. **20s**：一键撤销，文件原样还原——「安全可回溯」。
7. **10s**：设置页展示自定义规则与 AI 接口可配置（兼容 Ollama 本地模型）。
