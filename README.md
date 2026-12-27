# herdr-team

一个在 [Herdr](https://herdr.dev) 工作区中协调多个编程 Agent 的 Skill。协调者可以巡检状态，把任务分配给空闲的 Agent，监视报告和产物，并在 Herdr 重启后检查会话配置。

## 安装

```bash
npx skills add ejjcc/herdr-team --skill herdr-team
```

手动安装时，把仓库克隆到客户端的技能目录，例如 `~/.claude/skills/herdr-team`。需要 Bash、Python 3.9 或更高版本、`jq` 和提供 `agent`、`pane`、`tab` 命令的 `herdr` CLI。启动脚本通过 Bash 或 Zsh 的交互式 shell 解析命令和别名。

从 1.x 升级时，请把调用名改成 `herdr-team`，并把角色变量的前缀从 `HERDR_WORKSPACE_LEAD_` 改为 `HERDR_TEAM_`。有本地定制版本时，请先在独立项目里试用。

## 使用

在 Herdr 管理的 pane 中，向协调者发出指令。可以从只读巡检开始。

> 用 herdr-team 巡检当前工作区，列出每个标签页的任务、状态和阻塞原因。不要发送输入或关闭标签页。

需要并行工作时，指定每个任务的写入范围和验收标准。

> 让一个 worker 在独立 worktree 里修复测试，另一个只读审查改动。汇总测试结果和分歧，等我确认后再提交。

默认只管理当前工作区。跨工作区操作需要点名目标 Agent 或明确授权工作区。协调者不会向有人输入的 pane 写入任务，也不会自动关闭他人创建的标签页。

## 配置

启动配置由命令名和可选的普通参数组成。优先使用任务指定的命令，其次读取角色变量。未配置时，`scripts/list_profiles.sh` 会列出本机可用的命令与别名。

```bash
export HERDR_TEAM_EXECUTOR_PROFILE=codex
export HERDR_TEAM_WRITER_PROFILE=claude
```

- 权限由启动配置决定。脚本不追加跳过审批的参数。目录信任自动确认默认关闭，启用条件见 [启动说明](SKILL.md#folder-trust)。
- 报告、已读记录和启动记录默认保存在 `~/.cache/herdr-team`。用 `HERDR_TEAM_HOME` 指定独立目录，确保协调者和 worker 指向同一位置。
- 启动记录可能包含会话 ID 和命令参数。凭据由客户端或本机凭据管理工具提供，不要把密钥写在参数、任务书或报告里。
- 恢复脚本默认只检查。应用前核实目标会话、启动命令和权限，详见[恢复说明](references/restart-restore.md)。

## 工作流

| 目标 | 入口 |
| --- | --- |
| 巡检、派发、解除阻塞、清理 | [工作流程](references/workflows.md) |
| 分层协作、报告分发、决策记录 | [L1–L3 协作](references/team-hierarchy.md) |
| 监视状态和产物、定位失败 | [监控与重试](references/monitoring.md) |
| 检查和恢复重启后的会话 | [会话恢复](references/restart-restore.md) |

## 本地验证

在仓库根目录执行以下命令。测试使用模拟 Herdr 命令和临时目录，无需运行真实的 Agent。

```bash
python3 -B -m unittest discover -s scripts/tests
```

## License

[MIT](LICENSE)
