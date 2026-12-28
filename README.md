# Garmin × 训记｜力量训练数据打通、动作组回写与个人运动看板

我就是个编程小白，平时戴 Garmin，用训记记录力量训练。你有没有遇到过这种情况？明明做了好几组卧推，练完打开 Garmin Connect，却只看到一组「未知动作」。训记里都记过一遍了，能不能直接填回去？

我把这个想法丢给 AI，边练边试，搭了这个项目。现在进健身房，手表按开始，练完按结束，中间只在训记里记组就行。

- **打通两边的力量训练记录**。把同一节课配起来，手表看心率和负荷，训记看动作和重量，一节课只算一次。
- **把训记里的动作和组数写回 Garmin Connect**。比如卧推做了 4 组，每组分别是 10、10、8、8 次，就按这 4 组逐组写入次数和重量。先预览，确认后再写，写完自动读回来核对。目前只能回写手表记录为一组「未知动作」的训练，部分动作名称需要近似匹配。
- **搭自己的运动看板**。这周练了几次、胸背各练了几组、跑了多远、最近睡得怎么样，打开一个本地网页就能看。

**不懂代码也想试试？推荐直接把仓库链接丢给能在你电脑上运行命令的 AI。** [复制下面这段话就能开始](#让-ai-帮你搭起来)。

**[查看使用原理与限制](docs/guide.md)** · **[下载后打开模拟看板](demo.html)** · [动作映射表](xunji_mapping.json)

## 先看效果

![模拟运动看板，展示一周跑量、力量训练组数、肌群分布、睡眠和 HRV 趋势](docs/images/demo.png)

图中这周共有 4 次力量训练。右下角显示，3 次能在手表和训记中配对，另 1 次只在训记里有记录。看板保留了这次训练的组数和重量，手表负荷只覆盖有活动记录的部分。

下载仓库并解压，双击 `demo.html`。示例使用虚构数据，无需登录或联网。切换「本周」「近 7 天」「近 14 天」，可以对照上一周期，并查看每个肌群的组数。

## 让 AI 帮你搭起来

把下面这段话复制给 AI。第一次先跑通模拟看板，觉得好用再接自己的账号。

```text
我是编程小白，想把 Garmin 和训记的力量训练记录打通。请帮我在这台电脑上搭好这个项目。
https://github.com/rogerlin-97/garmin-xunji

先读 README，下载项目，打开 demo.html 给我看看。再帮我检查环境、装好依赖，
带我接入 Garmin 中国区账号和训记。密码、验证码和 API Key 留给我在本机输入，不要让我发到聊天里。
先只读同步，生成我的个人运动看板，告诉我最近一节力量训练有没有配对成功。
如果可以回写，先列出要改的 Garmin 活动、动作、组数、每组次数和重量。
等我确认后再写入，写完逐组核对结果。
```

## 项目来源与技术架构

这个项目从一个本地运动面板演变而来。Python 脚本从两端读取记录，在本机配对，再把汇总结果嵌入一个可离线打开的 HTML 文件。

| 模块 | 来源与实现 |
| --- | --- |
| Garmin Connect | 直接依赖社区库 [cyberjunky/python-garminconnect](https://github.com/cyberjunky/python-garminconnect)（`garminconnect==0.3.20`），用于中国区登录、读取活动与健康数据，以及可选的动作组回写。 |
| 训记 | [xunji.py](xunji.py) 直接调用训记 Open API。标准动作名可查阅 [Foveluy/Xunji-movements](https://github.com/Foveluy/Xunji-movements)。本项目用[映射表](xunji_mapping.json)把中文名对应到 Garmin 的动作分类和名称。 |
| 训练配对与看板 | [health.py](tools/health.py) 按时间匹配训练，[sports.py](tools/sports.py) 生成看板。图表和肌群图使用 HTML、CSS、JavaScript 和 SVG，无需单独部署数据库或图表服务。 |

原始技术调研还列出了两个相关项目。想把长期数据存进 SQLite，可以参考 [tcgoetz/GarminDB](https://github.com/tcgoetz/GarminDB)。想用 InfluxDB 和 Grafana 搭建仪表盘，可以参考 [arpanghosh8453/garmin-grafana](https://github.com/arpanghosh8453/garmin-grafana)。本项目运行时不依赖这两者。

## 接入自己的账号

使用 Python 3.12、Garmin Connect 中国区账号和训记训练 Open API Key。以下命令在仓库根目录运行，适用于 macOS / Linux 的 Bash 或 Zsh。先从训记 App 申请训练读取权限。体重接口使用单独的 Key，可选。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python gq.py
```

按提示在本机输入 Garmin 邮箱、密码及可能需要的验证码。随后在当前终端设置训记密钥，输入时不会回显。

```sh
export XUNJI_KEY="$(python -c 'from getpass import getpass; print(getpass("训记训练 Key: "))')"
python tools/health.py refresh --daily
```

首次读取近 28 天记录，按天间隔至少 16 秒，通常需要约 8 分钟。之后复用缓存。双击生成的 **运动看板.html** 查看自己的数据。新开终端后重新激活虚拟环境并设置 Key。

| 想做什么 | 命令 |
|---|---|
| 查看本地最近 7 天的逐日报告 | `python tools/health.py report --daily` |
| 训练刚结束，重查最近两天的训记和 Garmin 数据 | `python tools/health.py refresh --force --daily` |
| 从缓存重新生成看板 | `python tools/sports.py` |
| 通过本机临时地址预览，Ctrl+C 关闭 | `python tools/sports.py --preview` |
| 从模拟数据重建演示 | `python demo.py` |
| 离线测试 | `python -m unittest discover -s tests` |

可选的训记体重查询使用 `XUNJI_BODY_KEY`，按训练 Key 的方式设置后再刷新即可。周目标在 `tools/sports.py` 的 `WEEKLY` 调整。

## 可选操作 · 补录 Garmin 动作组

**仅当你希望覆盖原活动的动作组时使用。** 日常刷新只读。将示例日期换成你的训练日，核对活动时间、动作、组数和重量。

```sh
python sync.py 2025-05-18
```

确认预览后再执行下面的命令，按提示重新输入日期。两次请求间至少等 16 秒。

```sh
python sync.py 2025-05-18 --write
```

工具只处理同日两端各一节、开始时间差不超过 30 分钟、手表仅有一组未知动作的情形。已有动作、映射不全或不支持的复杂组会阻止覆盖。动作映射有近似项，请先核对。每组时长按 45 秒估算。写入前保留原始组备份，写入后回读比对。没有自动回滚。

## 隐私与使用范围

- 本地缓存、备份和个人 HTML 含健康数据。不要上传它们、真实的 API 响应、登录令牌或运动轨迹。示例页面只用模拟数据。
- Garmin 通过社区库 [python-garminconnect](https://github.com/cyberjunky/python-garminconnect) 访问，可能因服务调整而失效。请仅使用自己的账号，遵守服务条款和接口限频。
- 这是独立社区项目，与 Garmin 和训记无官方隶属关系。看板用于训练复盘，不能判断伤病是否恢复。
