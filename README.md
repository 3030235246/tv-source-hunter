# tv-source-hunter

自动抓取、校验并聚合公开的 **IPTV 直播源** 和 **TVBox 点播接口**，输出可直接粘贴进播放器的 M3U / TXT / TVBox JSON。

- 零第三方依赖，Python 3.10+ 即可运行。
- 直播源：抓取公开 M3U / TXT 列表 → 频道名归并 → 并发探测可用性 → 去重排序 → 生成 M3U、TXT、JSON。
- 点播源：抓取公开 TVBox 配置（支持多仓 `urls` 与宽松 JSON）→ 实测 CMS 站点 → 校验 spider jar → 合并输出。
- 自带 GitHub Actions，每 6 小时自动更新并提交 `dist/`。
- 抓取失败或全部不可用时会保留上一次的输出，并用报告说明降级原因。

## 快速开始

直接运行（不安装）：

```bash
PYTHONPATH=src python3 -m tvsrc run all -c config/sources.json
```

或安装为命令：

```bash
pip install -e .
tvsrc run all -c config/sources.json
```

没有 setuptools 的环境（比如部分精简系统）直接用上面的 `PYTHONPATH=src python3 -m tvsrc` 即可，项目本身不依赖任何第三方包。

运行单个流水线：

```bash
tvsrc run live       # 只抓直播
tvsrc run vod        # 只抓 TVBox 点播
tvsrc run all --strict   # 任一流水线降级时返回非零退出码
```

单独探测：

```bash
tvsrc probe stream "https://example.com/live.m3u8"
tvsrc probe site "https://example.com/api.php"
```

测试（不访问外网，使用本地假源）：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## 输出

运行后生成：

| 文件 | 说明 |
| --- | --- |
| `dist/live/iptv.m3u` | 直播源 M3U，按分组和频道排序，同一频道保留多路可用源 |
| `dist/live/iptv.txt` | TVBox 常见的 TXT 直播格式，`频道名,#genre#` + `频道名,url#url2` |
| `dist/live/channels.json` | 频道、分组、全部 url、耗时、来源 |
| `dist/live/report.json` | 每个源抓取/探测结果、失败样例、汇总 |
| `dist/vod/tvbox.json` | 合并后的 TVBox 点播配置 |
| `dist/vod/report.json` | 每个源、CMS 探测失败样例、spider 选择、汇总 |

TVBox 一般填这个地址即可：

```text
https://raw.githubusercontent.com/<用户名>/<仓库>/main/dist/vod/tvbox.json
```

默认分支不是 `main` 时把路径里的 `main` 换成你的分支名。

国内访问 raw 慢时可以用镜像（jsDelivr 有缓存延迟）：

```text
https://cdn.jsdelivr.net/gh/<用户名>/<仓库>@main/dist/vod/tvbox.json
```

直播源对应：

```text
https://raw.githubusercontent.com/<用户名>/<仓库>/main/dist/live/iptv.m3u
https://raw.githubusercontent.com/<用户名>/<仓库>/main/dist/live/iptv.txt
```

## GitHub Actions 自动更新

先上传到 GitHub（如果下载的是 zip，先解压）：

```bash
git init -b main
git add .
git commit -m "init"
git remote add origin https://github.com/<用户名>/<仓库>.git
git push -u origin main
```

把仓库推到 GitHub 并启用 Actions 后，`update.yml` 会：

1. 跑测试；
2. 在 `main` 分支、定时任务或手动 `workflow_dispatch` 时运行 `tvsrc run all`；
3. 有变化时自动提交 `dist/`。

首次使用建议在 Actions 里手动运行一次 `update-tv-sources`。

生成 `tvbox.json` 时，`vod.self_live` 会把本仓库的直播 M3U 自动加进 TVBox 的 `lives`。Actions 中默认用：

```text
https://raw.githubusercontent.com/<owner>/<repo>/<branch>/dist/live/iptv.m3u
```

想改成 Pages 或自己的镜像，在仓库 **Settings → Variables** 里设置 `LIVE_M3U_URL`，或者在 `config/sources.json` 的 `vod.self_live.url` 里写死。仓库是私有时 raw 地址需要 token，TVBox 通常无法访问，建议使用 Pages 或公开仓库。

## 配置说明

配置文件是 `config/sources.json`，支持 `//` 注释和尾逗号（不要求，但允许）。数组会整体替换默认值，对象会与默认值合并。

### 源

直播源：

```json
{
  "name": "我的直播源",
  "url": "https://example.com/live.m3u",
  "format": "auto",
  "enabled": true
}
```

- `format` 可为 `auto`（根据内容判断）、`m3u`、`txt`。
- 支持 `mirrors`：额外候选地址数组；raw.githubusercontent.com 地址还会自动尝试 `http.auto_mirrors` 里的镜像模板，模板变量为 `{owner}`、`{repo}`、`{ref}`、`{path}`、`{url}`。
- 可用 `headers` 给抓取加请求头。

点播源：

```json
{
  "name": "我的 TVBox 配置",
  "url": "https://example.com/tvbox.json",
  "enabled": true
}
```

源里的 `urls`（多仓配置）会自动展开，深度和数量由 `vod.max_sub_depth`、`vod.max_configs` 限制。

### 直播

| 字段 | 作用 |
| --- | --- |
| `filters.include` / `filters.exclude` | 对规范化后的频道名做正则筛选 |
| `filters.group_include` / `filters.group_exclude` | 对分组做正则筛选 |
| `probe.timeout` / `probe.concurrency` | 探测超时与并发 |
| `probe.max_per_channel` | 每个频道最多保留几路源 |
| `max_channels` | 最多输出频道数，`0` 为不限制 |
| `aliases` | 额外频道别名，例：`{"CCTV-1HD": "CCTV-1"}` |
| `group_map` | 来源分组名映射，例：`{"News": "新闻"}` |
| `group_order` / `channel_order` | 输出排序；内置了常见 CCTV、卫视排序 |
| `logo_template` | 频道没台标时的模板，例：`https://example.com/logo/{name}.png` |
| `x_tvg_url` | M3U 头部的 EPG 地址 |

频道名会做常见归一：`CCTV1综合` / `中央一台` / `央视一套` → `CCTV-1`，`CCTV5+体育赛事` → `CCTV-5+`，`CCTV-4K超高清` → `CCTV-4K`；`湖南卫视高清` → `湖南卫视`；同时去掉 `HD`、`1080P`、`「移动」` 等标签。原始名称完全不认识时会原样保留。

直播探测成功条件：HTTP 2xx，读取到内容，内容为 `#EXTM3U` 播放列表或视频/音频二进制；HTML、JSON、空响应会判为失败。排序优先级为：画质提示（8K/4K/1080/高清）→ 延迟 → 源顺序。画质提示来自原始名称和 URL 中的关键词，因此不等于真实码率。

### 点播

| 字段 | 作用 |
| --- | --- |
| `include_spider_sites` | 是否合并 `type: 3` 爬虫站点，默认 `true` |
| `spider_source` | 指定用哪个源的 spider（填源 `name` 或 URL）；留空自动选择 |
| `max_jar_candidates` | 最多尝试几个 spider jar |
| `filters.exclude` | 对站点名称、api、ext 做正则过滤；默认过滤网盘、Emby、Jellyfin 等需账号/会员的站点 |
| `max_sites` | 最多输出站点数 |
| `probe.queries` | 探测 CMS 时拼接的查询参数，默认 `ac=videolist&pg=1`、`ac=detail&pg=1` |
| `max_parses` / `max_flags` / `max_lives` | 合并的解析、flag、直播入口上限 |
| `max_configs` / `max_sub_depth` | 多仓展开上限 |
| `max_probe_sites` | 单次最多探测多少个 CMS 接口 |
| `self_live` | 把本项目生成的直播 M3U 加入 TVBox 的 `lives` |

**为什么只有一个 spider？** TVBox 配置只有一个全局 `spider` 字段，不同源的爬虫站点依赖各自的 jar。本项目会从配置源中挑选一个校验通过（md5 一致、能作为 zip 解析）的 spider，只把它所属源的 `type: 3` 站点合进来；其他源只贡献通过实测的 CMS 站点（`type: 0/1/4`），避免“拼出来的站点全部打不开”。

如果不需要爬虫站点，设置 `"include_spider_sites": false`，输出的就全部是实测可用的 CMS 站点。

CMS 探测成功条件：接口返回 JSON 且能找到非空影视列表，或返回包含 `<video>`、`<name>` 的 XML；HTML、空列表、空响应、超时均失败。

站点、解析的 `api`、`ext` 以及直播入口的相对路径会按“来源配置 URL”解析成绝对地址，避免合并到本仓库后相对路径失效。

## 降级与安全

- 若一次运行拿不到任何可用结果，不会覆盖旧的 `dist/...` 数据文件，只更新 `report.json`，其中 `summary.degraded` 会标明降级原因。
- GitHub Actions 提交前会 `git pull --rebase`，避免和手动提交冲突。
- 本项目只汇总第三方公开 URL，不托管、不缓存也不修改任何音视频内容；上游源随时可能失效或变更，请遵守当地法律法规和平台条款。

## 项目结构

```text
src/tvsrc/
  config.py     配置默认值、合并与校验
  http.py       HTTP 抓取、重试、镜像候选
  parsers.py    M3U / TXT / TVBox JSON 解析
  normalize.py  频道名归一、分组、排序
  probe.py      直播流探测、CMS 接口探测
  live.py       直播流水线
  vod.py        点播流水线
  cli.py        命令行入口
config/sources.json   默认源配置
tests/                本地假源测试，不需要外网
```

## License

MIT
