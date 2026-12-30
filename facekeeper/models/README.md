# YuNet 模型

- 随包分发的 `yunet.onnx` 是原版 [OpenCV Zoo YuNet 2023mar](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet)，与[模型作者发布的 ONNX 权重](https://github.com/ShiqiYu/YuNet.train/blob/3e238d4f3653cfcc0e17ec8f744146a845967a00/onnx/yunet_s_640_640.onnx) 字节一致。
- 文件大小 232589 字节，SHA-256 为 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`。启动检查、离线导入和重新下载使用相同校验值。
- 授权见 [MIT 许可](LICENSE-YuNet.txt)。仅执行人脸检测，不提取或保存身份特征。
- 辅助检测器来自 OpenCV 自带的 Haar 分类器。辅助框没有可比的置信度，单独命中时归入“待确认”。
- GitHub 默认发行包不附带 InsightFace SCRFD 权重。

## 可选 SCRFD-10G

[InsightFace 预训练权重](https://github.com/deepinsight/insightface/tree/master/model_zoo)仅限非商业研究，其他用途须另获授权。确认有权使用后，可在模型管理中下载或导入[官方发布包](https://github.com/deepinsight/insightface/releases/tag/model-zoo) `buffalo_l.zip` 或其中的 `det_10g.onnx`。校验逻辑和 SHA-256 见 [scrfd.py](../scrfd.py)。程序只读取其中的人脸检测模型，使用 ONNX Runtime 在本机运行，不使用身份识别模型。

启用 SCRFD 时，快速模式仅运行 SCRFD，其余模式用 YuNet 复核未达到确认阈值的画面。精细模式以 SCRFD 检查常规尺寸和旋转方向，另用 YuNet 检查更大尺寸和分块。极致模式在所有检测尺寸和分块上使用两者，耗时较长。任一方向明确检出即停止后续处理。
