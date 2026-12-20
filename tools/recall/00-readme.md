# Life 本地语义检索

在已启用 4B 的 Mac 上，默认用 Qwen3-Embedding-4B 找出前 24 段，再由 Qwen3-Reranker-0.6B 重排。最终顺序按重排名次占 75%、向量名次占 25% 计算。查询和增量索引全程本地运行。其他没有本机配置的设备沿用 Harrier。

## v5 日记检索

每次完整日记分析先用当天的具体线索做一次中英文检索。首轮沿用本机默认配置。以下示例中的日期为包含当天的上界。

```bash
python3 tools/recall/recall.py status
python3 tools/recall/recall.py search --before 2026-01-01 --json "雨天的车站照片" "station photo on a rainy day" 2>/dev/null
```

- 原始排名保留在 `hits`。开启 v5 后还要查看 `pilot.cards`。含汉字的查询增加混合检索，其他查询沿用原排名。已确认的人物可附带跨日期线索。`adjacent` 是相邻消息，`possible_reply` 是待核实的延迟回复。以原件中的时间、发言人和消息 ID 为准。
- 找图时明确写“照片”“截图”等。查看 `pilot.images` 后按 `asset` 核对原图。场景索引仅覆盖已审核材料。高频检索、相邻发言和图片标签都不能证明人物关系。
- 指定 `--engine` 或 `--kinds` 会绕过补充检索，适合第二轮核查。缺少 `pilot` 时检查状态和标准错误，仍可使用 `hits`。
- 配置保存在 `~/.local/share/life-recall-4b/profile.json`。已有本地 4B 索引、权重和 OCR 缓存时，`root` 须匹配库的绝对路径，`engine` 设为 `qwen`，`pilot` 设为 `v5`。同目录的 `pilot-v5/scope.json` 保存私有身份范围，`pilot-v5/scenes.npz` 保存已审核场景向量。Git 不分发这些文件。仅修改配置不能创建索引。
- 单次回退加 `--engine qwen`。持续回退删除配置中的 `pilot` 字段并保留 `engine` 和 `root`。保留原有数据便于恢复。未配置的设备默认走 Harrier。

离线回归测试使用合成数据，无需加载模型。

```bash
python3 -m pytest -q tests/test_recall.py tests/test_qwen_recall.py tests/test_recall_pilot.py
```

## 怎么用

- 查看实际引擎和分来源条数可运行 `python3 tools/recall/recall.py status`。
- 搜索可运行 `python3 tools/recall/recall.py search "在图书馆复习到很晚的那天" "stayed late studying in the library" 2>/dev/null`。若退出失败，去掉重定向排查错误。
- `--before YYYY-MM-DD` 在召回前过滤，含截止日，排除缺少日期的派生页。
- `--kinds handwritten` 只看手写标签。查聊天或截图可加 `--kinds wechat,ocr`。多来源可用英文逗号连接。
- `--engine qwen` 为向量加重排，`--engine hybrid` 额外合并关键词候选并限制单一来源占比，`--engine bm25` 只查关键词。后两种用于对照。JSON 中的 score 用于同一问题内排序，不表示正确概率。
- `--engine harrier` 直接使用旧版日记和对话索引。默认配置在本机 `~/.local/share/life-recall-4b/profile.json`，只对匹配的库路径生效。持久回退可将其中的 engine 改为 harrier，恢复可改回 qwen。
- 搜索前默认检查增量。加 `--no-update` 只读上次成功发布的快照。`python3 tools/recall/recall.py index` 主动刷新，`--full` 重建基础切块及 Harrier 向量，4B 仍按内容哈希复用同版本向量。
- `download-model` 仅用于 Harrier。本机的 4B 与重排模型复用 `~/.local/share/life-recall-lab/` 中已有权重，OCR 缓存由原有夜间任务补充。正式 4B 数据库单独存放在 `~/.local/share/life-recall-4b/index.sqlite`。保留这两处本机目录，避免影响检索。

## 命中后读取原件

这套工具输出文件路径、来源标签和行号；默认显示的短摘录只负责定位，JSON 里的切块也不是完整事件。目前没有自动识别事件边界、自动展开连续对话的子命令；文件读取已足以完成追读，不需要重新建索引。

- 问怎样回望一天，读原始日记并分清手写、合并补记与 Copilot 回应；长期记忆、人物页用于背景和定位。
- 问当时怎样交流，读 From Kai 指向的相应原始 trace。Kai 对应 `*-openclaw-trace.md`；连续读双方的话，保留 Henry 怎样讲、AI 怎样回应、Henry 怎样回应它。原始 trace 是当场对话的证据；其中引用的旧事、后来的复述与 AI 解释仍需分清，不能把所有对话记录一律当成复述，也不能把 AI 的解释当作 Henry 的事实。
- 从命中位置向前、向后读取完整消息或段落，覆盖相关事件的起因、过程、补充纠正和后续变化。先用 `command grep -n` 列出时间与消息位置，再用 `sed -n '起行,止行p' <path>` 分段读；一次一份文件的一段，不把多份长文拼进同一输出。在内部记住已读到的完整消息与下一行，连续接读；截断位置不明则拆小重读未确认范围，不能只挑几句核对便跳到回复。时间空白和固定行数不代表事件结束，同一件事稍后继续时还要定位追读；读到事件或话题边界即可，无需默认读取整天或全部历史。
- 是否读够，看这些背景是否改变了当前理解与回应，而非是否核对了一句旧话或加了日期。只表达真正相关的部分，不展示长篇历史，不据此自动推断他人心理或给建议。

Kai 使用的是 OpenClaw 的 `memory_search` 定位、`memory_get(path/from/lines)` 或文件读取工具续读；未归档会话需用可用的会话历史工具取连续正文。这里的 Mac 脚本不是 Kai 语义搜索的前置依赖。Kai 的完整运行流程以 `prompts/telegram-entry.md`「本地检索」为准；本说明提供 Mac 读取方法，不要求普通 Chat 启动 Diary Mode。

## 索引了什么

- 基础库包括日记、转写、Copilot 回应和 AI 对话正文。日记手写标签也可能包含引文。时间轴不重复建索引。
- 本机 4B 库还覆盖整理后的微信、已有 OCR 文字、热冷记忆、人物、书籍和专题页。没有对全部照片做视觉理解。派生页用于定位，结论回原件核实。
- 微信和 OCR 命中的行号定位到 JSON 中的消息 ID。按 key 核实参与者、消息上下文及转发边界，按 asset 查看图片。OCR 可能有误，聊天日期也不一定是拍摄日期。
- 基础库的 data 目录、用户目录下的向量、缓存和查询结果均属私密数据，不纳入版本库。
