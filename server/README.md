# 雾灯酒馆全站周榜（可选服务）

默认离线版和正式站候选源都使用 `<meta name="tavern-weekly-ranking" content="off">`。此时页面仍显示「本地人气榜」，**完全不请求周榜 API**，也不会给新对话打统计标记。仅在运营方确认后才同时打开前端和服务端开关。

## 统计口径与数据

- 北京时间周一 00:00 起算自然周。只计内置角色 `yan`、`xing`、`neon`、`amber` 的新对话发送第一条用户消息的次数；不计打开、第二条消息、示例、已有或导入历史，不回填。不是独立用户数。
- 首条消息与模拟回复仍然全部在客户端运行。唯一写入请求体为例如 `{"characterId":"xing"}`。请求不带 Cookie 和 Referrer，不发送聊天文本、对话 ID、账号 ID 或设备 ID。SQLite 表只有 `week_start`、`character_id`、`count`；无逐条事件日志。12 周前的聚合行在下一次成功写入时清理。
- 匿名统计只做合理限流、按正常客户端流程去重；不是独立用户数据，也不能保证阻止有意刷榜。浏览器去重标记留在新对话本地，首条消息确认后立即移除；不排队，不重放，服务不可用或限流时会漏计，且极端的多标签页并发不能严格去重。服务端有内存全局限流，源站可审慎加边缘限流。不要把 API 请求路径接入已有原始请求日志；上游 CDN 仍可能按账户策略记录访问日志。
- API 为空是「本周暂未有新对话」，不可用或服务端未启用是明确标注的「本地人气榜」。关闭功能不会改动任何本地故事、世界书或自建角色。

## 经批准后启用

1. 用独立低权限用户和持久化目录运行 Python 3.11+，安装系统 IANA 时区数据（常见 Linux 自带）；不需要 pip 依赖。数据库目录应仅服务用户可写。示例启动命令（按环境调整路径）：

   ```sh
   python3 /opt/mistlamp-ranking/weekly_ranking.py \
     --port 8765 --origin https://tavern.ronova.top \
     --database /var/lib/mistlamp-ranking/ranking.sqlite3 --enable-ranking
   ```

   非启用模式可省略最后两个参数，不创建数据库。服务仅绑定 127.0.0.1，禁止直接暴露端口。重启、启动与回滚请使用主机现有服务管理流程。

2. 在同源 HTTPS vhost 中配置精确路径。先在测试站验证代理；正式配置应评估现有规则，不覆盖站点其它路径。

   ```nginx
   location = /api/tavern/weekly-ranking {
       access_log off;
       client_max_body_size 128;
       proxy_request_buffering on;
       proxy_connect_timeout 2s;
       proxy_read_timeout 5s;
       proxy_next_upstream off;
       proxy_cache off;
       proxy_set_header X-Real-IP "";
       proxy_set_header X-Forwarded-For "";
       proxy_set_header Cookie "";
       proxy_pass http://127.0.0.1:8765;
   }
   ```

   Nginx 默认透传 `Origin` 与 `Sec-Fetch-Site`，不要添加 CORS 或改写这两个请求头。确保 CDN 不缓存该路径、请求记录策略符合站主授权，CSP 允许现有同源 `connect-src 'self'`。若需要按来源限流，请由站主选择可信代理配置，仅用边缘内存计数，不附加身份标识给业务服务。服务本身限制最多突发 18 次接受写入，之后约 90 次/分钟。
3. 只把确认启用环境部署副本里的该 meta 标签从 `off` 改为 `on`。只在 HTTPS 生效，正式启用之前先在 staging 验证一条内置角色的新会话，不往正式榜写测试数据。离线 ZIP 保持 `off`。初次联机前仍可显示本地人气榜；下次成功获取后显示「全站周榜」。
4. 回滚先将 meta 还原 `off`，然后停用服务写入（去掉 `--enable-ranking` 或关闭单独服务）；旧页面也不能继续写入。不要删数据库或改站点权限作为常规回滚步骤。

`GET /api/tavern/weekly-ranking`：返回 `enabled`、北京时间周起始日期 `weekStart`、排名明细 `rows`。  
`POST /api/tavern/weekly-ranking`：固定同源、JSON、有限请求体及内置角色，不接受其它字段。

## 验证

```sh
cd server && python3 -m unittest -v
# 可选，隔离工作副本里的测试：
cd .. && node --test test_frontend.mjs
```

Python 测试起真实 loopback HTTP 服务和临时 SQLite；前端测试执行 HTML 提取的实际函数，模拟网络、时钟和 DOM。两套均不接触线上、没有使用真实用户数据。仍需部署后浏览器联调，不以这些测试替代 Android 实机验收。
