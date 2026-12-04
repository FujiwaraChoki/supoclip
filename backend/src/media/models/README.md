# Bundled models

## face_detection_yunet_2023mar.onnx

YuNet face detector, loaded through `cv2.FaceDetectorYN` in
`src/media/face_detection.py`.

- Source: https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet
  (downloaded from
  https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx)
- SHA-256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- License: MIT, Copyright (c) 2020 Shiqi Yu (see `LICENSE-yunet`)

The model lives under `src/` so it ships in the Docker image (`COPY src/`) and
in the docker-compose bind mount (`./backend/src:/app/src`).

## human_segmentation_pphumanseg_2023mar.onnx

PP-HumanSeg person segmentation, loaded through `cv2.dnn.readNetFromONNX` in
`src/media/fx_analysis.py`. Dynamic edits use it for the person matte behind
"behind the head" text: it runs only inside those accents' windows (and on the
studio's base video when a draft has one), never on ordinary renders. Input
192x192 RGB normalised to [-1, 1]; output 1x2x192x192 softmax (channel 1 =
person).

- Source: https://github.com/opencv/opencv_zoo/tree/main/models/human_segmentation_pphumanseg
  (downloaded from
  https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/human_segmentation_pphumanseg/human_segmentation_pphumanseg_2023mar.onnx)
- SHA-256: `552d8a984054e59b5d773d24b9b12022b22046ceb2bbc4c9aaeaceb36a9ddf24`
- License: Apache-2.0, Copyright (c) 2021 PaddlePaddle Authors (see `LICENSE-pphumanseg`)

## framing_scene_v1.onnx

Spatial-aware EfficientNet-B0 multi-head scene & framing model, loaded through
`cv2.dnn.readNetFromONNX` in `src/media/framing_model.py`. Input `1x3x192x320`
ImageNet-normalized RGB; output `1x28` float32 vector containing scene logits
(6), framing decision logits (`face` / `cover` / `fit`), horizontal crop center
(`focus_x`), safe overlay Y centers (`safe_hook_y`, `safe_caption_y`), and a
16-bin vertical obstruction profile. Trained via teacher distillation (see
`ml/framing_model/`).

- SHA-256: `2f5e02d573a85fc8864cad60d19954734a17131729bcdc2782ba7636677f06ac`
- Held-out test split (21 unseen videos, 418 frames): 82.8% framing accuracy
  (0.808 macro-F1), 0.057 `focus_x` MAE, 0.021 `safe_hook_y` MAE, 0.027 `safe_caption_y` MAE.

## framing_detector_v1.onnx

Compact YOLO11n semantic region detector, loaded through
`cv2.dnn.readNetFromONNX` in `src/media/framing_model.py`. Input `1x3x320x512`
letterboxed RGB `[0, 1]`; output `1x10x3360` predicting 6 framing region classes
(`primary_subject`, `facecam`, `hud_element`, `burned_text`, `content_region`,
`visual_focus`). Trained via teacher distillation (see `ml/framing_model/`).

- SHA-256: `db46849af65bdca43638d920c357fee8d6ae3039ddf4226469b09e46993163b5`
- Held-out test split (21 unseen videos, 418 frames): `primary_subject` AP@50 = 0.872
  (recall 88.4%), `facecam` AP@50 = 0.735 (recall 72.9%).
