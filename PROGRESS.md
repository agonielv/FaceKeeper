# 留颜 · 迭代记录

## v0.1.0 首版

- [x] 内置 YuNet，校验后可导入 SCRFD-10G。按 EXIF 校正、旋转、多尺度、分块复检。优先将不确定结果交给人。
- [x] SQLite 持久化任务、缓存、异常、恢复记录。扫描只读。人工审核、CSV、暂停、停止和继续。
- [x] 移动、复制、昵称编号、预览、校验、防覆盖及批量撤销。跨盘时先校验完整副本。
- [x] Windows 免安装构建脚本及 GitHub Actions 发版流程。中文界面、深浅主题和本地设置。

### 验证记录

- Linux CPU 上使用官方授权范围内的研究样本运行检测实验。配置 SCRFD_TEST_MODEL 后 39 项测试通过。包含七种格式、真实旋转人像、小脸、无脸、损坏图、异常磁盘、重名保护和撤销。
- 通过本地 Chromium 实测新建任务、预览检测框、移动后恢复、按文件夹编号后恢复、保存设置及深色模式。十万条索引和中断续扫做过试验，未跑完十万张照片的全量推理。
- GitHub Windows 构建机已完成初版测试、PyInstaller 打包与 EXE 自检。每个标签的实际结果以 Actions 和 Releases 为准。CI 只用随包 YuNet 做人像推理，不分发或自动下载 SCRFD 权重。

### 接续工作

- 在真实 Windows 用户桌面验证文件选择器、Edge 窗口、长路径、移动硬盘与 OpenCL 设备。当前没有 CUDA 版，未提供内存和显存硬限制。
- 在获得授权的代表性写真样本上对比模型与阈值，重点检查遮挡、侧脸和极小人脸。当前小样本结果见 README。
- 整理后历史任务保留扫描时的路径。当前建议重扫，新版本可增加路径关联和单张撤销。

## 已发布 v0.1.0

[Windows 构建和发行](https://github.com/agonielv/FaceKeeper/actions/runs/52789699335) 的 package、publish 均成功。已从 [GitHub Releases](https://github.com/agonielv/FaceKeeper/releases/tag/v0.1.0) 回下载 zip 和校验文件。SHA-256 与附件一致，全部条目的 ZIP 完整性检查通过。压缩包 78,690,356 字节，解压文件合计 210,655,618 字节。已核对 EXE、YuNet、ONNX Runtime 和前端资源。

发布后保留了本地浏览器回归脚本。在已安装开发依赖和系统 Chromium 或 Windows Edge 的环境中，执行 `python -m pip install playwright`、`python tools/check_ui.py`。使用临时目录中的 NASA 公开图片和纯色对照图，自动核对扫描、预览、移动、编号、恢复、主题和退出。Linux Chromium 已运行通过，不需要在用户版安装 Playwright。

## v0.1.1 启动修复

旧版在启动地址丢失片段或模型状态请求异常时会只剩静态框架。已使用旧包脚本重现两种情况，用户设备的具体触发条件未知。改用随机会话路径和随页面发送的脚本，先显示导航与工作台，独立加载设置、任务及模型状态。将显卡探测移到检测线程，启动错误保留重试入口。

Windows 发布检查新增解压成品包、以测试模式启动 EXE、用无头 Edge 验证首页及交互。覆盖模型状态接口异常时的菜单、正常扫描与文件恢复。
