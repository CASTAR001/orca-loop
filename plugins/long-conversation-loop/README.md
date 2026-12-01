# long-conversation-loop

OpenCode 2 的长对话插件，当前版本为 `0.3.0-alpha.2`。上下文压缩后，插件按本会话已投递的输入恢复目标、追加要求和进展。需要原话时，可按页回查。它在独立 OpenCode 和 Orca 启动的 OpenCode 聊天中使用同一套原生工具。

| 工具 | 用途 |
| --- | --- |
| `loop_checkpoint` | 记录本会话已完成事项、约束、下一步和已撤回事项 |
| `loop_recall` | 按关键词或页码回查当前会话的历史输入 |
| `loop_exchange` | 与同一工作树中双向配对的对话收发消息、确认已读位置 |
| `project_loop` | 发布工作树成果、查询项目摘要、选择跨工作树共享的版本 |

从本目录执行 `npm pack --ignore-scripts` 生成发行包。将解包后的 `package` 目录安装到后台配置目录的 `plugins/long-conversation-loop`，新启动的 OpenCode 会自动加载。跨对话操作需要后台能找到 Python 3 和 Git。测试使用 `npm test`。[完整安装与使用示例](https://github.com/CASTAR001/orca-loop#安装)

插件最初开发于 [CASTAR001/opencodex](https://github.com/CASTAR001/opencodex/tree/main/projects/long-conversation-loop)。本包保留原项目的 [MIT 许可证](LICENSE)。
