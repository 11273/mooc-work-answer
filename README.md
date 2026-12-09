# MOOC 智慧职教助手

[![GitHub stars](https://img.shields.io/github/stars/11273/mooc-work-answer?style=flat-square&logo=github)](https://github.com/11273/mooc-work-answer)
[![GitHub forks](https://img.shields.io/github/forks/11273/mooc-work-answer?style=flat-square&logo=github)](https://github.com/11273/mooc-work-answer)
[![GitHub issues](https://img.shields.io/github/issues/11273/mooc-work-answer?style=flat-square&logo=github)](https://github.com/11273/mooc-work-answer/issues)
[![GitHub downloads](https://img.shields.io/github/downloads/11273/mooc-work-answer/total?style=flat-square&logo=github)](https://github.com/11273/mooc-work-answer/releases)

> 🎓 智慧职教平台学习管理工具，通过官方 API 接口实现学习进度跟踪与辅助功能

## ✨ 特色功能

### 🤖 AI 学习辅助`DeepSeek`

- 旧版 AI 学习辅助代码保留，尚未接入当前平台菜单；当前可用功能为学习管理和题目导出。

### 📚 多平台支持

| 平台 | 地址                                                     | 说明 | 状态 |
| :--- |:-------------------------------------------------------| :--- | :--- |
| **职教云** | **[前往项目仓库](https://github.com/11273/zjy-work-answer)** | 职教云平台请使用专用版本 | ✅ 运行中 |
| **常规 MOOC** / **AI 优课** | [ai.icve.com.cn](https://ai.icve.com.cn/)              | 支持学习管理、题目导出 | ✅ 运行中 |
| **资源库** | [zyk.icve.com.cn](https://zyk.icve.com.cn/)            | 支持学习管理功能 | ✅ 运行中 |
| ~~智慧职教-课堂版~~ | -                                                      | 已停止支持 | ❌ 已下架 |
| ~~智慧职教-旧版~~ | -                                                      | 已停止支持 | ❌ 已下架 |

### 🔧 核心功能

| 功能类型        | 智慧职教版 | 职教云版 | 功能描述                       | 状态   |
| --------------- | ---------- | -------- | ------------------------------ | ------ |
| 📖 **学习管理** | ✅         | ✅       | 通过 API 接口管理课程学习进度  | 已完成 |
| 💬 **讨论辅助** | 🔄         | ❌       | 旧版实现保留，尚未接入当前平台入口 | 待适配 |
| 📝 **学习辅助** | 🔄         | ❌       | 旧版 AI 流程尚未接入当前平台入口 | 待适配 |
| 📤 **题目导出** | ✅         | ❌       | 导出作业/测验/考试题干与正确答案| 已完成 |
| 📋 **作业辅助** | 🔄         | ✅       | 辅助完成课程作业，提供解题思路 | 开发中 |
| 🎯 **评估辅助** | 🔄         | ❌       | 在线评估辅助功能，提供参考答案 | 规划中 |

**版本说明**：

- **智慧职教版**：支持 MOOC、AI 优课、资源库等平台
- **职教云版**：专门针对职教云平台优化 - [前往项目 >>>](https://github.com/11273/zjy-work-answer)

## 🚀 快速开始

### 💾 下载安装

#### 方式一：直接运行（推荐新手）

1. 前往 [Releases](https://github.com/11273/mooc-work-answer/releases/latest) 下载最新版本
2. 选择对应系统和架构的可执行文件：Windows x64、Linux x64、macOS x64 或 arm64
3. Windows 运行 `.exe`；macOS / Linux 执行 `chmod +x 文件名` 后在终端运行

#### 方式二：源码运行（开发者）

```bash
# 1. 克隆项目
git clone https://github.com/11273/mooc-work-answer.git
cd mooc-work-answer

# 2. 安装 uv 后，使用锁文件准备 Python 和依赖
# uv 安装说明：https://docs.astral.sh/uv/getting-started/installation/
uv sync --locked

# 3. 运行程序
uv run StartWork.py
```

# 3. 运行开发模式（可选）

```bash
uv run StartWork.py -dev
```


### 🔧 环境要求

- **Python**: ≥ 3.12.16；项目固定使用已包含安全补丁的 3.12.16，`uv` 会按 `.python-version` 准备环境
- **操作系统**: Windows / macOS / Linux
- **网络**: 稳定的互联网连接

## ⚙️ 技术说明

### 🔍 技术原理

- 通过调用智慧职教官方 API 接口进行数据交互
- 单线程运行，确保操作时间控制在合理范围
- 已在 38+ 课程中进行兼容性测试

### 🛡️ 安全机制

- 遵循正常用户操作节奏
- 合理的随机时间间隔设置
- 单线程运行，降低系统负载

## 📖 使用指南

### 📋 操作步骤

1. **启动程序**: 运行 `StartWork.py` 或下载的可执行文件
2. **登录账号**: 浏览器 OAuth 完成登录
3. **选择功能**:
   - 学习管理（刷课/进度）：保留仅处理进行中课程的筛选
   - 导出题目：选择课程状态 → 多选课程 → 选择格式 → 确认答案和未交卷范围 → 选择作业/考试/测验
4. **程序执行**: 程序通过 API 接口辅助完成相关任务
5. **查看结果**: 实时显示执行进度；题目导出结果在 `tiku/<课程名>/`

### 🔐 浏览器显示登录成功，程序却提示登录失效

浏览器可能保留了过期的登录信息。程序会在收到 OAuth 回调后，继续检查平台是否返回有效访问令牌，并读取账号信息验证登录；验证失败时会停止后续课程请求和导出，并提示重新登录。

请先在官网退出账号后重新登录，或使用无痕窗口打开程序提供的登录链接，完成后回到程序选择重试。浏览器复用旧会话时，仅重新打开同一登录链接可能仍返回失效信息。终端中最多可重试 3 次；非交互运行会以失败状态退出。网络或接口响应异常会单独提示，请按提示检查连接。

### ⏱️ 完成度与学习时长

- **课件完成度和平台学习时长分别统计**。进度保存请求成功、`studySpeed` / `speed` 达到 100%，都不代表学习时长已经达标。
- 常规 MOOC / AI 优课的视频和音频默认按媒体时长真实计时，跟随官网约 5 秒一次的上报节奏，末段按实际经过的时间取整。不再一次提交整段视频时长。每次上报后读取平台记录确认入账，完成度和累计时长都满足目标才完成默认任务。
- 选择“指定目标累计时长”可输入每个视频/音频的目标秒数，例如 600 表示累计达到 600 秒：已有 450 秒只补 150 秒，已有 600 秒则跳过。目标短于媒体时长时允许保留部分进度。该选项是累计目标，不是每次运行额外增加的时长。
- 已完成但时长不足的媒体也会继续补差额；Ctrl+C 停止时保存实际经过的末段，重新运行先读平台记录再继续。请求失败或超时会先回读确认，不会直接重发可能已入账的请求。资源库保持原有处理方式。
- MOOC 学习管理处理每门课程后，会读取平台课件学习记录，显示记录的学习时长、视频时长和两者的比例，并提示已完成但记录时长不足的视频（最多展示 5 个示例）。非视频课件的学习时长不计入视频对比比例。
- `--check` 会显示待补时间和只读核对结果，不等待、不上报。接口失败或已有记录的时长字段缺失会显示错误或未知，不会当成 0 秒或已达标。平台按整秒记录，小数媒体时长按官网取整规则比较。
- [Issue #199](https://github.com/11273/mooc-work-answer/issues/199) 已用测试账号对照官网播放、单课件记录和进度详情分析。程序显示的是平台确认的累计时长，计时指程序实际运行时间；课程成绩、学习资格和是否达标仍以官网课程要求为准。

### 📤 题目导出说明

- **适用平台**: 常规 MOOC / AI 优课（`ai.icve.com.cn`）
- **导出内容**: 题干、选项（正确项加粗）、正确答案、解析；判断题答案为「正确 / 错误」
- **我的答案**: 默认**不写入**文档；导出时 `导出文档写入我的答案 [y/n]` 选 `y` 才追加（取自已交卷作答记录）
- **选择流程**:
  1. 选择课程状态（进行中 / 未开始 / 已结束 / 全部），多选课程（`all` / `1,3` / `1-3`）
  2. 选择导出格式：Markdown / Word（.docx）/ 两者
  3. 确认是否写入我的答案、是否包含未交卷试卷（两项均默认 n）
  4. 选择导出范围：作业 / 考试 / 测验 / 全部
  5. 范围含测验时，选择导出模式：
     - **单个/多个章节测验**：手动选择要导出的测验
     - **所有章节测验（每个章节一个文件）**
     - **所有章节测验（所有章节一个文件 / 合并）**
- **输出格式**: `tiku/<课程名>/` 下 `.md` 和/或 `.docx`；
- **题图**: Markdown 保留图片链接；Word 保留可点击的“查看原图”链接
- **答案**: 选择题映射 A/B/C，判断题映射正确/错误；填空和问答保留原文大小写与数值
- **历史已交卷内容**: 优先读取最近一次交卷记录，未作答题目不会混入旧作答或草稿答案
- **Word 排版**: 微软雅黑；第 1 页封面、第 2 页目录、正文页码从 1 起、章节奇数页起、题目不跨页
- **开发模式**: `python StartWork.py -dev` 时控制台保留 `[时间戳] ::` 日志，并额外写试卷 `.json`、`raw/` 与根目录 `tiku/summary.*`；正式模式控制台无时间戳前缀
- **注意**:
  - 默认仅导出已交卷内容；显式包含未交卷试卷时，`GET paper` 可能创建作答记录或开始计时
  - 我的答案仅在已交卷记录中存在；未交卷的测验没有我的答案
  - `-dev` 的 `raw/` 可能含姓名/学号，请勿公开分享

### 🔎 只读兼容性检查

```bash
uv run StartWork.py --check
```

选择“学习管理”后，可检查当前 MOOC 或资源库课程目录、课件类型、时长和页数；该模式不保存学习进度。选择题目导出时仅允许读取已交卷内容。平台旧课件缺少时长时会提示并跳过，不会猜测时长。

回归测试：`uv run python -m unittest discover -s tests -v`。当前菜单提供学习管理和题目导出；旧版讨论、AI 答题和自动交卷没有接入新版入口。

### 📦 构建和成品自检

在目标操作系统和架构上使用锁定的 Python 3.12.16 和依赖构建：

```bash
uv sync --locked --group build
uv run --frozen --group build python .github/scripts/build_package.py --version verify-local
```

构建脚本将程序输出到 `dist/`，同时生成 SHA-256 校验文件和 `.smoke.json` 自检报告。构建使用临时源码副本注入版本，不包含 `tiku/` 或账号数据。

每个成品都会复制到独立的中文和空格路径运行 `--self-test`，检查程序启动、版本、架构、HTTPS 证书、中文加密以及 Markdown / Word 导出。报告记录实际 Python、OpenSSL 和依赖版本。自检不登录账号、不访问网络。

GitHub Actions 分别在 Windows x64、Linux x64、macOS x64 和 macOS arm64 原生环境中构建并运行自检，再下载全部成品核对 SHA-256、平台、架构和 Python 补丁版本；`codex/**` 分支也会执行验证。源码回归覆盖 Python 3.12.16 和 3.13.18。只有推送 `v*` 标签才会创建 Release。

手动准备环境时也可以使用 Python 3.12.16 或更新版本执行 `python -m pip install -r requirements.txt`；构建依赖使用 `requirements-build.txt`。程序遇到旧版 Python 会直接提示升级。

### 💡 使用技巧

- 建议在网络稳定的环境下使用
- 可同时开启多个不同平台的任务
- 定期更新到最新版本以获得最佳体验

## ⚠️ 重要声明

### 📢 免责声明

- **学习用途**: 本项目仅供技术学习和研究使用，严禁用于商业盈利
- **使用责任**: 用户应自行承担使用本工具的所有责任和风险
- **合规使用**: 请严格遵守相关平台的使用条款和服务协议
- **技术性质**: 本项目为学习管理工具，通过合法 API 接口进行数据交互

### 🚫 禁止行为

- 商业化使用或销售
- 大规模批量操作
- 破坏平台正常秩序
- 侵犯他人权益

## 🆘 问题反馈

### 🐛 Bug 报告

在提交问题前，请确保：

- 提供详细的错误信息
- 说明出错的具体代码行
- 描述重现问题的步骤

**提交方式**：

- [Issues](https://github.com/11273/mooc-work-answer/issues/new) - 提交 Bug 和建议
- [Discussions](https://github.com/11273/mooc-work-answer/discussions) - 讨论交流

### 📚 参考资料

- [API 接口技术详解](https://www.52pojie.cn/thread-1338063-1-1.html)
- [网关认证技术](https://www.52pojie.cn/thread-1713942-1-1.html)
- [新手运行教程](REAEME_RUN.md)

## 🎯 相关项目

- **职教云版本**: [zjy-work-answer](https://github.com/11273/zjy-work-answer) - 专门针对职教云平台

## 📊 项目统计

[![Stargazers over time](https://starchart.cc/11273/mooc-work-answer.svg)](https://github.com/11273/mooc-work-answer)

## 🖼️ 效果展示

> 注：随着版本迭代，实际界面可能与下图有所差异，请以最新版本为准

<details>
<summary>点击查看截图</summary>

![AI答题](./images/ai.png)

![功能主界面](./images/1.jpg)

![刷课进度](./images/2.jpg)

![答题界面](./images/3.jpg)

![完成统计](./images/4.jpg)

![结果展示](./images/5.jpg)

![详细日志](./images/6.jpg)

</details>

---

<div align="center">

**⭐ 如果这个项目对你有帮助，请给一个 Star 支持！**

**📢 欢迎 Fork 和提交 Pull Request 来改进项目！**

</div>
