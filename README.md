# Orca Loop

Orca 里的一条 Codex 对话可以把「解析器已修复，等审核」留给另一条 OpenCode 对话。审核者能看到成果、来源和证据路径，自己的下一步仍保存在自己的会话中。两端关闭再打开后，可以从上次确认的位置继续。

本仓库同时提供两个可以独立使用的原生插件，以及 Orca 跨底层协作所用的技能、协议和恢复工具。Orca 负责启动聊天或终端，Loop 由选定的底层加载。项目状态存放在本机工作树的 `.ai-loop/`。

## 三个入口与原仓库

| 场景 | 本仓库内容 | 来源 |
| --- | --- | --- |
| 在 Orca 中使用两个底层 | [project-loop 技能](skills/project-loop/SKILL.md)、[共享协议](docs/project-loop.md)、[冷备份工具](scripts/loop-snapshot.py) | 本仓库的跨底层适配 |
| 单独使用 Codex | [codex-sci-loop](plugins/codex-sci-loop) · `1.5.0-alpha.2`。记录任务检查点、证据和下一步，提供本机协作邮箱 | [原仓库 CASTAR001/codex-sci-loop](https://github.com/CASTAR001/codex-sci-loop) |
| 单独使用 OpenCode 2 | [long-conversation-loop](plugins/long-conversation-loop) · `0.3.0-alpha.2`。在上下文压缩后续接任务，按需回查原话，通过原生工具交接 | [原仓库 CASTAR001/opencodex](https://github.com/CASTAR001/opencodex) · [原插件目录](https://github.com/CASTAR001/opencodex/tree/main/projects/long-conversation-loop) |

## 安装

以下命令用于 macOS，从准备长期保留的目录克隆。跨对话功能使用 Git、Python 3.10+ 和 Python 标准库 SQLite。OpenCode 打包命令还需要 npm。单独使用某个客户端时，只需安装对应原生插件。要在 Orca 中让两个底层协作，完成下面三步。

```sh
git clone https://github.com/CASTAR001/orca-loop.git
cd orca-loop
```

**1. Codex** 在仓库根目录注册本地 marketplace，再检查插件是否已启用。注册后请保留克隆目录。

```sh
codex plugin marketplace add .
codex plugin add codex-sci-loop@codex-sci-loop-local
codex plugin list --marketplace codex-sci-loop-local --json
```

已从原仓库安装过同名插件时，先用 `codex plugin marketplace list --json` 记下旧来源。要切换到本仓库，先执行 `codex plugin marketplace remove codex-sci-loop-local`，再执行上面三行。回退时同样登记回旧来源并安装原版本。

**2. OpenCode 2** 将发行包放到运行 OpenCode 后台的那台机器上。以下从仓库根执行，适用于首次安装。已有旧版时，先停止对应后台，把旧的 `long-conversation-loop` 目录移到插件扫描目录外留备份，再执行安装。新的后台会自动加载插件。

```sh
(
  set -eu
  config_dir="${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode}"
  dest="$config_dir/plugins/long-conversation-loop"
  stage=$(mktemp -d)
  npm pack ./plugins/long-conversation-loop --ignore-scripts --pack-destination "$stage"
  tar -xzf "$stage/long-conversation-loop-0.3.0-alpha.2.tgz" -C "$stage"
  python3 - "$stage/package" "$dest" <<'PY'
import shutil, sys
from pathlib import Path
source, target = map(Path, sys.argv[1:])
target.parent.mkdir(parents=True, exist_ok=True)
shutil.copytree(source, target)
PY
)
```

**3. Orca 跨底层技能** 将一份 `project-loop` 链接到 Codex 和 OpenCode 共用的技能目录。下列命令可以重复执行，目录已有其他来源的同名技能时会报错并保留原件。

```sh
python3 - <<'PY'
from pathlib import Path
source = Path("skills/project-loop").resolve(strict=True)
target = Path.home() / ".agents/skills/project-loop"
target.parent.mkdir(parents=True, exist_ok=True)
if not (target.is_symlink() and target.resolve() == source):
    target.symlink_to(source, target_is_directory=True)
PY
```

新开 Orca 聊天即可使用。要让每次交接都能找到技能，可在所用底层的用户指引中加入一句「继续已启用 Loop 的任务、共享仓库进展或向指定对话交接时，使用 `project-loop` 核对范围和来源。」Orca 运行时可用 `orca skills installed --json` 检查技能发现。

## 第一次跨对话交接

在 Orca 中打开**同一份 Git 工作树**，分别新建一条 Codex 聊天和一条 OpenCode 聊天。可以直接对它们说：

1. 给 Codex：「在当前工作树启用 Loop，我的别名是实现。发布一条成果：解析器已修复，等审核。证据是本次修改的文件。」
2. 给 OpenCode：「在当前工作树加入 Loop，我的别名是审核。读取已发布的成果，告诉我应该检查哪个文件。」
3. 如果只想定向交流，让两条对话分别在 v1 邮箱中加入同一任务，使用各自的别名并相互配对。然后给 Codex 说「只给审核发一条问题」，给 OpenCode 说「查收并回复」。项目成员登记与邮箱配对分别生效。

| 谁可以看到 | 适合存放 | 如何控制 |
| --- | --- | --- |
| 当前对话 | 下一步、私有检查点 | Codex 的 `task-checkpoint` 或 OpenCode 的 `loop_checkpoint` |
| 同一工作树中已配对的对话 | 问题、回复、定向交接 | 通过 v1 邮箱收发并确认。断线可续收 |
| 当前工作树中的对话，包括以后新开的对话 | 已发布成果、约束、阻塞、待决事项 | 作者显式发布，也可为自己的检查点选择自动共享字段 |
| 与来源直接联接的其他 Git 工作树 | 作者选定的某一版成果 | 双方先 `worktree_link`，作者再 `set_visibility`，接收方用 `linked_summary` 读取 |

不同工作树默认隔离。相同远端的独立 clone 也各自隔离。更正、确认或撤回已分享的记录后，旧版会从对方的当前摘要消失。证据指纹对应来源工作树中的文件，接收方可在自己的工作树复核。对话身份和读取范围用于防止串话，同一操作系统账户仍拥有相应文件的访问权限。[协议与工具参数](docs/project-loop.md)

## 恢复与验收

先停止可能写入同一工作树的聊天和终端，再用 `backup` 创建新快照。恢复时保留原有 `.ai-loop`，将其移到别处，随后对原主机、原工作树执行 `restore`。每份工作树单独备份。OpenCode 保存在自身会话库里的私有历史由 OpenCode 管理。

```sh
python3 scripts/loop-snapshot.py backup  --root "/path/to/worktree" --snapshot "/path/to/backups/loop-01"
python3 scripts/loop-snapshot.py restore --root "/path/to/worktree" --snapshot "/path/to/backups/loop-01"
```

macOS 已在 Orca 1.4.284、Codex CLI 0.172.0 和 OpenCode 2.4.0 上验证双向收发、跨工作树共享、重启恢复及回退旧插件。在合成普通对话中，新旧版对照的额外模型请求数为零。Windows 原生 Orca 端到端验收暂缓。其他底层可从按工作树限定的只读 MCP 接入，AGY 已验证技能发现和隔离配置，登录会话内调用仍待验证。[复跑命令与来源版本](docs/verification.md)
