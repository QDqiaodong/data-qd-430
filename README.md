# Spectrometer rescan controller

一台线阵光谱仪连续采集不同目标。控制器用暗场扣除探测器本底，提取固定波段的净计数，把信号不足的曝光交给复测台。每个目标可有多次曝光，每次独立判定。

## 离线运行

使用 Python 3.11 和标准库 `sqlite3`，本地文件系统需支持 SQLite WAL。没有第三方依赖。在仓库根目录执行以下命令。

```sh
python3.11 -m venv --without-pip .venv
.venv/bin/python -B -m unittest -v
.venv/bin/python -B demo.py
```

演示使用自制的八像素合成光谱，库在临时目录中。第一批同时拍 A、B，第二批采到 C 后采集进程在提交前退出。复测台重开后只能领走 A。

```text
line counts [40, 100]
previous snapshot []
waiting [1]
acquisition exit 27
reopened [1]
rescan Line(frame=1, target='A', dark=1, counts=40)
next None
```

## 采集契约

`spectra.Spectrograph(path, pixels=8, lo=2, hi=6, threshold=100)` 每个实例独占一条连接，用完调用 `close()`。同一库的仪器参数必须相同。每行恰有 `pixels` 个小端无符号 16 位数。像素编号从零起，积分区间含 `lo`、不含 `hi`。

* `set_dark(samples)` 写入一行暗场并返回编号。首次采集前必须有暗场。新暗场只影响以后的批次。
* `capture(exposures)` 接受一批 `(非空目标名, 行字节串)`。全批共用最新暗场。逐像素扣除暗场，负值按零计，累加波段内的计数。严格低于阈值的帧进入复测队列。返回按曝光顺序排列的 `Line` 列表。输入出错或中途退出时整批回滚。
* `line(frame)` 按从 1 起的帧号读取结果，未知帧抛出 `KeyError`。`waiting()` 列出待复测帧号。`with reader.snapshot():` 内这两项读取固定在进入时的视图，写入请使用其他连接。
* `dispatch()` 按帧号消耗最早待复测项并返回对应 `Line`，队列为空返回 `None`。多个控制器可以竞争，同一项仅领一次。领取即视为发出，设备实际执行与送达确认属于调用方。

原始曝光、暗场、净计数和领取记录都保存在同一 SQLite 文件库中。请为长期累计的原始数据预留空间。
