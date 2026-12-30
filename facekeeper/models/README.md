# YuNet 模型

- 随包分发的 `yunet.onnx` 是原版 [OpenCV Zoo YuNet 2023mar](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet)，与[模型作者发布的 ONNX 权重](https://github.com/ShiqiYu/YuNet.train/blob/3e238d4f3653cfcc0e17ec8f744146a845967a00/onnx/yunet_s_640_640.onnx) 字节一致。
- 文件大小 232589 字节，SHA-256 为 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`。启动检查、离线导入和重新下载使用相同校验值。
- 授权见 [MIT 许可](LICENSE-YuNet.txt)。仅执行人脸检测，不提取或保存身份特征。
- 辅助检测器来自 OpenCV 自带的 Haar 分类器。辅助框没有可比的置信度，单独命中时归入“待确认”。
- 不随包附带 InsightFace SCRFD 权重。
