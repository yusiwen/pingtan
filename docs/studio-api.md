# 网页服务接口与状态机

两个进程共用一套声音接口：

| 进程 | 端口 | 作用 |
|---|---|---|
| `studio_server.py` | 8770 | 完整流水线：上传 → 选音色/录音 → 出片 → 成果 |
| `recorder_server.py` | 8765 | 只要录音页时的独立入口 |

两者都只监听 `127.0.0.1`，无鉴权，**不得暴露公网**。远程用 SSH 隧道
（`ssh -N -L 8770:127.0.0.1:8770 user@host` 后开 `http://localhost:8770`）。

## studio_server.py 路由

处理顺序：先 `VoiceAPI`（`v_get`/`v_post`），未命中再走本进程自己的分支。

### GET

| 路径 | 返回 |
|---|---|
| `/` | `web/studio.html` |
| `/record` | `web/recorder.html`（录音页，内嵌用） |
| `/api/voices` | `list_voices()`：预置 edge 音色 + 克隆片段 |
| `/api/jobs` | `{"jobs": [...]}` 任务列表（已去掉 log 字段） |
| `/api/jobs/<id>?from=N` | 单任务详情，log 从第 N 行起（轮询用） |
| `/api/jobs/<id>/out.mp4` | 成片，支持 `Range`（206）以便拖进度条 |
| `/api/jobs/<id>/deck.pptx` | PPT |
| `/api/jobs/<id>/build/subs.srt` | 字幕 |
| `/api/jobs/<id>/source.md` | 抽取后的文本 |
| `/api/jobs/<id>/deck.json` | 页结构 |

### POST

| 路径 | body | 说明 |
|---|---|---|
| `/api/upload` | multipart 或**裸字节** | 流式落盘，**不读进内存**；文件名走 multipart filename 或 `X-Filename`（URL 编码）头；扩展名白名单 `UPLOAD_EXT`；上限 `MAX_UPLOAD = 2GB` |
| `/api/url` | `{"url": "https://..."}` | 语料来自链接：只做校验（scheme/内网/解析）与登记，**不下载**；返回 `uploaded` 任务。抓取在出片时由流水线做一次，命中 `day/url/<sha1>/` 缓存 |
| `/api/jobs/<id>/start` | JSON 配置 | 提交渲染；**body 为空 / 非 JSON / engine 不在 edge\|f5\|http 一律 400** |
| `/api/jobs/<id>/stop` | 空 | 杀子进程，状态 `canceled` |

### DELETE

| 路径 | 说明 |
|---|---|
| `/api/jobs/<id>` | 先 stop 再整目录删除 |

### start 的配置字段

```json
{"engine": "edge|f5|http", "voice": "zh-CN-YunxiNeural",
 "ref": "voices/refs/clip01.wav", "ref_text": "voices/refs/clip01.txt",
 "minutes": 3, "mode": "script|llm|auto", "asr_model": "small"}
```

`ref` 必须是仓库内路径（解析后校验在 `HERE` 之下），防止借 start 读任意文件。

URL 任务没有上传文件：`Job.src` 是 URL 本身，worker 用它当 `slidecast.py run` 的输入
（`ingest.one()` 认识 http 前缀），`meta.json` 里也记 `src`，重启后照样能恢复。

## 鉴权（只在绑非回环地址时生效）

`--host 0.0.0.0` 时必须有令牌（`--token` / `SLIDECAST_TOKEN`，都没给就 `secrets.token_urlsafe(12)`
当场生成并打印）。校验顺序：

1. `TOKEN` 为空（绑 `127.0.0.1`）→ 放行
2. 客户端地址是回环（含 SSH 隧道，源地址 127.0.0.1）→ 放行
3. `?t=<token>` → 放行并 `Set-Cookie: sc_token=...; HttpOnly; SameSite=Lax; Max-Age=604800`
4. 请求头 `X-Token: <token>` → 放行
5. 其余 → 401 `{"error": "需要令牌：..."}`

`_gate()` 在 `do_GET` / `do_POST` 的第一行调用，早于读 body —— 401 时不必消费请求体。
页面内的 fetch 与 `<video>`、下载链接同源，cookie 自动带上，前端零改动。

## 状态机

```
uploaded ──start──> queued ──> running ──> done
   │                  │           │ └────> failed
   │                  │           └──────> canceled（用户 stop）
   └──────────────────┴──────────────────> interrupted（服务重启时被判定的在途任务）
```

- 状态取值：`uploaded | queued | running | done | failed | canceled | interrupted`
- `RUN_LOCK` 是**全局单槽位**：f5 与 ffmpeg 都吃满 CPU/GPU，并发只会互相拖死，因此其余任务排队
- 阶段文案 `STAGE_RULES` 把子进程 stdout（`== 1/4 …`、`TTS done`、`拍摄完成`）映射成进度百分比
- 每个关键节点都调 `save_meta(job)` 落盘，进程被杀也不会丢状态

## 重启恢复（`recover()`）

启动时扫 `jobs/*/meta.json`：

| meta 里的状态 | 恢复成 |
|---|---|
| `running` / `queued` | `interrupted`，stage「上次中断」，error「服务重启打断了这次渲染，用同样配置重跑即可」 |
| `done` | `done`，progress 100 |
| `failed` | `failed`，保留原 stage |
| 缺 config | `uploaded`（待配置） |

`config` 完整保留，所以页面能一键「同配置重跑」。

## meta.json 字段

```json
{"id": "12位hex", "filename": "原文件名", "created": "ISO 时间",
 "status": "done", "stage": "完成", "progress": 100,
 "config": {...}, "result": {...}, "error": ""}
```

## VoiceAPI（voice_api.py）—— 两个进程共用

`v_get` / `v_post` 返回 `True` 表示已处理，宿主不再往下走。**宿主必须自己读 body**，
而且只能读一次（`/api/upload` 除外，它走流式）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/script` | 朗读稿文本（`voices/ref.txt`） |
| GET | `/api/state` | 当前录音状态：take 名、体检结果、片段列表、是否已验收 |
| GET | `/api/clip/<name>` | 参考片段（Range 支持） |
| GET | `/api/sample/<name>` | 合成试听 |
| GET | `/api/take/<name>` | 原始录音回放 |
| POST | `/api/record` | 上传录音字节 → 体检 + 归一化 → `voices/me.wav` + `takes/` |
| POST | `/api/split` | 切成 8–12 秒候选片段（`ref_cutter.py`，纯 ffmpeg 硬切，不合成） |
| POST | `/api/preview` | 用选中片段合成固定试听文本（`SAMPLE_TEXT`，95 字），按 sha1 缓存 |
| POST | `/api/choose` | 选中哪个片段 |
| POST | `/api/accept` | 验收通过 → 写 `CHOICE.json`（含 `accepted_at`） |

所有路径参数都做了防目录穿越（`..` 一律 400）。
