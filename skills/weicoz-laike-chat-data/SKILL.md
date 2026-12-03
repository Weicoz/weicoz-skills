---
name: weicoz-laike-chat-data
version: 1.0.0
description: 用来客AI控制端的只读 MCP 查询售后客户群的聊天记录、图片原图、AI 回复建议和知识库。用户问某个客户群最近聊了什么、客户发过什么图、某个问题客户问过没有、AI 建议怎么回的、知识库里有没有某条内容时使用。只读，不能发消息或改数据。
---

# 来客AI 售后聊天数据（只读 MCP）

通过 MCP 服务 `laike` 只读查询售后客户群的数据。服务不能发消息，也不能改任何数据。

## 一次性接入

管理员会单独给你两样东西：服务地址（以 `/api/mcp` 结尾）和个人令牌（以 `lkmcp_` 开头）。令牌只给你本人用，不得转发、不得写进代码仓库或共享文档。

先把它们放进环境变量（例如写进 `~/.zshrc` 或系统环境变量）：

```bash
export WEICOZ_LAIKE_MCP_URL="<管理员给的地址>"
export WEICOZ_LAIKE_MCP_TOKEN="<管理员给的令牌>"
```

接入前先检查两个变量都已设置。任一为空时停下，提示用户：

```text
错误：未检测到来客AI MCP 配置。
请先配置环境变量：
  export WEICOZ_LAIKE_MCP_URL="<管理员给的地址>"
  export WEICOZ_LAIKE_MCP_TOKEN="<管理员给的令牌>"
```

按客户端选一种接入方式：

- **Claude Code**：
  ```bash
  claude mcp add --transport http --scope user laike "$WEICOZ_LAIKE_MCP_URL" \
    --header "Authorization: Bearer $WEICOZ_LAIKE_MCP_TOKEN"
  ```
- **Cursor**：在 `~/.cursor/mcp.json` 加入（Cursor 会读取环境变量；不生效时直接把地址和令牌填进去）：
  ```json
  { "mcpServers": { "laike": {
    "url": "${env:WEICOZ_LAIKE_MCP_URL}",
    "headers": { "Authorization": "Bearer ${env:WEICOZ_LAIKE_MCP_TOKEN}" } } } }
  ```
- **Claude Desktop**：设置 → 开发者 → 编辑配置，加入下面内容，把地址和令牌直接填进去（需本机装 Node.js）：
  ```json
  { "mcpServers": { "laike": {
    "command": "npx",
    "args": ["-y", "mcp-remote", "<地址>", "--header", "Authorization:${AUTH_HEADER}"],
    "env": { "AUTH_HEADER": "Bearer <令牌>" } } } }
  ```
  Claude Desktop 的远程连接器从云端访问，连不到公司内网，所以要经本机 `mcp-remote` 转发。

接入后调用 `list_knowledge_bases`，能返回知识库列表就说明接通了。

## 工具与用法

| 工具 | 用途 | 要点 |
| --- | --- | --- |
| `list_groups` | 列出客户群和网页客服会话 | 可用 `q` 按群名过滤；按最近活跃排序 |
| `get_group_detail` | 群成员（标出我方成员）、长期记忆、生效知识库 | 参数 `groupId` 来自 `list_groups` |
| `get_group_messages` | 按群查聊天记录 | 可给 `from`/`to`（ISO 时间）；返回 `nextCursor` 时用它翻更早的一页；图片消息带 `assetId` |
| `search_messages` | 按关键词搜消息 | 默认搜近 7 天，时间窗上限由服务端设定（默认 30 天） |
| `get_message_image` | 取图片原图 | 参数 `assetId`；超过服务端大小上限会报错并给出图片大小 |
| `list_suggestions` | AI 回复建议列表与处理状态 | 默认近 7 天；`from`/`to` 用日期 `YYYY-MM-DD` |
| `get_suggestion_detail` | 单条建议与前后聊天上下文 | 参数 `id` 来自 `list_suggestions` |
| `list_knowledge_bases` | 知识库列表 | |
| `search_knowledge` | 搜知识库内容 | 关键词匹配，不经过 AI 改写 |

## 推荐做法

1. 先用 `list_groups`（带 `q`）找到群的 `groupId`，再查消息。不得凭群名猜 id。
2. 查某段时间的聊天：`get_group_messages` 带 `from`/`to`。内容多时按 `nextCursor` 翻页，不要一次拉很多页。
3. 要看图里写了什么：先在消息里拿 `assetId`，再调 `get_message_image`。
4. 回答时注明信息来自哪个群、什么时间，方便人工核对。
5. 常见报错：`RATE_LIMITED` 表示每分钟次数用完，等一分钟再试；`NOT_FOUND` 表示 id 不对或不属于本账号；`RANGE_TOO_LARGE` 表示时间窗太大，缩小后再试；HTTP 401 表示令牌无效、过期或已吊销，找管理员重新签发；HTTP 503 表示服务端未开启 MCP。

## 保密

- 返回的是客户原始聊天和图片，没有脱敏。只在工作需要时查询，不得把内容转发到外部群、外部网站或其他 AI 服务。
- 每次查询都会记审计（哪把令牌、什么时间、调了什么工具）。
- 令牌泄露或电脑丢失，立即告诉管理员吊销。
