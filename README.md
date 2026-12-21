# HomeEventCut

Local-first event editing for home cameras. One verified daily video per camera, with recordings kept on your own device.

## 项目状态

当前处于设计阶段，尚无可运行版本。[Epic #1](https://github.com/youngbeom-shin/HomeEventCut/issues/1) 跟踪开发顺序与验收条件。首个交付目标是只读盘点和合成测试样本。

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
