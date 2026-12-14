# 飞书自定义机器人接入文档

> 面向"从服务器往自己手机推一条通知"的场景（AgentPing / 构建结果 / 任务告警）。
> 实测日期：2026-12-07，实测对象：`server/feishu_send.py`。

## 0. 这份文档解决什么问题

自建 ntfy + 常驻 WebSocket 的方案在 vivo/OriginOS 上不可靠：侧载 App 会被"应用启动管理 / 后台高耗电"清掉，长连接一断就收不到。

飞书这类 IM 客户端本身就是厂商推送通道（vivo Push / 小米 / 华为）的接入方，App 不存活也能收到离线消息。借它的通道，等于绕开了"你的 App 不在通道里"这个问题，还不用付 vivo 开放平台的企业资质和"运营消息 2 条/天"的代价。

代价是：通知的归属是飞书，不是你的 App。

## 1. 快速开始

### 1.1 建群

自定义机器人**只能发给它所在的那一个群**，所以先建群。

飞书支持创建只有自己的群：点「+」→ 发起群聊 → **一个人都不选** → 直接建。

> 这一点比钉钉方便：钉钉建群要求至少选一名成员，自用就得准备小号。

建议群名 `AgentPing`，并设为私密。

### 1.2 添加自定义机器人

1. 进入该群 → 右上角「···」→ 设置
2. 群机器人 → 添加机器人
3. 找到 **自定义机器人** → 添加
4. 填头像、名称、描述 → 完成

不需要租户管理员审批，这点和"应用机器人"不同。

### 1.3 拿到 Webhook

```
https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxxxxxxxxxxx
```

**这个地址本身就是凭证。** 泄露后任何人都能往你的群里发消息，不要提交进 git、不要贴到公开仓库。

### 1.4 配置安全设置

在机器人详情页 → 安全设置。三种可以同时开，至少开一种：

| 方式 | 说明 | 上限 | 失败返回 |
|---|---|---|---|
| 自定义关键词 | 消息里必须包含至少一个关键词 | 10 个 | `19024` |
| IP 白名单 | 只接受白名单来源，支持 `1.2.3.*` / `1.2.3.0/24` | 10 条 | `19022` |
| 签名校验 | 请求必须带 `timestamp` + `sign` | — | `19021` |

推荐**签名校验**（自用、IP 不固定）。服务器要覆盖多个环境时，关键词法（比如固定前缀 `[agentping]`）更省事，但安全性弱——任何人拿到 URL 都能发。

> 关键词只对 `text`、`title` 这类文本字段生效，不检查 `href` 等链接字段。

### 1.5 手机端必须开的开关

**这一步不做，前面全白干。** 群消息在手机端默认是静默入列的。

飞书 App → 进入该群 → 右上角设置 → 消息提醒：

- 打开「横幅通知」
- 打开「声音」
- 关闭「消息免打扰」

也可以把整个群标为「重要」。

### 1.6 发第一条消息

```bash
curl -s -X POST -H "Content-Type: application/json" \
  -d '{"msg_type":"text","content":{"text":"hello"}}' \
  https://open.feishu.cn/open-apis/bot/v2/hook/<token>
```

成功返回：

```json
{"StatusCode": 0, "StatusMessage": "success", "code": 0, "data": {}, "msg": "success"}
```

> `StatusCode` / `StatusMessage` 是历史兼容字段，判断成功与否只看 `code == 0`。

## 2. 鉴权：签名校验

### 2.1 算法

飞书的签名算法有个反直觉的地方：**签名串被当成 HMAC 的 key**，而不是被签名内容。

```
string_to_sign = timestamp + "\n" + secret
sign           = Base64( HmacSHA256( key = string_to_sign, message = "" ) )
```

`timestamp` 是**秒**级 Unix 时间戳，与服务器当前时间相差不得超过 **1 小时**。

### 2.2 Python 实现

```python
import base64, hashlib, hmac, time

def gen_sign(timestamp: str, secret: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")
```

### 2.3 请求体

签名参数与业务字段同级：

```json
{
  "timestamp": "1599360473",
  "sign": "xxxxxxxxxxxxxxxxxxxxx",
  "msg_type": "text",
  "content": { "text": "request example" }
}
```

### 2.4 失败排查

`code: 19021`，`msg: sign match fail or timestamp is not within one hour from current time`。可能原因：

1. 算法写错（最常见：把 `string_to_sign` 当成被签内容，secret 当成 key，正好写反了）
2. `timestamp` 单位用了毫秒
3. 服务器时钟漂移超过 1 小时（记得装 ntp）
4. 每次请求都要重新算 `timestamp` + `sign`，不能缓存

### 2.5 一个自检技巧

想确认机器人**确实开了**签名校验，用错误的 secret 发一次：

```bash
FEISHU_SECRET='wrong' python3 server/feishu_send.py "这条不该到达"
```

返回 `19021` 且手机没收到 = 校验生效且实现正确。
返回 `0` 且手机收到 = 签名校验没开，或者你的签名根本没被检查，需要回去看配置。

## 3. 消息类型

请求体上限 **20 KB**。

### 3.1 纯文本

```json
{
  "msg_type": "text",
  "content": { "text": "任务完成" }
}
```

是最省事的形式，但**没有独立标题**。

### 3.2 富文本（带标题）

```json
{
  "msg_type": "post",
  "content": {
    "post": {
      "zh_cn": {
        "title": "agentping · finished",
        "content": [
          [{ "tag": "text", "text": "fix login bug" }]
        ]
      }
    }
  }
}
```

`content` 是"段落数组"，每个段落是若干节点的数组。节点标签：`text`、`a`（超链接）、`at`（@ 人）、`img`。
`zh_cn` 和 `en_us` 至少要有一个。

### 3.3 消息卡片

`msg_type: "interactive"`，`card` 字段放卡片结构。适合做状态区分——不同状态换 `header.template` 颜色。

```json
{
  "msg_type": "interactive",
  "card": {
    "schema": "2.0",
    "config": { "update_multi": true },
    "header": {
      "title": { "tag": "plain_text", "content": "agentping · failed" },
      "template": "red"
    },
    "body": {
      "elements": [
        {
          "tag": "markdown",
          "content": "**host** `mac`  **agent** `opencode`\n\n构建失败：`gradle :app:assembleRelease`"
        }
      ]
    }
  }
}
```

- 常用 `template`：`green` / `orange` / `red` / `blue` / `grey`
- 卡片**不支持回调交互**（点击回传服务端），只支持打开链接
- 卡片里 @ 人用 `<at id=ou_xxx></at>`；@ 所有人用 `<at id=all></at>`

### 3.4 @ 人

纯文本和富文本里：

```html
<at user_id="ou_xxx">张三</at>
<at user_id="all">所有人</at>
```

`user_id` 必须是 **open_id 或 user_id**，用邮箱、手机号不行。

**自定义机器人无法获取 open_id**（避免它扫描群成员信息），所以"@ 特定人"要么手填已知的 open_id，要么走自建应用：用 `contact:user.id:readonly` 权限调 `contact/v3/user/batch_get_id` 换取。

自用场景一般不需要 @——通知到人本身就是收件人。

## 4. 限流与容量

| 项 | 值 |
|---|---|
| 频率 | 单租户单机器人 **100 次/分钟**、**5 次/秒** |
| 请求体 | ≤ 20 KB |
| 关键词 / IP 白名单 | 各 ≤ 10 条 |

超过频率返回 `11232`。另外官方建议避开 `10:00`、`17:30` 这类整点/半点发送，系统压力大会更容易触发限流。

> 对比：钉钉自定义机器人是 **20 次/分钟**，差 5 倍。高频推送场景选飞书。

## 5. 错误码对照

| code | msg | 原因 | 处理 |
|---|---|---|---|
| `0` | success | 成功 | — |
| `9499` | Bad Request | 请求体格式错 | 对照示例检查 JSON 结构 |
| `19021` | sign match fail or timestamp is not within one hour | 签名错 / 时间漂移 | 重算 sign，检查时钟 |
| `19022` | Ip Not Allowed | 来源不在白名单 | 加 IP 或改用签名 |
| `19024` | Key Words Not Found | 消息不含关键词 | 补关键词或改用签名 |
| `11232` | — | 触发限流 | 退避重试，或降频 |

`11232` 值得重试；`19021` / `19022` / `19024` / `9499` 属于配置错误，重试没有意义。

## 6. AgentPing 实现：`server/feishu_send.py`

`server/feishu_send.py`，纯标准库，无第三方依赖。

### 6.1 配置

| 环境变量 | 必填 | 说明 |
|---|---|---|
| `FEISHU_WEBHOOK` | 是 | 完整 webhook URL |
| `FEISHU_SECRET` | 否 | 签名 secret，未开签名校验则留空 |
| `FEISHU_TITLE` | 否 | 纯文本模式下的标题（传了就走 `post` 富文本），等价于 `--title` |
| `DRY_RUN` | 否 | 只打印请求体，不发送，等价于 `--dry-run` |

### 6.2 用法

两种模式：**纯文本**（快速互通）和**状态卡片**（日常使用，推荐）。

```bash
# 纯文本
FEISHU_WEBHOOK='...' FEISHU_SECRET='...' python3 server/feishu_send.py "任务完成"

# 纯文本 + 标题
FEISHU_WEBHOOK='...' FEISHU_SECRET='...' FEISHU_TITLE='agentping · failed' python3 server/feishu_send.py "构建失败"

# 状态卡片（推荐）
python3 server/feishu_send.py --state finished --task "fix login bug" --host mac --agent opencode --dur 93000
python3 server/feishu_send.py --state waiting  --task "是否删除 build/ 目录" --host deb --agent pi
python3 server/feishu_send.py --state failed   --task "gradle :app:assembleRelease" --detail "Unresolved reference" --host mac

# 只看 payload，不发送
python3 server/feishu_send.py --state failed --task demo --dry-run
```

卡片参数：

| 参数 | 说明 |
|---|---|
| `--state` | `finished` / `waiting` / `failed` / `started`，决定颜色和副标题 |
| `--task` | 任务摘要，正文加粗显示 |
| `--detail` | 补充信息，超过 600 字符截断 |
| `--host` / `--agent` / `--session` | 元信息行，缺省则不显示 |
| `--dur` | 耗时，**毫秒**，自动格式化成 `1m33s` |
| `--title` | 覆盖卡片标题，默认 `agentping · <state>` |

不传 `--state` 时走纯文本，老用法完全兼容。

退出码：`0` 成功，`1` 飞书返回非 0，`2` 缺配置。

### 6.3 行为

- 只对 `11232` 重试，退避 1s → 2s → 4s
- 网络异常 / 超时统一归一成 `{"code": -1}`
- 自动挑选一个存在的 CA bundle（见下节）
- 脚本里的 `build_card` / `send` / `gen_sign` 可直接被 import，方便并入 `agent-notify`

### 6.4 TLS 坑（必读）

首次运行会直接失败：

```
SSL: CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain
```

两个原因叠加：

1. **`open.feishu.cn` 把自签名根证书也放进了证书链**（握手第三张是 `C=US, O=DigiCert Inc, CN=DigiCert Global Root G2`，自己签自己）。OpenSSL 3.x 视之为错误，而 curl 用的 SecureTransport 容忍。**所以 `curl` 能跑、`python urllib` 不能跑**。
2. 本机 brew 安装的 Python 默认 CA 路径 `/usr/local/etc/openssl@4/cert.pem` **不存在**，等于没有信任锚。

脚本里按顺序找第一个存在的文件作为 CA：`SSL_CERT_FILE` → `/etc/ssl/cert.pem` → brew 的 `openssl@3` → 各发行版路径 → `certifi`。

> 多机部署时注意：Alpine、Debian slim 镜像默认也没有 CA，需要装 `ca-certificates`。

## 7. 与 AgentPing 对接

### 7.1 方案 A：双投递（推荐）

ntfy 继续负责历史和 App 时间线，飞书只负责"响一声"。

```
agent hook → agent-notify ──┬─→ ntfy    （历史、时间线）
                            └─→ 飞书    （通知送达）
```

改动范围：`server/agent-notify` 里增加一次 HTTP POST，失败不影响 ntfy 投递。

### 7.2 方案 B：完全替换

去掉 ntfy，只发飞书。历史靠飞书群聊记录。改动最小，但失去 App 里的结构化时间线。

### 7.3 状态到卡片颜色

已由 `server/feishu_send.py --state` 实现，见 6.2 节。

| 状态 | header.template | 副标题 | 含义 |
|---|---|---|---|
| `finished` | `green` | 完成 | 正常结束 |
| `waiting` | `orange` | 等待处理 | 等待用户确认，需要动作 |
| `failed` | `red` | 失败 | 失败，优先级最高 |
| `started` | `grey` | 开始 | 仅时间线，不建议推送 |

## 8. 安全清单

1. Webhook URL 和 secret 都按密码处理：`chmod 600` 的配置文件，不进 git，不进 shell history。
2. 怀疑泄露就立刻在机器人详情页重置 secret；URL 只能删机器人重建。
3. 开启签名校验；能固定出口 IP 就同时开 IP 白名单。
4. 关键词不要用泛词（如 `test`、`update`），否则等于没设。
5. 机器人不能撤回自己的消息，误发只能群主手动撤——测试时别往有人的群里发。

## 9. 已知限制

- **自定义机器人不支持消息加急**（电话 / 短信加急需自建应用 + `im/v1/messages/:id/urgent`，并走 tenant_access_token）。
- 不能撤回自己发的消息。
- 不能获取群成员 open_id，不能按邮箱 / 手机号 @ 人。
- 卡片不支持服务端回调交互。
- 不能跨群复用，一个机器人绑一个群。

如果后面需要"手机静音也必须响"，升级路径是：建自建应用 → 申请 `im:message` 系列权限 → 用 `tenant_access_token` 调发消息接口 → 对 `message_id` 调加急接口。

## 附录 A：可复制的调试命令

```bash
# 1) 最简连通性测试（不带签名）
curl -s -X POST -H "Content-Type: application/json" \
  -d '{"msg_type":"text","content":{"text":"ping"}}' \
  "$FEISHU_WEBHOOK"

# 2) 看证书链里有没有自签名根
echo | openssl s_client -connect open.feishu.cn:443 -servername open.feishu.cn -showcerts 2>/dev/null \
  | grep -E "s:|i:"

# 3) 本机 curl 是否可用（ssl_verify_result:0 表示校验通过）
curl -s -o /dev/null -w "http:%{http_code} ssl:%{ssl_verify_result}\n" \
  -X POST -H "Content-Type: application/json" -d '{"msg_type":"text","content":{"text":"x"}}' \
  "$FEISHU_WEBHOOK"
```

## 附录 B：参考

- 自定义机器人使用指南：<https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot>
- 消息卡片概述：<https://open.feishu.cn/document/uAjLw4CM/ukzMukzMukzM/feishu-cards/feishu-card-overview>
