# 复跑与来源版本

## 验收范围

在 macOS Orca 1.4.284 的独立后台副本中，以临时 HOME、临时 Git 工作树和两个回环模型运行真实 Codex CLI 0.172.0、OpenCode 2.4.0。

| 场景 | 观测 |
| --- | --- |
| 同工作树的两个聊天 | Codex 提问，OpenCode 收件、确认并答复。重启后原聊天能续接已确认的位置。新开、分叉或清空的聊天需要重新核对身份。 |
| 两个关联工作树 | 双方同意后可双向读取作者选择的成果。单方登记、同名独立 clone、被替换的工作区都无法读取。中文和带空格的路径通过。 |
| 并发与中断 | 两端共发布 68 条记录，分别分页读回各自的 34 条。事务中断后保留已提交结果。 |
| 恢复与回退 | 冷恢复后保留成员、联接、选定版本和收件确认位置。在恢复后的合成工作区改回旧插件，原版邮箱仍能收发新消息。 |
| 普通聊天 | 对同一合成消息，候选版与原版的 Codex 均有一条回复请求和一条上游输入建议请求，OpenCode 均有一条回复请求。 |

Windows 原生 Orca 和 NTFS 文件占用场景待真机验证。AGY 已验证技能目录与只读 MCP 配置，登录会话内调用待验。

## 本地复跑

在仓库根目录执行。Python 测试使用临时目录。OpenCode 插件测试使用 Node 内置测试运行器。Codex 插件发行测试的 `--codex-install` 选项需要 PATH 中存在 Codex CLI，安装发生在临时配置中。

```sh
python3 -B -m unittest discover -s tests -p 'test_*.py'
python3 -B tests/test_sci_loop_distribution.py --codex-install
python3 -B test/loop-orca/test_snapshot.py
npm --prefix plugins/long-conversation-loop test
```

macOS 原生集成验证需要本地 Orca、Codex、OpenCode Desktop，以及匹配 Orca 版本的源码和装有 `tsx`、`playwright-core` 的目录。测试复制 Orca 应用，在独立后台副本内启动合成聊天。测试临时目录的位置会在启动时输出。[Orca 源码 v1.4.284](https://github.com/stablyai/orca/tree/v1.4.284)

```sh
python3 -B test/loop-orca/verify_native.py \
  --orca-source "/path/to/orca-v1.4.284" \
  --ui-deps "/path/to/desktop-test-dependencies"
```

要在同一次隔离验收中比较新旧请求数并实际回退，追加 `--rollback-codex-source`（原 Codex 仓库根目录，基线 `c5e5201`）及 `--rollback-opencode-package`（原 OpenCodex 仓库提交 `b647c6a` 中的 `projects/long-conversation-loop` 目录）。

## 这份发行源码从哪里来

下列提交号记录整合时本地 Git 源码的快照。独立安装所需的代码均随本仓库提供。运行和测试不依赖原仓库是否公开对应的适配分支。

| 组件 | 导入版本 |
| --- | --- |
| Codex 插件与共享 Python 协议 | `f7fac6aea289d26af84727c53f98293054bdb3d4`，`51375436967dbde66ec8cb7e1f631a59aa18bcf9` 补充并发验收。[Codex 原仓库](https://github.com/CASTAR001/codex-sci-loop) |
| OpenCode 原生插件 | `b742539ae00e4dea9947fc97e70cb2854a84d8e4`。[OpenCodex 原插件](https://github.com/CASTAR001/opencodex/tree/main/projects/long-conversation-loop) |
| Orca 共用技能 | `d79b3ceed277b306636e1bfb12eb0d0cdf84b5d6`。[随包脚本校验值](../skills/project-loop/upstream.json) |
| 冷快照和后台验收 | Orca 适配提交 `5289b69`。此处验收入口默认从本仓库读取两个原生插件。 |

Codex 插件内的 Python 脚本是共享协议的维护源。OpenCode 发行包和全局技能分别携带运行所需的副本，以支持独立安装。修改共享协议时同步更新两处的脚本与来源校验值，再运行 `tests/test_distribution_parity.py`。OpenCode 包随附其原有的 [MIT 许可证](../plugins/long-conversation-loop/LICENSE)。
