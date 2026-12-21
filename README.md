# HomeEventCut

Local-first event editing for home cameras. One verified daily video per camera, with recordings kept on your own device.

## 项目状态

已提供只读盘点原型（Python 3.9+，仅需标准库）。[Epic #1](https://github.com/youngbeom-shin/HomeEventCut/issues/1) 跟踪开发顺序与验收条件。其余剪辑功能仍在设计中。

## 计划中的流程

1. 本地导入、按摄像头和录制日期归档，识别重复和缺口。
2. 在本地检测人物，跨文件整理事件时间线。
3. 按录制顺序生成每日 MP4，验证后发布，支持迟到素材插入。
4. 提供本地回看索引、可选字幕和容量管理。原片清理默认关闭，独立授权。

## 隐私与贡献

- 保持代码仓库与媒体目录物理分离。不要把仓库建在录像目录内。
- 请勿向 Git、Issues、PR 或 CI 上传真实录像、截图、音频、字幕、识别结果、摄像头标识、本机路径或运行日志。
- 复现问题请使用合成样本和虚构配置。提交前检查暂存内容，忽略规则无法阻止所有敏感文件进入版本库。
- 每次变更聚焦一个子议题，在 PR 中引用对应议题，说明验证方式及数据安全影响。

## 只读盘点

在仓库根目录运行，以下路径均为虚构示例。仅 --archive 必填，各目录必须彼此独立。

```sh
python3 -B inventory.py --archive /example/archive --inbox /example/inbox \
  --published /example/published --receipts /example/receipts
python3 -B -m unittest discover -s tests -v
```

- 原片和导入口按第一层子目录区分摄像头，文件名以 YYYYMMDDhhmmss_YYYYMMDDhhmmss.mp4 结束。忽略隐藏项和符号链接。时间按摄像头当地墙上时钟计算，单个文件最长支持 24 小时。
- 标准输出为本地 JSON。totals 按根目录统计逻辑字节，days 仅列观察到的日期。coverage 和 gaps 是从当天零时起算的秒数区间，含起点不含终点。跨日文件只在开始日计数和统计字节。导入口和归档共同参与覆盖统计。
- issues 中 duplicate_interval 仅指同摄像头起止时间相同。missing_source 表示归档扫描未发现回执目标，不能证明删除。不要据此清理文件。
- 可选的成片目录使用 摄像头/…/YYYY-MM-DD.mp4 和同名 .inputs.txt、.manifest.txt。仅比较片段列表、数量和成片字节数。可选的 JSON 回执使用 published_targets 绝对路径列表及 seal.raw 对应的设备号、inode、字节数和纳秒修改时间。
- 此命令只读文件名、文件属性和清单，不解码视频，不验证画质，也不执行归档、剪辑或删除。报告含本地相对文件名，请勿上传。测试在临时目录使用虚构文件，安装 FFmpeg 后还会生成短测试视频。

### 区分成片、暂存文件和待合并短片

使用可重复的参数指定摄像头下的待合并子目录名，例如 `--pending-dir pending --pending-dir backlog`。
`output_types` 将成片目录内的 MP4 分为 daily、pending、temporary 和 other，分别统计文件数与逻辑字节。
隐藏的 `.tmp.mp4` 暂存文件也单独统计，不计入日成片。待合并短片按文件名中的录制开始日统计，
缺少有效开始时间的短片只计入总数。分类不代表成片已验收或短片一定需要再次合并。
