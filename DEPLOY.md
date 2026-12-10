# 🚀 部署指南

线上环境的更新流程与故障排查。本地开发看 [README.md](README.md)。

## 线上环境

| 项 | 值 |
|---|---|
| 云厂商 | 腾讯云（Ubuntu） |
| 主机名 | `VM-0-3-ubuntu` |
| 登录用户 | `ubuntu` |
| 项目路径 | `/home/ubuntu/ah-ah-korean` |
| 虚拟环境 | `/home/ubuntu/ah-ah-korean/venv` |
| 进程管理 | systemd 服务 `ahah.service`（`Restart=always`，挂掉 5 秒后自动重启） |
| WSGI 服务器 | gunicorn 26.0.0，2 个 sync worker，timeout 120s |
| 监听方式 | unix socket `/home/ubuntu/ah-ah-korean/gunicorn.sock` —— **不是 TCP 端口** |
| 反向代理 | nginx（服务以 `Group=www-data` 运行，让 nginx 能读该 socket） |
| 日志 | `logs/gunicorn_access.log`、`logs/gunicorn_error.log` |

### 照片拉花配置

功能使用百炼视觉模型分析照片（默认 `qwen3.7-plus`），并使用 `DEEPSEEK_API_KEY` 调用现有文本模型评分。在服务器 `.env` 设置：

```env
VISION_API_KEY=你的百炼APIKey
VISION_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
VISION_MODEL=qwen3.7-plus
IMAGE_PER_MINUTE_LIMIT=3
```

`Pillow` 随 `requirements.txt` 安装。上传请求最大约 6MB（照片本身最多 5MB），nginx 对应站点需允许 multipart 请求：

```nginx
client_max_body_size 7m;
```

图片只在请求内存中处理；`image_usage` 仅保存用户 ID 和成功调用时间。视觉模型只收到图片，DeepSeek 评分只收到场景摘要与用户韩文。更新依赖/环境变量后执行 `sudo systemctl restart ahah`。百炼模型 ID 与区域可用性以控制台为准。

配置存档：[deploy/gunicorn.conf.py](deploy/gunicorn.conf.py)、[deploy/ahah.service](deploy/ahah.service)

> ⚠️ 这两份是**存档副本**。服务器上用的是它自己那两份（`~/ah-ah-korean/gunicorn.conf.py` 和 `/etc/systemd/system/ahah.service`，均未纳入 git）。在服务器上改了配置，记得同步回仓库，否则换机器时就丢了。

---

## 日常更新

代码 push 到 `origin/main` 之后，登上服务器执行：

```bash
cd ~/ah-ah-korean && git pull origin main && sudo systemctl restart ahah
```

用 `&&` 串起来的好处是**前一条失败就自动停下**，不会出现「代码没拉下来却把服务重启了」这种假成功。

### 必须重启，不能只 pull

`src/ai_handler.py` 等模块在**进程启动时**被 import 进内存。只 `git pull` 不重启，跑的还是旧代码。

### 验证

```bash
systemctl status ahah
```

看到 `active (running)` 且 `since` 是刚才的时间即可（按 `q` 退出）。

想直接测后端（绕过 nginx，直接打 socket）：

```bash
curl -s --unix-socket ~/ah-ah-korean/gunicorn.sock -X POST http://localhost/api/chat -H 'Content-Type: application/json' -d '{"message":"介绍一下韩语助词"}' | head -c 300
```

返回一大段中韩对照的讲解 = 正常。返回空 `reply` 或报错 = 看下面的排查。

---

## ⛔ 一条铁律：绝不手动执行 gunicorn

**只用 `sudo systemctl restart ahah`。**

如果手动敲 `gunicorn -c gunicorn.conf.py wsgi:application`，会出现**两套 gunicorn 抢同一个 unix socket**：后启动的那套会把先启动的 socket 文件 unlink 掉再建自己的，于是 systemd 那套虽然 `active (running)`，却一个请求都收不到。

症状是**「重启成功了但改动就是不生效」**，不知道内情几乎查不出来。2026-08-20 踩过一次。

---

## 故障排查

### 先看日志

```bash
tail -30 ~/ah-ah-korean/logs/gunicorn_error.log
```

绝大部分启动失败和 500 错误都在这里面。

### 502 Bad Gateway

nginx 连不上 socket。依次检查：

```bash
systemctl status ahah                          # 服务是不是挂了
ls -l ~/ah-ah-korean/gunicorn.sock             # socket 文件还在不在
sudo ss -lxp | grep gunicorn.sock              # 谁在监听
```

### 怀疑跑了多套实例

```bash
sudo ss -lxp | grep gunicorn.sock
```

**正常只有一行。** 出现两行（inode 号不同）就是抢 socket 了：

```
u_str LISTEN 0 2048 .../gunicorn.sock 106316427 * 0 users:(("gunicorn",pid=3903705,...))
u_str LISTEN 0 2048 .../gunicorn.sock 106316195 * 0 users:(("gunicorn",pid=3903610,...))
```

排查哪个是 systemd 管的：

```bash
systemctl show ahah -p MainPID
```

清理时**必须对多余的那套用 `kill -9`**：普通 `kill` 会让 gunicorn 退出时执行清理逻辑，把**正在服役的那个 socket 文件**一起 unlink 掉，网站立刻 502。

推荐顺序（无论谁是多余的都安全）：

```bash
sudo systemctl restart ahah        # systemd 那套重建 socket 并接管
kill -9 <多余的master和worker PID> # 剩下的成了孤儿，强杀回收内存
```

### `git pull` 报 `Your local changes would be overwritten`

有人直接在服务器上改过代码。**别硬来**，先看清楚：

```bash
git status && git diff
```

确认那些改动不要了，再 `git checkout -- .` 丢弃后重新 pull。

---

## 依赖变更

如果 `git pull` 的输出里出现了 `requirements.txt`，重启前必须先装：

```bash
cd ~/ah-ah-korean
venv/bin/pip install -r requirements.txt
sudo systemctl restart ahah
```

> 必须用 `venv/bin/pip`，不能直接敲 `pip` —— 那会装到系统 Python 里，而 gunicorn 用的是 venv 里的解释器，等于没装。

---

## 🔊 朗读服务（服务端 TTS）

打字素材在电脑、手机和微信中统一播放服务端 SunHi 韩语音频，不再选择设备音色。
接口为 `GET /api/tts?text=...`，代码在 `src/tts.py`，供应商是微软 Edge 免 key 接口。

### 缓存

合成结果缓存在 `instance/tts_cache/`：`git pull` 不会动它、`rm -rf` 清掉也只是下次重新合成。
**别当垃圾清理**——预热过的素材靠它秒回。

上线后建议跑一次预热（串行限速，约 20-35 分钟，可 Ctrl+C 中断续跑）：

```bash
cd ~/ah-ah-korean && venv/bin/python scripts/prewarm_tts.py
```

预热会先归一化素材文本，与实际朗读请求使用相同缓存键；已缓存的素材会自动跳过。
缓存只存在运行脚本的机器上，不随 Git 上传，因此部署到服务器后需要在服务器执行此命令。

### 冒烟测试

```bash
cd ~/ah-ah-korean
venv/bin/edge-tts --voice ko-KR-SunHiNeural --text "안녕하세요" --write-media /tmp/t.mp3 && ls -l /tmp/t.mp3
curl -s --unix-socket ~/ah-ah-korean/gunicorn.sock "http://localhost/api/tts?text=안녕하세요" -o /tmp/api.mp3 -w '%{http_code} %{content_type}\n'
```

两条都应出 10KB 左右的 mp3。`/api/tts` 返回 503 = 服务器没装 edge-tts（跑上一节装依赖 + 重启）。

### 403 / 合成失败排查

国内 IP 访问微软接口有被限流返回 403 的历史，处置顺序：

1. **升级 edge-tts**（最常见原因，协议令牌随版本更新）：
   `venv/bin/pip install -U 'edge-tts>=7.2.7' && sudo systemctl restart ahah`
2. **校时钟**：`timedatectl`（令牌是时间派生的，时钟漂移会 403）
3. **降速**：别高频批量请求（预热脚本已内置 1 秒间隔）
4. **换供应商**：只改 `src/tts.py` 里的 `_synthesize_to_file()` 和 `PROVIDER_TAG`
   （备选：腾讯云 TTS 同机房延迟最低、Azure 官方 Speech 同音色有免费额度）

合成失败会在 `logs/gunicorn_error.log` 里留一行 `[TTS] synth failed [hash]: 异常类型`。

---

## ⚠️ 关于 `.env`

`.env` 被 gitignore，**不会随 `git pull` 更新**，服务器上那份是独立维护的。里面至少要有：

```
DEEPSEEK_API_KEY=sk-...
```

**这个文件有双重身份**，改动时要格外小心：

1. `ahah.service` 里的 `EnvironmentFile=` 让 **systemd** 解析它
2. 代码里的 `load_dotenv()` 让 **python-dotenv** 解析它

systemd 的解析规则比 python-dotenv 严格得多：**不支持 `export KEY=value` 写法，值里有空格必须加引号，也不支持变量展开**。写了 systemd 解析不了的行，会导致**整个服务起不来**（而不只是环境变量读不到）。

改完 `.env` 记得重启并确认：

```bash
sudo systemctl restart ahah && systemctl status ahah
```

---

## 数据库

用户数据在 `~/ah-ah-korean/instance/data.db`。`instance/`、`*.db` 都在 `.gitignore` 里，**`git pull` 不会覆盖它**，可以放心更新。

表结构变更由 `app.py` 里的 `init_db()` 在启动时自动迁移（`ALTER TABLE` 加列，已存在则跳过）。

备份：

```bash
cp ~/ah-ah-korean/instance/data.db ~/data.db.bak
```

### 日常看数据（用户数 / PV·UV / 练习量 / AI 调用）

不用连数据库、不用写 SQL：

```bash
cd ~/ah-ah-korean && venv/bin/python scripts/stats.py            # 最近 14 天
venv/bin/python scripts/stats.py --days 30                       # 换时间跨度
sudo venv/bin/python scripts/stats.py                            # 读不了 nginx 日志时加 sudo
```

几点要知道：

- **腾讯云控制台看不到 PV/UV**。CVM 监控只有 CPU 和公网带宽，本站没接 CLB/CDN/WAF/CLS，
  所以 PV 的唯一来源是 access log，数据库也不记访问。
- **PV 只算 `GET /`（首页打开次数）**，静态资源和 `/api/*` 不算；**UV 按 IP 去重**，
  只有 nginx 日志有真实 IP，退到 `logs/gunicorn_access.log` 时 UV 会显示 `-`。
- **时区**：`created_at` 是 SQLite 的 `CURRENT_TIMESTAMP`（UTC），脚本统一 `+8 小时`
  转北京时间再按天分组，所以看到的「今天」是真正的北京日期。
- nginx 日志默认每日轮转、保留 14 份，脚本会自动连带读 `access.log.1` 和 `.gz`；
  想看更早的历史得自己 `zgrep`。`logs/gunicorn_access.log` **没有轮转**，会一直涨，
  嫌大就给它补一份 logrotate 配置。
- 脚本以只读方式打开数据库（URI `mode=ro`），不会误改线上数据。

---

## 📰 新闻素材每日更新（cron）

「新闻时事」题材靠 `data/news.json` 供料，这个文件由 `scripts/fetch_news.py` 抓韩联社
公开 RSS 生成。**不跑就是吃老本**——库里日期停在哪天，用户练的就是哪天的标题。

> **`data/news.json` 不在版本控制里**（见 `.gitignore`）。它是 cron 每天改写的运行时产物，
> 一旦纳入 git，服务器上这份长期处于「已修改」状态，下次 `git pull` 只要提交里带了它就会
> 报 `local changes would be overwritten` 并**整体中止合并**——表现是「pull 看似执行了、
> 重启也成功、页面还是旧的」。所以：
>
> - 新机器/全新克隆后，先手动跑一次 `scripts/fetch_news.py`，否则「新闻时事」返回 503
>   （`REAL_NEWS` 兜底成空库，服务本身正常）。
> - 提交代码时不需要再刻意排除这个文件，它已经不在索引里了。

在服务器上装一条 cron（`crontab -e` 追加）：

```cron
30 4 * * * cd /home/ubuntu/ah-ah-korean && venv/bin/python scripts/fetch_news.py >> logs/fetch_news.log 2>&1 && sudo systemctl restart ahah
```

- **末尾的 `restart` 不是可选项**。`src/ai_handler.py` 的 `REAL_NEWS` 是模块 import 时
  加载一次、此后常驻内存的，gunicorn 也没开 `reload`（`workers=2, sync`）。所以脚本
  写完 `data/news.json` 只是换了磁盘上的文件，**跑着的进程照旧用启动那天的标题**，
  不重启等于白跑。重启会中断写入连接约 1–2 秒，放在凌晨 4:30 无感。
- `restart` 用 `&&` 串在抓取之后：脚本非 0 退出时不会去重启，避免抓挂了还白断一次服务。
  注意难度分类失败时脚本是 `return` 而非非 0 退出，那种情况仍会重启一次（文件没变，无害）。
- cron 里用 `sudo` 需要免密，否则没有 tty 会直接失败。**sudoers 是按解析后的绝对路径匹配的**：
  Ubuntu 做了 usrmerge，`systemctl` 实际是 `/usr/bin/systemctl`，照抄 `/bin/systemctl`
  会匹配不上，症状是「配置写了、还是要密码」。所以用下面这条自动取真实路径：

  ```bash
  SYSTEMCTL=$(command -v systemctl)
  echo "ubuntu ALL=(ALL) NOPASSWD: $SYSTEMCTL restart ahah" | sudo tee /etc/sudoers.d/ahah-restart
  sudo chmod 440 /etc/sudoers.d/ahah-restart
  ```

  验证要用 `-n`（非交互：需要密码会立刻报错，不会挂在那里等输入）：
  `sudo -n systemctl restart ahah && echo 免密OK`
- 改完 crontab 后**立刻手动跑一次**，别等第二天早上才发现问题：
  `cd ~/ah-ah-korean && venv/bin/python scripts/fetch_news.py && sudo systemctl restart ahah`
- `>> logs/fetch_news.log 2>&1` 只作用于前面的抓取命令，`restart` 的输出会走 cron 邮件。
  想一并记录就把末尾改成 `sudo systemctl restart ahah >> logs/fetch_news.log 2>&1`。
- 必须 `cd` 到项目根目录再跑：脚本按相对路径读写 `data/news.json`。
- `30 4` 是**服务器本地时区**，先 `timedatectl` 确认一下。
- 翻译与初次难度分类都读 `.env` 里的 `DEEPSEEK_API_KEY`。分类只给韩联社标题打 easy/medium/hard 标签，
  不生成或改写标题。**分类的容错是三级降级**：30 条一批失败会重试 3 次，仍失败就拆成 5 条一组重试，
  最后还分不出来的条目单独剔除，其余素材照常入库——**不会再因为一两条脏数据让当天素材全不更新**
  （旧实现任何一批出错就整轮作废，线上曾连续数日 `news.json` 停在旧日期，日志里只有一行
  「分类数量或标签无效」）。缺 key 时仍整轮不写库，避免未分类条目进入素材池。
  翻译失败则保留空 `translation`，下次带 key 再跑会自动补翻（幂等，已翻译的不会重翻）。
- 退出码约定：分类**完全**不可用（缺 key／所有条目都分不出来）或没有任何可入库素材时，脚本以非 0 退出，
  cron 的 `&& sudo systemctl restart ahah` 就不会白重启一次；只是个别条目被剔除时算成功，照常写库并重启。
- 新闻长短**不再是字数分档，而是两种素材形态**（都按有效字符统计，空格和标点不计）：
  - `short` = RSS 里的**新闻标题**，5-50 字符（库内绝大多数在 20-30）；
  - `long` = 进文章页摘出的**正文段落**，80-120 字符。
  所以「长段」需要额外请求文章页：每类最多抓 `PARA_FETCH_MAX=45` 个页面、间隔 0.25 秒，
  实测约 7 成能凑出合格段落（图注、署名、版权行会被过滤，凑不够 80 字的文章直接放弃）。
  单轮耗时从约 1 分钟涨到 **2-4 分钟**，cron 仍在凌晨跑，不影响用户。
- 长段的正文来自韩联社文章页，属**原文摘录**，不做任何改写；`link` 字段保留了原文地址。
  项目里一直是「只抓标题」以降低合规风险，改成摘段落等于放宽了这条线——仅限非商业教学用途，
  不要再把段落转发到其他公开渠道。
- 五个分类（政治/经济/社会/世界/文化）分别**轮流混排**：每类短标题 20 条 + 长段 20 条，
  合计 200 条；某个分类当天抓取失败只影响它自己的份额，其他分类照常入库。
- 旧库里的长段会按 `link` 复用正文，**不会重复请求文章页**；标题/段落的 `difficulty`
  与 `translation` 也会一并沿用，所以日常跑「新翻译」条数通常是个位数。
- 验证：手动跑一次，看末尾的「分类分布」是不是五个分类都有，以及 `[素材格]` 六格是否都不为 0：

```bash
cd ~/ah-ah-korean && venv/bin/python scripts/fetch_news.py
crontab -l                                  # 确认 cron 装上了
tail -20 logs/fetch_news.log                # 确认每天都在跑（含 restart 失败信息）
systemctl status ahah                       # 确认每天 04:30 之后 Active since 有更新
```

> 历史坑：早期版本按 `RSS_FEEDS` 顺序拼接后才截断 200 条，而每个分类约 88 条，
> 结果 politics + economy 就把 200 条配额吃满，社会/国际/文化三条线**从来没进过库**。
> 现在改成轮流取，别再改回顺序拼接。

---

## 从零重建（换机器 / 服务器挂了）

```bash
# 1. 拉代码
cd ~ && git clone https://github.com/ludan-xie/ah-ah-korean.git && cd ah-ah-korean

# 2. 建虚拟环境装依赖
python3 -m venv venv
venv/bin/pip install -r requirements.txt

# 3. 创建 .env（内容见上一节）
echo "DEEPSEEK_API_KEY=sk-your-key" > .env

# 4. 建日志目录
mkdir -p logs

# 5. 放置 gunicorn 配置
cp deploy/gunicorn.conf.py gunicorn.conf.py
#    ↑ 注意：配置里的路径都是 /home/ubuntu/ah-ah-korean/...，换了用户名或目录要改

# 6. 安装 systemd 服务
sudo cp deploy/ahah.service /etc/systemd/system/ahah.service
sudo systemctl daemon-reload
sudo systemctl enable --now ahah
systemctl status ahah

# 7. 配 nginx 反向代理到 unix socket（配置未纳入 git，需重新编写）
```

> 第 7 步的 nginx 配置目前**没有存档**，重建时需要重新写。有空应该把它也加进 `deploy/`。
