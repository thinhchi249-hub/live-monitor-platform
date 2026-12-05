# 直播监控平台

**标签：大冰的小屋**

同刻直播录制台支持抖音、快手的浏览器标签页录像。按场次保留画面、声音、弹幕和网页可读的直播指标，并按互动数据导出最多三段 MP4 高光。

## 构建和打开

需要 macOS 13 或以上、位于「应用程序」目录的 Google Chrome，以及 Apple 命令行开发工具。自动切片需要带 libx264 和 AAC 编码支持的 FFmpeg。可以安装到 `~/Library/Application Support/同刻直播录制/编码器/ffmpeg`，也可以在提供 FFmpeg 的 PATH 下从终端启动应用。

在仓库根目录运行：

```sh
./recorder/build.sh
open "$HOME/Applications/同刻直播录制.app"
```

也可将应用输出路径传给构建脚本，例如 `./recorder/build.sh ./build/同刻直播录制.app`。

## 操作

1. 粘贴直播间链接并连接。确认有画面和声音。
2. 点「开始录制」，选择对应 Chrome 标签页并勾选同时分享标签页音频。
3. 点「停止并保存」。在「录制记录」打开对应场次或高光文件夹。

录像、弹幕和数据保存在本机「影片 / 同刻直播录制」。弹幕和数据中的 `video_ms` 从开录起计。网页未显示的指标留空。高光按互动变化选段，保留原画面和声音。

要在支持 Agent Skills 的工具里调用，将项目文件夹放入该工具的 skills 目录，使用 `live-monitor-platform`。
