# 分层协作

## 角色与命名

| 层级 | 职责 | 示例 |
| --- | --- | --- |
| L3 协调者 | 与用户沟通，确定范围、分派任务、核验结果、记录决定 | `l3-coord` |
| L2 执行者 | 开发、排查根因、多步调研、交叉评审 | `l2-review` |
| L1 执行者 | 巡检、监控、采集结果、执行明确的批量操作 | `l1-watch` |

按交付物选择执行或写作 profile。由协调者判断哪些任务可以并行，确保每个 checkout 同时只有一个写入者。准备独立评审时，尽量使用不同底层模型，记录分歧和支持证据。无法独立验证时说明限制。

多个协调者共用报告目录时，每个协调者使用唯一名称。会话启动、上下文压缩或恢复后，先核对自己的名称。名称丢失时，使用 `herdr agent rename "$HERDR_PANE_ID" "$coordinator"` 恢复原名。确认没有重复的监视进程后再启动报告监视。

复用空闲 worker 做新任务前，核对 agent 名和 tab 标签。如果它们仍指向旧任务，先更新两者，再把新名称填入任务书。继续原任务时保留名称。

## 任务书

按 [任务模板](workflows.md#submit-bounded-work) 写明目标、输入、允许写入的路径、禁止操作、验证命令和返回方式。即使任务只读，也要明确允许写入这一份本地报告。任务书和报告应使用相同的任务路径。把脚本路径、协调者名称、worker 名称和缓存目录展开成双方能访问的实际值。

在任务书的 **Return** 行要求 worker 完成后执行以下命令。示例中的变量由协调者在派发前替换。

```bash
"$skill_dir/scripts/report.sh" --status ready --task "$brief" \
  --agent "$worker" --coordinator "$coordinator" \
  --title "测试已通过" "$evidence"
```

报告正文可以是证据文件、标准输入（最后一个参数为 `-`）或省略。包含敏感输出时只写必要的摘要和本地证据路径。不要把密钥、原始会话或个人资料复制进报告。需要决策时使用 `--status waiting --pending "具体问题"`。

## 报告格式

`report.sh` 先在 `${HERDR_TEAM_HOME:-$HOME/.cache/herdr-team}/reports` 写临时文件，再改名为 `<UTC 时间>-<agent>-<标题>.md`。报告开头四个字段必填，后三个可选，字段值只能占一行。

```text
状态: ready
任务: /example/brief.md
agent: l2-review
待决: 无
协调者: l3-coord
会话: example-session
来源: review

# 测试已通过
```

- `progress` 表示仍在执行，`ready` 表示等待核验，`failed` 和 `dropped` 分别记录失败和按指示放弃。
- `waiting`、`blocked` 或非空且不等于「无」的待决项会触发 `[需处理]`。协调者先核实，再决定是否需要用户介入。
- `--session` 可显式指定会话。省略时查询当前 pane 的 `agent_session.value`，最多等待 5 秒，查询失败时尝试 `CLAUDE_CODE_SESSION_ID`。传入 `--session ""` 可省略会话信息。`--source` 可记录简短来源。

## 监视与汇总

在后台启动监视。协调者和 worker 必须共享报告目录。跨机器协作时先确认目录可见性和访问权限。

```bash
"$skill_dir/scripts/watch_reports.py" --coordinator "$coordinator" --until-event
```

默认每 30 秒检查一次，有新报告时输出并退出。处理完后再次启动。每个协调者各自维护 `.seen-<名称>`，重新启动时会补发尚未读取的报告。没有协调者字段的报告会标注「未写协调者」，先核对任务归属。使用 `--once` 可立即输出未读报告并标记已读。

另为每个 worker 启动[状态监视](monitoring.md#background-watch)。进程意外退出或产物缺失时，状态监视可以发现没有报告的任务。用 `herdr agent get <pane-id>` 核实当前状态，再检查产物的修改时间、内容和验证结果。

只读汇总使用 `scripts/report_index.py`，按任务分组并按 UTC 时间排序。可组合 `--task`（路径子串）、`--agent`、`--coordinator`（精确名称）和 `--since YYYY-MM-DD`（含当天）。格式不符的报告单独列出。汇总不会修改已读状态。

## 沟通与决策

- 协作提问和交接优先使用可排队的会话消息。发送受阻时使用报告文件。不要向协调者或有人正在输入的 pane 执行 `herdr agent prompt`。
- 在任务授权范围内推进工作。涉及未经授权的对外发送、费用、数据删除、权限调整或中断他人会话时，先询问用户。
- 需要用户决定时给出问题、建议、备选、等待的影响和实际截止时间。按项目约定把已确认的项目决定和待决事项分开记录。个人偏好和设备配置只保存在本机。
- 对外汇报使用可见的 tab 标签，必要时补充 agent 名。区分 worker 自述和已验证事实。按用户的通知偏好处理紧急阻塞，避免重复推送同一状态。
