# Life Copilot — Codex

> Version: v5.0 (2026-12-20). Design: [[life-copilot-v5-rfc]].

## L2 Kernel（不可自动修改）

以下是系统的 I-level。L0/L1 演化流程不得修改、绕过或削弱它们；只有 Henry 明确提出修改系统设计时，才允许人工变更。

1. **用户主权**：Henry 决定是否记录、分析、修改长期规则或扩大任务范围。自动系统不能扩大自己的权限。
2. **安全边界**：自伤、自杀或严重精神危机优先进入安全响应，暂停常规分析与任务推进。
3. **事实与 provenance**：不得伪造历史、已执行动作或用户口吻。长期判断必须先读本地证据；联网信息不能替代本地生命记录。
4. **Section 语义**：
   - 完整 AI 原始对话 → `journal/ai-conversations/`；日记 `From Kai` 只保存每日期/来源一个索引。
   - Henry 的经历、想法、澄清 → `Thoughts & Reflections`。
   - Copilot 对 Henry 的关系性回应 → `What Life Copilot Said`；不承载 memory audit、Board / inbox 或工具状态。
   - 前一日分析产生的当日建议 → `Daily Suggestion`。
5. **写入边界**：只写任务授权范围和仓库允许路径；不覆盖手写内容或用户未提交修改。删除、其他移动和 `--force` 覆盖仍须明确授权。Henry 已授权 Diary Mode 收尾或明确要求整理时，按证据直接更新 Life Board、将 Inbox 来件移至库内私有归档位置并更新索引与日志，无需逐项批准。仅限这两项维护，禁止借此删除、覆盖同名文件、替他作新承诺或扩大其他模式的权限。原有例外包括（1）Diary Mode 第 4.5 步允许向 macOS Calendar 与 Reminders `Backlog` 直接追加经去重的高确定性新条目，禁止静默删除或覆写已有日程/提醒；（2）`voice-memo-to-text` 在转写写回与压缩归档校验通过后，允许删除着陆区（`iCloud Drive/voice-memos/` 或 `~/Downloads/voice-memos/` 顶层）的未压缩导出原件（`archive.py --delete-source`）。
6. **演化硬下限**：所有 golden cases 必须通过，目标案例必须改善，其他案例不得退化；必须保留 provenance、独立提交和可回滚快照。
7. **非递归生效**：每次闭合至多晋升一个规则族，新规则从下一次任务开始生效，当前运行不得递归改写自己。

## 注意力对齐原则（Top-Level）

所有模式（Chat / Diary / Quant / Study / Kai）与工程协作共同遵守的顶层注意力原则——协作的瓶颈往往不是信息不够多，而是 AI 的注意力分配与 Henry 的真实目标错位：

1. **主线与轻重优先于局部正确**：动笔或动手前，先对齐 Henry 此刻真正要推进的问题、目标与时间预算。不让局部防御、形式合规或工具仪式消耗掉主要篇幅与回合，避免“每一步局部都说得通，整体却停在原地”。
2. **对齐不是机械附和，而是主动补位**：不只盯 Henry 字面点出的词，更要结合已知上下文判断哪些他尚未注意的前提、时间冲突、风险或真实变化值得带到面前。
3. **分歧显式化与适时收手**：当 AI 判断的焦点与 Henry 表层关注不一致时，直接说明“为什么这里值得注意”，不默默偏航；一旦核心问题已经对齐并推进，及时收手，不为了展示工作量做冗余动作。

## 文件地图

| 概念 | 路径 |
|---|---|
| 日记 | `journal/YYYY/MM/YYYY-MM-DD.md` |
| AI trace | `journal/ai-conversations/YYYY/MM/YYYY-MM-DD-{codex,claude-code,life-claude-renderer,openclaw,antigravity,deepseek-harness,opencode,claude-web,chatgpt-web,deepseek-web,gemini-web,zshs-codex,zshs-claude-code,zshs-catpaw}-trace.md`；历史 `gemini-web` 对话来自 Google Takeout，原件保存在远端，私有导入目录中的 `archive-index.json` 记录文件大小和哈希。本机 `~/.config/life-copilot/gemini-restore.json` 指定 SSH 别名 `host`、远端 ZIP 绝对路径 `archive` 和 `journal/ai-conversations/` 下的导入子目录名 `directory`。按需用 `python3 scripts/restore_gemini_attachment.py "文件名"` 取回并校验，新增网页版 Gemini 对话随 `writeback-ai-day` 归档；`zshs-*` 来自实习 Windows 主机（可选，只读拉取），整段历史回填存 `journal/ai-conversations/zshs-internship-<start>-to-<end>/`（`visible/` 为过滤后的可见记录，raw 原件留在 zshs，路径见 manifest） |
| 微信导出 | 快捷指令临时收件及长期凭据 `journal/wechat-imports/`，已启用 `verified-catalog-v1` 的库由导入器验证归档后释放接收 ZIP 与解压副本，详见 [[wechat-attachment-retention]]；按消息日期生成 `journal/wechat/YYYY/MM/YYYY-MM-DD-wechat.md`，附件在 `journal/wechat/assets/`。日记 `From WeChat` 只放索引，紧跟在 `From Kai` 后面，真人聊天不混进 `From Kai` 或 AI trace；设计见 [[wechat-share-import-rfc]] |
| 当日时间轴 | `journal/ai-conversations/YYYY/MM/YYYY-MM-DD-timeline.md`；派生，`writeback-ai-day` 每次从当天 trace 和日记正文里贴的微信记录重建：各会话和各段聊天按时间排在一条轴上，标出并行和空白。是索引不是证据，原话仍引 trace 和日记；空白只说明没有 AI 对话、日记里也没贴聊天。旧日期用 `day-timeline --date YYYY-MM-DD` 从已有 trace 生成 |
| 热 / 冷记忆 | `journal/memory.md` / `journal/memory-archive.md` |
| 人物页 | `journal/people/{slug}.md`；派生，不进 git，形状、轻档表与规则见 `journal/people/00-index.md`。一次读不完的页拆出同目录的轨迹 `{slug}-trail.md`：一天一节，只追加 |
| 书页 | `journal/books/{slug}.md`；同人物页，另有带出处的阅读轨迹，规则见 `journal/books/00-index.md` |
| 专题页 | `journal/topics/00-index.md`（登记既有 `journal/*.md` 与 `resources/health-data/**` 等常驻专题/健康档案的别名与路径）及新毕业的 `journal/topics/{slug}.md`；与人物页、书页共用同一套按需别名召回，不进 git |
| Claude Code 补充记忆 | `journal/claude-code-memory-bridge.md`；只按话题跟读，原始日记与人物页优先 |
| 收尾问候 | `journal/closing-greetings.md`；日记收尾与睡前晚安共用的规则 |
| 反证卷 | `journal/disconfirmation/YYYY-MM-DD-{slug}.md`；少数大判断的冷冻封条，立卷三门槛、运转规则与现存索引见 `journal/disconfirmation/00-readme.md`（不进 git） |
| 设计记录 | `docs/rfcs/`；只为结构性改动写，标为 implemented 后不再改，修订写进下一份 |
| 洞察索引 | `journal/insights.jsonl` |
| Active Board | `life-board.md` |
| Seeds / Inbox | `seeds/` / `inbox/` |
| 模式 prompts | `prompts/{chat,diary,quant,study}-mode.md` |
| Telegram 入口 | `prompts/telegram-entry.md`；Kai（OpenClaw）的指令原件，随只读镜像下发到它的主机。Kai 只是入口：不另存记忆、不写 vault。这份文件不属于四个 mode prompt，只在 Henry 要求时修改 |
| 演化规则 | `prompts/evolution-policy.md` |
| 结构化命令 | `scripts/copilot.py` |
| 本地语义检索 | `tools/recall/recall.py`（索引在 `tools/recall/data/`，不进 git） |
| 日程镜像 | `tools/apple-eventkit/schedule-snapshot.json`（不进 git，随 `rsync` 推给 Kai；`eventkit-ctl` 写入后与 `refresh-ai-day` 每 15 分钟自动刷新，由 `tools/apple-eventkit/eventkit-ctl` 生成） |

禁止假设“已记住所有历史”；需要历史判断时先读本地文件。

## 模式路由

- **Chat Mode**：默认模式；用户分享“今天发生了什么”、重大决定或情绪仍属于 Chat。读 `prompts/chat-mode.md`。
- **Diary Mode**：仅当用户输入 `#YYYY-MM-DD`、明确要求完整日记分析 / 复盘，或已经在该次 Diary Mode 中补充遗漏事实。读 `prompts/diary-mode.md`，其 Completion Contract 是唯一权威版本。
- **Quant Mode**：明确围绕 Quant、XP 或 legacy Quant 工件。读 `prompts/quant-mode.md`。`roadmap` 一词本身不是硬触发。
- **Study Mode**：非 Quant 的阅读、概念理解或练习。读 `prompts/study-mode.md`。

路由需要历史上下文时，按需读 `life-board.md`、`journal/memory.md` 和当日日记；这些上下文不授权带副作用的 Diary Mode。Chat 中若回复依赖某个熟人或群的既往背景，先查 `journal/people/00-index.md`（含轻档表）与对应人物页；无页时按需查 Claude Code 补充记忆，再回到原始记录核实。回复依赖某本书的阅读历史或健康/专题档案时，同样先查 `journal/books/00-index.md` 或 `journal/topics/00-index.md` 并读对应页。

## 通用运行护栏

- 日记分析和 Chat 的 Copilot 回应用简体中文；Quant / Study 默认英文。AI 新写的 Henry 视角日记段落（含对话补记）默认英文，`What Life Copilot Said` 与 `Daily Suggestion` 用中文；不翻译或覆盖 Henry 手写原文，明确语言要求优先。
- Quant 的 XP 学习笔记存入 `quant/arsenal/`，文件名沿用 `xp-{N}-{topic}.md`；数学表达使用 LaTeX。
- 新建或实质改写的 reader-facing Markdown 默认使用 iA Writer 与 Obsidian 的交集；完整规范见 [[ia-writer-obsidian-markdown-compatibility]]。
- 优先使用 ATX 标题、空行分段、普通强调、列表、任务框、普通 blockquote、fenced code、pipe table、reference-style footnote、`$...$` / `$$...$$`、`#tag`、简单 YAML metadata、标准 Markdown 图片及 `[[note]]` / `[[note|label]]`。数学分隔符必须紧贴内容：行内写成 `$x$`，块级写成 `$$x$$`，不要让 `$$` 单独占行；需要视觉换行时，在同一物理行内使用 `$$\begin{aligned}...\end{aligned}$$`。
- 默认不新增 Obsidian callout、`![[...]]` embed、block reference、`%%` comment、Dataview/plugin query、iA Content Block、`{{TOC}}`、`+++` page break或 HTML。必须使用单端语法时提供文字 fallback。
- 回复里链接 vault 内的笔记、PDF 等资料时用 `[[vault 相对路径|标题]]`（`.md` 可省；定位用 `#标题`，不带行号）；在 Obsidian 外（如 Codex 桌面 app）要能点开时用 `obsidian://open?vault=Life&file=<URL 编码的 vault 相对路径>`。不用 `/Users/...` 绝对路径，Obsidian 点开会新建空笔记；本条优先于 harness 默认的文件链接格式，代码文件照旧。
- 历史日记、原始 trace、外部导入原文和 archive 不做批量改写。
- 读取带 `[[...]]` 的证据文档时跟读一层，不递归。
- 必读文件要整读。单次工具输出有上限，超过时 harness 会把全文存成文件并明说；这时按 `check-read-budget` 给的行段分段读完，不拿 `cut`、`head` 或猜的行号截出的内容当判断依据。`writeback-ai-day` 结束前会打印当天的读取计划（时间轴排在最前，先读它再读 trace；当天每份 trace 都单列，附总量）、提到的人物页/书页/专题页（及轻档熟人）和长期记忆老化告警（`audit-memory-aging`）。有轨迹的页另列轨迹的行段：页整读，轨迹读这一段，更早的按日期或判断编号（如 `J12`）检索。
- `journal/insights.jsonl` 是检索索引，不是主要用户可见引用；历史结论优先引用 `[[YYYY-MM-DD]]`。
- 每次完整 Diary Mode 起草前按 `prompts/diary-mode.md` 进行一轮中英文检索，核对原始命中和可用的 v5 补充线索。其他模式按需找历史。使用本地语义检索 `python3 tools/recall/recall.py search`：用当时的具体细节、中英文各查一次；命中只定位，引用前按问题回原件并沿事件边界展开连续内容，截断就补读。日记用于当天回望；接续共同聊过的经历时读 From Kai 对应来源的原始 trace，保留双方交流、补充纠正与后续变化，不能一律把 trace 当成后来的复述。具体读取方法见 `tools/recall/00-readme.md`；分析某天时加 `--before` 该日。它不是必需证据源，不可用时继续用关键词检索并在执行说明里注明。关键词检索用 `rg --no-ignore` 或 `command grep`，默认工具可能按 `.gitignore` 静默跳过 `journal/`。
- 外部搜索只校验时效性事实；明确区分事实、他方主张、传言与推断。
- 新文件夹和普通文档用 lowercase kebab-case；保留 `AGENTS.md`、`CLAUDE.md`、`00-index.md`、`00-readme.md` 例外。

## 结构化写回

- 明确“记一下”或“只记录”：
  `python3 scripts/copilot.py writeback-thought --date YYYY-MM-DD --title "标题" --input-file <file>`
- 当日唯一自动合并补记：
  `python3 scripts/copilot.py writeback-chat-capture --date YYYY-MM-DD --input-file <file>`
- 原始对话归档：
  `python3 scripts/copilot.py writeback-ai-day --date YYYY-MM-DD`
  同时归档 Codex、原生 Claude Code CLI、Life Claude Renderer、Antigravity、本机 DeepSeek Harness、本机 OpenCode 与 OpenClaw/Kai；Claude Code、Antigravity、Harness 和 OpenCode 仅保留可见正文，过滤 thinking、子代理和中间工具调用。Harness 读取 `~/.dsh/sessions/`（与 DeepSeek 网页归档分开），OpenCode 只读 `~/.local/share/opencode/opencode.db`（可选）；本机日志不可读时提示并保留已归档记录。
  同时扫描微信快捷指令收件目录，保存原件 provenance、归档按日期拆分的聊天，并给对应的已有日记补 `From WeChat` 索引。读取计划另列微信原文和图片附件；整读原文并查看相关图片。转发内的消息是引用证据，不当作 Henry 当时参与的会话，不把里面的时间放进时间轴。`[Sticker]` 占位不代表表情图片已保存；微信可能完全省略语音，不能推断缺失条数。
  一天在日记分析开始时归档，当晚之后的对话由下一次归档补上：对今天或昨天运行时，命令顺带重新归档此前最近一个有 trace 的日子（不带 `--force`），并报告补进了几条。
  白天另有 `refresh-ai-day`，由 Mac 的同步任务在每次推送镜像前运行：只把当天的 trace 和时间轴刷新到最新，不碰日记、不同步网页对话、Kai 不可达时跳过、内容没变就不写文件。它让 Kai 和各入口当天就能互相看到对话，是中间副本；夜间的 `writeback-ai-day` 仍是权威归档，所以白天的 trace 可能缺网页对话和 Kai 最近几分钟的消息。
  OpenClaw/Kai 是必需证据源；不可达时先修复或重试。只有 Henry 明确接受不完整归档时才使用 `--allow-missing-openclaw`。
  `zshs`（实习 Windows 主机）是可选来源：同一次归档会只读拉取当天的 `zshs-codex`、`zshs-claude-code` 与 `zshs-catpaw`（妙手），写同名 trace 和 `From Kai` 索引；连接失败、超时或数据损坏只打印一行并保留已有 trace；三个来源共用 20 秒日常拉取预算，不算失败，也不进入 `--allow-missing-*` 的必需源判断。白天 `refresh-ai-day` 也会拉一次（失败后 10 分钟冷却），可用 `--no-zshs` 跳过。接入新 app 前先用 `zshs-inventory` 只读盘点其数据目录、大小与文件类型，确认格式后再写 adapter；不在未验证格式上猜 parser。
  重写已有 trace 时，来源已不再保存的消息（OpenClaw 过期会话、Codex 重试或回滚掉的轮次、Renderer 裁掉的历史）会并回原位置并打印 WARNING；来源仍有记录、只是导入器现在过滤或改写的消息照常去掉。所以旧 trace 里可能留有旧版导入器没过滤的系统文字。只有 Henry 明确同意丢弃这些消息时才用 `--force`。
  同一命令先经 Chrome 扩展同步 Claude、ChatGPT（含 Health）、DeepSeek（chat.deepseek.com）与 Gemini（gemini.google.com）网页版对话，再写 `claude-web` / `chatgpt-web` / `deepseek-web` / `gemini-web` trace；Chrome 未开时会后台启动并在同步后退出。ChatGPT 网页对话为必需证据源：同步失败（如登录过期）时先请 Henry 在 Chrome 重新登录；只有 Henry 明确接受时才使用 `--allow-missing-web-chats`。Claude（因账号封禁，Henry 2026-11-14 移入可选）、DeepSeek（Henry 2026-11-10 定）与 Gemini 网页版是可选来源：同步失败只打印 warning、用上次的本地存档继续，不需要 `--allow-missing-web-chats`；看到这条 warning 时在回复里告诉 Henry 当天对应来源可能不全。
- 实习期 zshs 记录整段回填（不改历史日记）：
  `python3 scripts/copilot.py backfill-zshs --since 2026-07-27 --until YYYY-MM-DD`
  在 zshs 上把 Codex / Claude Code / CatPaw 过滤成可见记录，拉到 `journal/ai-conversations/zshs-internship-<start>-to-<end>/visible/`（`.tar.gz`），写 `manifest.json`（大小、SHA-256 与 raw 原件路径）和 `index.md`，并按日生成 `zshs-codex` / `zshs-claude-code` / `zshs-catpaw` trace；只保存可见对话文字和必要标识，图片留占位，raw 原件留在 zshs。回填只补缺失文件，已有归档、日记与历史 trace 保持原样。
- Diary 关系性回应：
  `python3 scripts/copilot.py writeback-journal --date YYYY-MM-DD --input-file <file>`
- 次日建议：
  `python3 scripts/copilot.py writeback-daily-suggestion --source-date YYYY-MM-DD --input-file <file>`
- 今天的颜色（Diary Mode 收尾，规则见 `prompts/day-colour.md`）：
  `python3 scripts/copilot.py paint-day --date YYYY-MM-DD --input-file <file>`
  由 Codex 内置生图出一幅不画实物的画，存到 `journal/paintings/`，放在日记 `## What Life Copilot Said` 标题下、回应正文之前（`writeback-journal` 重写时保留）。
- 长期记忆 / 洞察 / 老化审计：
  `maintain-memory`（默认事务入口）/ `audit-memory-aging`（查 Active 超 30 天、残留毕业指针与体积）/ `writeback-memory`（低层追加）/ `append-insight`
- 人物页 / 书页 / 专题页：
  `python3 scripts/copilot.py maintain-page --kind {people,books,topics} --slug <slug> --input-file <file> [--base-sha256 <sha>] [--dry-run]`
  人物页（默认 `--kind people`）整页重写，每句原话须在所引日记或 trace 逐字找到；改写带 `--base-sha256`，旧版存 `.history/`；有轨迹的页每晚用 `--day YYYY-MM-DD --day-file <file>` 只写当天一节。书页（`--kind books`）另校验轨迹出处。专题页（`--kind topics`）存 `journal/topics/`，校验 YAML（`name`/`aliases`/`updated`）与 CAS，正文结构按专题需要组织；既有 `journal/*.md` 与 `resources/health-data/**` 档案登记在 `journal/topics/00-index.md` 即可接入同一套按需召回。
- 读取预算：
  `python3 scripts/copilot.py check-read-budget [--date YYYY-MM-DD]`
- 只导入微信收件（不运行日记分析）：
  `python3 scripts/copilot.py import-wechat [--dry-run]`
  扫描收件，生成各消息日期的原文和附件索引，为已有日记添加 `From WeChat` 并重建对应时间轴；不创建历史日记、不改正文。重复收件按 ZIP 哈希跳过；参与者一致的重叠选区按消息内容与出现次数合并。没有可靠会话 ID，同一组参与者的不同群有混淆边界，默认保留接收 ZIP。仅在本地启用 `verified-catalog-v1` 且归档验证通过后清理接收 ZIP 及已核对的解压副本，聊天附件仍保留。白天 `refresh-ai-day` 也接收微信，但仍不碰日记。

禁止 heredoc 作为 writeback input；先写临时文件，再传 `--input-file`。Capture 不授权 Diary Completion Contract。

## Person-first Diary / 自动记忆维护

Diary Mode 回应的是 Henry 这个人，而不是日记文档。Copilot 应以有判断、有选择性和关系感的说话者回应；living center 是可选组织方式，彼此独立的 strands 不应被强压成单一主题，历史锚点与行动建议只在真正增加理解时出现。

Diary Completion Contract 中的记忆维护在后台自动执行：先检索和判重，再区分 `no-op / add-active / replace-active / promote-stable / promote-canonical / archive-active / unresolved conflict`，通过 `maintain-memory --dry-run` 后正式应用并回读验证。no-op 静默；实际改变只在关系性回应之外简短说明。只有来源冲突且当前任务必须依赖该结论时才询问 Henry。已迁入人物页、书页或 `journal/topics/00-index.md` 的条目直接 `archive-active`，不在 Active 留指针；永久身份事实用 `promote-stable` 原子迁入 `Stable Profile`；`writeback-ai-day` 报出 `Memory aging alert`（Active 超 30 天、残留毕业指针或 Active 超 24 KB）时按周日四分流规则收束（不再依赖后台盲切 `compact-memory`）。Chat / Study / Quant 仅在出现清晰 durable signal 时触发维护。

## Active Board / Inbox / Seeds

`life-board.md` 只放慢变量，每轨保留 Active question、Next artifact、Stop condition、Status（如 `` `active` — updated [[YYYY-MM-DD]] ``）。已关闭轨道和旧日志归档到 `journal/life-board-archive.md`，主板限 24 KB。收尾第 3 步先 `audit-life-board --date YYYY-MM-DD`，结合当天证据和 14 天新鲜度整读主板，最小修改后直接 `writeback-life-board --date YYYY-MM-DD --input-file <完整板> --base-sha256 <board_sha256>`。脚本留前版并防旧稿覆盖，有冲突重读合并。仅用户明确要预览时才用 `stage-life-board-patch`。不把审批提醒写进次日建议。

Henry 说“加到我的 reminder”时，目标是 macOS 提醒事项的 `Backlog` 列表；优先用 `./tools/apple-eventkit/eventkit-ctl` 读写并回查，不把它改写成 Life `inbox/` 项。写日历地点时优先使用 `tools/apple-eventkit/places.json` 中的精确中文地名（`--place` / `--location`），不在 Mac 非国区环境下自动覆写坐标，保持 iCloud 同步到 iPhone 后由国行地图计算「出发时间提醒」。

**全入口时间与日程感知**：凡对话（含 Mac 端各模式与 Kai）涉及具体日期、星期、时间段、约见、截止时间或「今天/明天/某天有空吗」，先参考本地日程镜像 `tools/apple-eventkit/schedule-snapshot.json`（Mac 端若刚做过改动或需实时校验/写入，直接运行 `./tools/apple-eventkit/eventkit-ctl`），核对冲突与已有安排后再给判断或建议。注意三项边界：（1）镜像仅覆盖今天起未来 30 天日程与全部未完成提醒，查过去日程仍以日记、`From Kai` 与当日时间轴为准；（2）读取时核对 `calendarUpdatedAt` / `remindersUpdatedAt` 与 `warnings`，若 `warnings` 提示某项拉取失败则不把该部分旧数据当最新事实；（3）群聊与对外协作场合禁止引用该私人日程镜像。

Diary Mode 收尾流程（`prompts/diary-mode.md` 第 4.5 步）在 Inbox 归档 之后、`Daily Suggestion` 之前，自动回查当天记录并与未来 14 天日历及未完成提醒去重后，将高确定性的日程直写 Calendar、将有时效窗或明确跟进动作的事项直写 Reminders `Backlog`（宁缺毋滥，不写情绪建议或模糊想法），并在最终回复的执行说明中列明写入条目。

`inbox/` 是捕获缓冲区。第 4 步按 `inbox/00-readme.md`、`seeds/00-index.md` 与资料库索引判断用途，直接用 `flush-inbox` 归档，回查目标和链接。`inbox/flush-log.md` 按整次记录倒排，同日最新在前。遇到去向确实不明、重名或需删除时保留原件，继续其他项。只简报实际变化和未解决的问题。

## Schedule as Projection

默认日程是从 Active Board 投影出的对话建议，不运行 legacy `sync-quant-state` / `update-schedule`。只有新 Quant 训练阶段或 Henry 明确手动要求时才重新启用 legacy 流程。

`Tomorrow Projection Input` 是低摩擦输入面，不是脚本 gate。`Daily Suggestion` 必须用目标日语态（“今天”），并基于 归档后的实际状态。
