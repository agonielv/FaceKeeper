# 主要第三方组件

- [YuNet](https://github.com/ShiqiYu/YuNet.train) 2023mar 权重随包提供，MIT 许可见 facekeeper/models/LICENSE-YuNet.txt。
- [ONNX Runtime](https://github.com/microsoft/onnxruntime) 用于可选 SCRFD 推理，MIT 许可证随包提供。
- [OpenCV](https://opencv.org/license/) 和 Haar 级联用于检测，级联的许可说明随 XML 保留。Python、NumPy、Pillow、pillow-heif 和 opencv-python-headless 的许可文本见便携包 licenses。HEIF 解码使用 wheel 提供的 libheif 等动态库，相关源代码与构建说明见 [pillow-heif](https://github.com/bigcat88/pillow_heif) 和 [libheif](https://github.com/strukturag/libheif)。
- [InsightFace 预训练模型](https://github.com/deepinsight/insightface/tree/master/model_zoo) 仅限非商业研究，其他用途须另获许可。GitHub 默认发行包不含该权重，定制构建须遵守相应授权。由具有授权的使用者自行选择是否下载或导入官方 buffalo_l 中的 det_10g.onnx。
- [Microsoft Edge WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.2903.40) 提供窗口组件和加载器，许可与声明见 `_internal/facekeeper/window/LICENSE.txt` 和同目录的 `NOTICE.txt`。程序复用系统安装的 WebView2 运行时。
- NASA 测试图见 tests/fixtures/SOURCE.md，不进入程序包。
