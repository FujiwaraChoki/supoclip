# Third-party notices

Fleece's own license (`LICENSE`) does not cover the parts below. They keep their own licenses.

## In this package

| Part | License |
|---|---|
| `fonts/*.ttf`: Anton, Archivo Black, Instrument Serif, Inter, Montserrat, Poppins, Rubik | SIL Open Font License 1.1; copyright lines and full text in `fonts/OFL.txt` |
| `models/yunet.onnx`: YuNet face detector, `face_detection_yunet_2023mar.onnx` from the OpenCV model zoo, unchanged | MIT, text below |

### YuNet

MIT License

Copyright (c) 2020 Shiqi Yu <shiqi.yu@gmail.com>

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## Installed with it from npm

css-tree (MIT), parse5 (MIT) and what they depend on: entities (BSD-2-Clause), mdn-data (CC0-1.0), source-map-js (BSD-3-Clause). Each has its license in its own package.

Optional: onnxruntime-node and onnxruntime-common, MIT License, Copyright (c) Microsoft Corporation. Their npm packages have no license file; the text and the notices of what is compiled into them are `LICENSE` and `ThirdPartyNotices.txt` in https://github.com/microsoft/onnxruntime. What they depend on is under MIT, BSD-3-Clause and ISC licenses, each in its own package.

## Used as separate programs, not included

FFmpeg and chrome-headless-shell, under their own licenses.
