---
name: project-loop
description: 在 Orca 或独立 harness 中续接已启用工作树的任务、发布仓库决定与成果、查询待决项，或向指定对话交接和收件。
---

# 项目续接与交接

恢复任务时先确定工作树，再查自己的下一步和仓库当前发布的版本。普通问答无需登记。空目录的 `summary` 不会创建文件。用户决定为此工作树启用共享后，执行 `enable`，再从本对话 `join` 并选一个别名。新开、分叉或清空上下文后先查 `self`。身份未绑定时，仍可读当前已启用工作树的公开摘要。

- **本对话的进度**由原生工具记录。Codex 使用 `task-checkpoint`，在支持本协议的插件 1.5.0-alpha.2 及兼容版本中省略 `--task`，也可明确传入 `self.member.task`。OpenCode 使用 `loop_checkpoint`。新适配器能从工具调用取得可靠会话身份时，用 `save` 和 `self` 保存与恢复自己的检查点。
- **给某条对话的私信**走原有 v1 邮箱。Codex 用 `task-checkpoint` 的 exchange 入口，OpenCode 用 `loop_exchange`。按任务配对，读后确认。只有用户指定接手旧线时使用一次性接手票。该票转移 v1 邮箱及其游标。项目私有检查点跟随原身份；接手者用自己的检查点继续。需要交接进度时，原对话先发布选定的摘要。
- **整个工作树的记录**可由未来加入的对话阅读。经用户选择共享范围后，使用 `publish` 发布决定提议、约束、成果、阻塞或问题，写明来源。证据可用工作树相对路径附带文件指纹。更正用 `revise`，撤回用 `withdraw`，均带最近版本。当前摘要用 `summary`，原因和旧版用 `history`。只有本地操作者核对后确认的版本才标为已确认。历史记录仍能追溯曾经发出的内容。
- **自动共享**由本对话用 `share` 选择字段。Codex 支持 `mode/next/artifacts`，OpenCode 支持 `done/constraints/next`，新适配器支持 `done/next`。默认字段为空。本地保存成功、发布失败时，先查当前摘要，再用 `refresh` 重试。发布或更正引用既有决定的交接摘要时，用 `basis` 提交所依赖的记录号与已读版本。遇到版本冲突，读取新约束后重新判断。读到同伴报告不会扩大当前用户授权。

## 同一仓库的不同工作树

用户要联接两棵工作树时，在两侧各自启用 Loop、加入当前对话，再从各自的工作树调用 `worktree_link`。参数为另一棵工作树的绝对 `path` 和该次操作的 `key`。用 `worktree_links` 查对方的工作区 ID 与状态。双方为 `linked` 后，作者可用 `set_visibility` 选择一条明确发布的记录，传 `record`、当前版本 `expected`、`scope: "repository"` 和 `key`。受众包括当前与将来和来源直接联接的工作树。个人检查点、自动共享字段、私信及本地历史保留原范围。

在接收方用 `linked_summary` 和来源的 `workspace` 按页读取。引用证据时标明来源工作树、发布时的分支和提交，并在当前工作树复核。来源修订、确认或撤回后，先前选定的版本从对方摘要消失。需要继续共享时重新选定新版。收回单条记录用 `scope: "worktree"`；断开对方用 `worktree_unlink`、对方的 `workspace` 和新键。跨工作树的摘要按来源独立读取，不能把另一棵树的记录号直接用作本地 `basis`。

## 调用入口

OpenCode 2 的候选插件 0.3.0-alpha.2 提供 `project_loop` 工具，由工具上下文绑定会话。Codex 在自己的 shell 中运行本技能所附 `scripts/project_loop.py --host codex`，从标准输入提交 UTF-8 JSON。运行目录为目标工作树；macOS 可用 `python3 -IB`，Windows 可用 `py -3 -IB`。脚本定位从本技能真实目录开始。其他底层优先使用已配置的 `project_loop_summary`、`project_loop_history`，或省略 `--host` 使用只读 CLI。不要传入自选 session ID 或代设其他底层的环境变量。

每个 CLI 请求带 `"protocol":1`，原生 OpenCode 工具会补上这个字段。常用请求如下。

```json
{"protocol":1,"op":"summary"}
{"protocol":1,"op":"join","alias":"审核"}
{"protocol":1,"op":"share","expected":0,"key":"share-next-v1","fields":["next"]}
{"protocol":1,"op":"publish","key":"mac-export-check","kind":"result","text":"macOS 导出通过，Windows 待验","source":"本次隔离导出","artifact":"docs/export-check.md"}
```

`publish/revise/withdraw/share/save` 使用稳定的 `key`。同一操作重试保留原键，内容改变后另取新键。修订、撤回和私有检查点更新带 `expected`，从上一次读取取得。摘要和历史按返回的 `next_after` 分页。终端人工确认入口为 `project_loop.py --confirm RECORD --version-seen N`，由用户核对并输入确认。MCP 只读入口为 `project_mcp.py --root <工作树绝对路径>`，在 Orca 将该服务限定到对应项目。经用户选定跨工作树读取时，MCP 启动参数可加 `--linked-worktrees`，再用 `project_loop_worktree_links` 和 `project_loop_linked_summary`。AGY 缺少可核实的会话绑定时使用只读入口。
