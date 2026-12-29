"""Where a source's burned-in captions are, moment by moment, and the filter that paints them out.

``track_caption_boxes`` runs a text detector over the caption rows of the whole clip and returns timed boxes
around the lines themselves. ``paint_filter`` fills those boxes from the picture around them: a blur that leaves
the text's own pixels out (each pixel is weighted by whether it is picture), so neither the letters nor the
streaks of an edge interpolation are left, and the patch ends in a soft edge.
"""

from __future__ import annotations

import hashlib
import os
import queue
import selectors
import subprocess
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..context_pool import ContextPool
from ..edit_fx.env import fleece_job
from .common import logger

TEXT_MODEL_PATH = Path(__file__).parent / "models" / "text_detection_ppocrv3_2023may.onnx"

TRACK_FPS = 6
TRACK_WIDTH = 736               # a multiple of 32, as the detector needs; small subtitles still read
TRACK_REACH = 0.07              # of the frame height, looked at above and below the rows that were read
MIN_LINE_HEIGHT = 0.012         # of the frame height; smaller text is a watermark or picture detail
LINE_HEIGHT_SPREAD = 2.0        # a caption's lines are within this factor of the clip's usual line height
FRAMES_REMEMBERED = 2048        # what was found in them, not the frames
MAX_TILT = 0.12                 # rise over run of a line that still counts as level
RUN_GAP_SECONDS = 0.7           # a line missed for this long between two sightings is still there
RUN_SAME_EXTENT = 0.35          # share of its width a line may change by and stay the same painted box
EDGE_SECONDS = 1 / TRACK_FPS + 0.04     # a line is up for at most this long before and after it was sampled
PAD_X, PAD_Y = 0.7, 0.35        # of the line height, painted around a line (outline, shadow, a missed letter)

FILL_WIDTH = 480                # the fill is computed at this frame width: it is a blur
FILL_SIGMA = 0.8                # of the line height
FILL_REACH = 2.5                # sigmas of picture around the boxes the fill is made from
EDGE_SIGMA = 0.14               # of the line height: the patch's soft edge, inside its padding
PLATE_FLAT = 12.0               # grey levels: the rows of a column of a plate look the same ...
PLATE_SAME = 16.0               # ... and so do its columns, from one end to the other
PLATE_WIDER = 0.05              # of the frame width: a plate reaches this much past its words, or they stand on none
PLATE_TALLEST = 2.2             # of the box around the words
CARD_FLAT = 0.45                # of what is behind the words has the colour of their card: the rest is letters
CARD_APART = 40.0               # grey levels between a card and the picture beside it
CARD_LIKE = 24.0                # ... and between the cards of two captions
CARD_SHARE = 0.5                # of the moments captions were read at show one on such a card: at the others it was the table that was read
CARD_LEAST = 0.25               # of a box: less of that colour, and it is no card
CARD_LOOKS = 24
PLATE_ROOM = 0.006              # of the frame width: the cap at its end

Rect = Tuple[float, float, float, float]    # (x0, y0, x1, y1), 0-1 fractions of the source frame


@dataclass(frozen=True)
class PaintBox:
    """One box to paint, 0-1 fractions of the frame, from ``start`` to ``end`` (clip seconds)."""

    start: float
    end: float
    x0: float
    y0: float
    x1: float
    y1: float
    line: float         # height of one line of its text
    whole: bool = False     # a plate, not only words

    @property
    def rect(self) -> Rect:
        return self.x0, self.y0, self.x1, self.y1


_local = threading.local()
_compile_lock = threading.Lock()
_ov_core: Any = None
_model_semaphores: Dict[tuple[int, int], tuple[Any, Optional[threading.Semaphore]]] = {}
_MEAN_BGR = (122.67891434, 116.66876762, 104.00698793)
_INPUT_LUT = np.stack(
    [(np.arange(256, dtype=np.float32) - np.float32(m)) * np.float32(1.0 / 255.0) for m in _MEAN_BGR],
    axis=-1,
).reshape(256, 1, 3)
# Whole frames and the near-full-height band for captions that follow speakers,
# at either export resolution. Only compile these common shapes on the 32-pixel grid.
_CPU_SHAPES = {(TRACK_WIDTH, h) for h in (416, 1280, 1312)}


def _detector(net: Any) -> Any:
    model = cv2.dnn.TextDetectionModel_DB(net)
    model.setBinaryThreshold(0.3)
    model.setPolygonThreshold(0.5)
    model.setMaxCandidates(200)
    model.setUnclipRatio(1.6)
    return model


def _text_model(width: int, height: int) -> Any:
    """This thread's detector for one strip size (a ``cv2.dnn`` net is not thread-safe)."""
    if getattr(_local, "key", None) != (width, height):
        model = _detector(cv2.dnn.readNet(str(TEXT_MODEL_PATH)))
        model.setInputParams(1 / 255.0, (width, height), _MEAN_BGR)
        _local.key, _local.model = (width, height), model
    return _local.model


def _nearest_subkernels(weight: np.ndarray, scale: int) -> Dict[tuple[int, int], tuple[np.ndarray, list[int], list[int]]]:
    """Exact low-resolution sub-kernels for a pad-1 3x3 convolution over ``scale``x nearest-floor upsampling."""
    rows = [
        (0, (weight[:, :, 0, :], weight[:, :, 1, :] + weight[:, :, 2, :]), 1, 0),
        (2, (weight[:, :, 0, :] + weight[:, :, 1, :], weight[:, :, 2, :]), 0, 1),
    ]
    cols = [
        (0, lambda a: (a[..., 0], a[..., 1] + a[..., 2]), 1, 0),
        (2, lambda a: (a[..., 0] + a[..., 1], a[..., 2]), 0, 1),
    ]
    if scale > 2:
        rows.append((1, (weight[:, :, 0, :] + weight[:, :, 1, :] + weight[:, :, 2, :],), 0, 0))
        cols.append((1, lambda a: (a[..., 0] + a[..., 1] + a[..., 2],), 0, 0))
    sub: Dict[tuple[int, int], tuple[np.ndarray, list[int], list[int]]] = {}
    for ry, rparts, pb_y, pe_y in rows:
        for cx, cf, pb_x, pe_x in cols:
            kern = np.stack([np.stack(cf(rp), axis=-1) for rp in rparts], axis=-2).astype(np.float32)
            sub[(ry, cx)] = (np.ascontiguousarray(kern), [pb_y, pb_x], [pe_y, pe_x])
    return sub


def _conv3x3_of_nearest(ops: Any, x_out: Any, weight: np.ndarray, scale: int, sw_in: Any = None) -> Any:
    """Replace ``Conv3x3(Nearest(x, scale), weight, pad=1)`` with exact low-res convolutions + ``DepthToSpace``."""
    sub = _nearest_subkernels(weight, scale)
    computed = {}
    for key, (kern, pb, pe) in sub.items():
        w_node = _contract_kernel(ops, kern, sw_in) if sw_in is not None else ops.constant(kern)
        computed[key] = ops.convolution(x_out, w_node, [1, 1], pb, pe, [1, 1])
    blocks = [
        computed[(0 if dy == 0 else (2 if dy == scale - 1 else 1), 0 if dx == 0 else (2 if dx == scale - 1 else 1))]
        for dy in range(scale) for dx in range(scale)
    ]
    return ops.depth_to_space(ops.concat(blocks, 1), "blocks_first", scale)


def _contract_kernel(ops: Any, w_out: np.ndarray, sw_in: Any) -> Any:
    """Contract static ``[Cout, Cmid, kh, kw]`` with dynamic ``[Cmid, Cin]`` into ``[Cout, Cin, kh, kw]``."""
    cout, cmid, kh, kw = w_out.shape
    cin = int(sw_in.get_output_partial_shape(0)[1].get_length())
    w2d = np.ascontiguousarray(w_out.transpose(0, 2, 3, 1).reshape(cout * kh * kw, cmid))
    mm = ops.matmul(ops.constant(w2d), sw_in, False, False)
    return ops.transpose(
        ops.reshape(mm, ops.constant(np.array([cout, kh, kw, cin], dtype=np.int64)), False),
        ops.constant(np.array([0, 3, 1, 2], dtype=np.int64)),
    )


def _is_nearest_floor(op: Any, scale: int) -> bool:
    if op.get_type_name() != "Interpolate":
        return False
    attrs = op.get_attributes()
    if (attrs.get("mode") != "nearest" or attrs.get("nearest_mode") != "floor"
            or attrs.get("coordinate_transformation_mode") != "asymmetric"
            or attrs.get("pads_begin") != [0, 0, 0, 0] or attrs.get("pads_end") != [0, 0, 0, 0]):
        return False
    in_s = list(op.input_value(0).get_shape())
    out_s = list(op.output(0).get_shape())
    return len(in_s) == 4 and in_s[:2] == out_s[:2] and out_s[2] == in_s[2] * scale and out_s[3] == in_s[3] * scale


def _is_std_conv(op: Any, k: int, pad: int) -> bool:
    if op.get_type_name() != "Convolution" or op.input_value(1).get_node().get_type_name() != "Constant":
        return False
    attrs = op.get_attributes()
    w_shape = list(op.input_value(1).get_shape())
    return (attrs.get("strides") == [1, 1] and attrs.get("dilations") == [1, 1]
            and attrs.get("pads_begin") == [pad, pad] and attrs.get("pads_end") == [pad, pad]
            and len(w_shape) == 4 and w_shape[2:] == [k, k])


def _consumers(op: Any) -> set[Any]:
    return {ti.get_node() for ti in op.output(0).get_target_inputs()}


def _input_nodes(op: Any) -> set[Any]:
    return {inp.get_source_output().get_node() for inp in op.inputs()}


def _reaches_only_result(op: Any) -> bool:
    """True when ``op`` feeds only shape-squeezing ops directly into the single model Result."""
    cur = op
    for _ in range(4):
        outs = _consumers(cur)
        if len(outs) != 1:
            return False
        nxt = next(iter(outs))
        if nxt.get_type_name() == "Result":
            return True
        if nxt.get_type_name() not in ("Squeeze", "Reshape"):
            return False
        cur = nxt
    return False


def _optimize_ppocr_model(ov: Any, net: Any, width: int, height: int) -> tuple[Any, bool]:
    """Apply exact FP32 algebraic rewrites to PP-OCRv3's FPN neck, DB head, and final 2x upsample.

    Returns ``(model, optimized)``. Leaves the network untouched if any expected layer, shape,
    wiring, or attribute differs (e.g. after a model or OpenVINO update).
    """
    if width % 32 or height % 32:
        return net, False
    ops = ov.opset13
    by_name = {op.get_friendly_name(): op for op in net.get_ops()}
    needed = (
        "p2o.Conv.53", "p2o.GlobalAveragePool.4", "p2o.HardSigmoid.2", "p2o.Mul.4", "p2o.Add.36",
        "p2o.Resize.1", "p2o.Add.46", "p2o.Conv.65",
        "p2o.Conv.56", "p2o.GlobalAveragePool.6", "p2o.HardSigmoid.3", "p2o.Mul.6", "p2o.Add.42",
        "p2o.Resize.2", "p2o.Add.48", "p2o.Conv.68",
        "p2o.Concat.0", "p2o.Conv.71", "p2o.ConvTranspose.2", "p2o.Add.76", "p2o.Sigmoid.0",
    )
    if not all(name in by_name for name in needed):
        return net, False

    conv53, gap4, hsig2, mul4, add36, resize1, add46, conv65 = (by_name[n] for n in needed[:8])
    conv56, gap6, hsig3, mul6, add42, resize2, add48, conv68 = (by_name[n] for n in needed[8:16])
    concat0, conv71, ct2, add76, sig0 = (by_name[n] for n in needed[16:])

    # Validate every assumption so a different model file safely keeps the untouched graph.
    if len(concat0.inputs()) != 4 or concat0.get_type_name() != "Concat" or concat0.get_attributes().get("axis") != 1:
        return net, False
    r3, r4, r5 = (concat0.input_value(i).get_node() for i in range(3))
    ct2_attrs = ct2.get_attributes()
    if not (
        _is_std_conv(conv53, 1, 0) and list(conv53.input_value(1).get_shape()) == [96, 24, 1, 1]
        and _is_std_conv(conv56, 1, 0) and list(conv56.input_value(1).get_shape()) == [96, 16, 1, 1]
        and _is_std_conv(conv65, 3, 1) and list(conv65.input_value(1).get_shape()) == [24, 96, 3, 3]
        and _is_std_conv(conv68, 3, 1) and list(conv68.input_value(1).get_shape()) == [24, 96, 3, 3]
        and _is_std_conv(conv71, 3, 1) and list(conv71.input_value(1).get_shape()) == [24, 96, 3, 3]
        and list(hsig2.output(0).get_shape()) == [1, 96, 1, 1]
        and list(hsig3.output(0).get_shape()) == [1, 96, 1, 1]
        and mul4.get_type_name() == "Multiply" and _input_nodes(mul4) == {conv53, hsig2}
        and add36.get_type_name() == "Add" and _input_nodes(add36) == {conv53, mul4}
        and add46.get_type_name() == "Add" and _input_nodes(add46) == {add36, resize1}
        and _consumers(conv53) <= {gap4, mul4, add36} | {op for op in _consumers(conv53) if op.get_type_name() == "ShapeOf"}
        and _consumers(add46) == {conv65, resize2}
        and conv65.input_value(0).get_node() == add46 and resize2.input_value(0).get_node() == add46
        and mul6.get_type_name() == "Multiply" and _input_nodes(mul6) == {conv56, hsig3}
        and add42.get_type_name() == "Add" and _input_nodes(add42) == {conv56, mul6}
        and add48.get_type_name() == "Add" and _input_nodes(add48) == {add42, resize2}
        and _consumers(conv56) <= {gap6, mul6, add42} | {op for op in _consumers(conv56) if op.get_type_name() == "ShapeOf"}
        and _consumers(add48) == {conv68} and conv68.input_value(0).get_node() == add48
        and _is_nearest_floor(resize1, 2) and _is_nearest_floor(resize2, 2)
        and _is_nearest_floor(r3, 8) and _is_nearest_floor(r4, 4) and _is_nearest_floor(r5, 2)
        and all(list(concat0.input_value(i).get_shape())[1] == 24 for i in range(4))
        and conv71.input_value(0).get_node() == concat0
        and ct2.get_type_name() == "ConvolutionBackpropData"
        and ct2.input_value(1).get_node().get_type_name() == "Constant"
        and list(ct2.input_value(1).get_shape()) == [24, 1, 2, 2]
        and ct2_attrs.get("strides") == [2, 2] and ct2_attrs.get("dilations") == [1, 1]
        and ct2_attrs.get("pads_begin") == [0, 0] and ct2_attrs.get("pads_end") == [0, 0]
        and ct2_attrs.get("output_padding") == [0, 0]
        and add76.get_type_name() == "Add" and add76.input_value(0).get_node() == ct2
        and add76.input_value(1).get_node().get_type_name() == "Constant"
        and sig0.get_type_name() == "Sigmoid" and sig0.input_value(0).get_node() == add76
        and _reaches_only_result(sig0)
    ):
        return net, False

    axes_hw = ops.constant(np.array([2, 3], dtype=np.int64))
    one = ops.constant(np.float32(1.0))

    # FPN level 2 (1/8 res): defer 24->96 expansion and 2x upsample into Conv65 and level 1.
    x24 = conv53.input_value(0)
    w53 = conv53.input_value(1).get_node().get_data()
    w65 = conv65.input_value(1).get_node().get_data()
    p2 = resize1.input_value(0)
    gap96_2 = ops.convolution(
        ops.reduce_mean(x24, axes_hw, keep_dims=True),
        ops.constant(np.ascontiguousarray(w53)), [1, 1], [0, 0], [0, 0], [1, 1],
    )
    for ti in list(gap4.output(0).get_target_inputs()):
        ti.replace_source_output(gap96_2.output(0))
    s96_2 = ops.add(ops.reshape(hsig2.output(0), ops.constant(np.array([96, 1], dtype=np.int64)), False), one)
    sw53 = ops.multiply(s96_2, ops.constant(np.ascontiguousarray(w53[:, :, 0, 0])))
    out65 = ops.add(
        ops.convolution(x24, _contract_kernel(ops, w65, sw53), [1, 1], [1, 1], [1, 1], [1, 1]),
        _conv3x3_of_nearest(ops, p2, w65, 2),
    )
    for ti in list(conv65.output(0).get_target_inputs()):
        ti.replace_source_output(out65.output(0))

    # FPN level 1 (1/4 res): fold 16->96 expansion into Conv68 and keep P2/X24 at low resolution.
    x16 = conv56.input_value(0)
    w56 = conv56.input_value(1).get_node().get_data()
    w68 = conv68.input_value(1).get_node().get_data()
    gap96_1 = ops.convolution(
        ops.reduce_mean(x16, axes_hw, keep_dims=True),
        ops.constant(np.ascontiguousarray(w56)), [1, 1], [0, 0], [0, 0], [1, 1],
    )
    for ti in list(gap6.output(0).get_target_inputs()):
        ti.replace_source_output(gap96_1.output(0))
    s96_1 = ops.add(ops.reshape(hsig3.output(0), ops.constant(np.array([96, 1], dtype=np.int64)), False), one)
    sw56 = ops.multiply(s96_1, ops.constant(np.ascontiguousarray(w56[:, :, 0, 0])))
    out68 = ops.add(
        ops.add(
            ops.convolution(x16, _contract_kernel(ops, w68, sw56), [1, 1], [1, 1], [1, 1], [1, 1]),
            _conv3x3_of_nearest(ops, x24, w68, 2, sw_in=sw53),
        ),
        _conv3x3_of_nearest(ops, p2, w68, 4),
    )
    for ti in list(conv68.output(0).get_target_inputs()):
        ti.replace_source_output(out68.output(0))

    # DB head: split Conv71 across the four concatenated pyramid branches before nearest upsampling.
    w71 = conv71.input_value(1).get_node().get_data()
    sum71 = ops.add(
        ops.add(
            ops.convolution(concat0.input_value(3), ops.constant(np.ascontiguousarray(w71[:, 72:96])), [1, 1], [1, 1], [1, 1], [1, 1]),
            _conv3x3_of_nearest(ops, r5.input_value(0), w71[:, 48:72], 2),
        ),
        ops.add(
            _conv3x3_of_nearest(ops, r4.input_value(0), w71[:, 24:48], 4),
            _conv3x3_of_nearest(ops, r3.input_value(0), w71[:, 0:24], 8),
        ),
    )
    for ti in list(conv71.output(0).get_target_inputs()):
        ti.replace_source_output(sum71.output(0))

    # Replace stride-2 2x2 ConvTranspose (24->1) with an exact 1x1 conv (24->4) + NHWC unpack.
    w_ct2 = ct2.input_value(1).get_node().get_data()
    b_ct2 = add76.input_value(1).get_node().get_data()
    w_1x1 = np.ascontiguousarray(np.transpose(w_ct2, (2, 3, 1, 0)).reshape(4, 24, 1, 1))
    b_1x1 = np.broadcast_to(b_ct2.reshape(-1)[0], (1, 4, 1, 1)).astype(np.float32).copy()
    sig_out = ops.sigmoid(ops.add(
        ops.convolution(ct2.input_value(0), ops.constant(w_1x1), [1, 1], [0, 0], [0, 0], [1, 1]),
        ops.constant(b_1x1),
    ))
    model = ov.Model([sig_out], net.get_parameters(), "ppocr_fast")
    ppp = ov.preprocess.PrePostProcessor(model)
    ppp.input().tensor().set_element_type(ov.Type.f32).set_layout(ov.Layout("NHWC")).set_shape([1, height, width, 3])
    ppp.input().model().set_layout(ov.Layout("NCHW"))
    ppp.output().model().set_layout(ov.Layout("NCHW"))
    ppp.output().tensor().set_layout(ov.Layout("NHWC"))
    return ppp.build(), True


@cache
def _cpu_model(size: tuple[int, int]) -> Any:
    """Compile one fixed shape of the shipped model, shared across clips in the worker."""
    global _ov_core
    os.environ["OPENVINO_TELEMETRY_OPTOUT"] = "1"
    try:
        import openvino as ov
    except ImportError as exc:
        if not isinstance(exc, ModuleNotFoundError) or exc.name != "openvino":
            logger.warning("text_runtime_import_failed error=%s", type(exc).__name__)
        return None
    try:
        # OpenVINO initializes its NumPy type table lazily. Do that under the compile
        # lock before concurrent first requests can wait on each other in to_dtype().
        ov.Type.f32.to_dtype()
        if _ov_core is None:
            _ov_core = ov.Core()
        width, height = size
        # The worker already distributes pictures among threads. Reduced precision can move the boxes.
        config = {"INFERENCE_PRECISION_HINT": "f32", "ENABLE_CPU_PINNING": False,
                  "INFERENCE_NUM_THREADS": 3, "NUM_STREAMS": "3"}
        net = _ov_core.read_model(str(TEXT_MODEL_PATH))
        net.reshape([1, 3, height, width])
        optimized = False
        try:
            net, optimized = _optimize_ppocr_model(ov, net, width, height)
        except Exception as exc:
            logger.warning("text_graph_opt_fallback error=%s", type(exc).__name__)
            net = _ov_core.read_model(str(TEXT_MODEL_PATH))
            net.reshape([1, 3, height, width])
        try:
            return _ov_core.compile_model(net, "CPU", config)
        except Exception as exc:
            if not optimized:
                raise
            logger.warning("text_graph_opt_fallback error=%s", type(exc).__name__)
            plain = _ov_core.read_model(str(TEXT_MODEL_PATH))
            plain.reshape([1, 3, height, width])
            return _ov_core.compile_model(plain, "CPU", config)
    except Exception as exc:  # OpenCV still reads the same file on unsupported CPUs
        logger.warning("text_compile_failed error=%s", type(exc).__name__)
        return None


def _stream_semaphore(size: tuple[int, int], model: Any) -> Optional[threading.Semaphore]:
    """Bound concurrent ``infer()`` calls to OpenVINO's active stream count to prevent TBB spin-waiting."""
    cached = _model_semaphores.get(size)
    if cached is not None and cached[0] is model:
        return cached[1]
    get_prop = getattr(model, "get_property", None)
    sem: Optional[threading.Semaphore] = None
    if callable(get_prop):
        try:
            streams = int(get_prop("NUM_STREAMS"))
            if streams > 0:
                sem = threading.Semaphore(streams)
        except Exception:
            sem = None
    _model_semaphores[size] = (model, sem)
    return sem


def _cpu_text(frame: np.ndarray, size: tuple[int, int]) -> Any:
    """Use OpenCV for both the input and the boxes. Run the network itself on the CPU in full precision."""
    cache_map: Optional[Dict[tuple[int, int], Any]] = getattr(_local, "cpu_cache", None)
    if cache_map is None:
        cache_map = {}
        _local.cpu_cache = cache_map
    try:
        if size not in cache_map:
            _local.cpu = None
            with _compile_lock:
                model = _cpu_model(size)
                sem = _stream_semaphore(size, model) if model is not None else None
            if model is None:
                cache_map[size] = None
                return None
            # TextDetectionModel_DB takes a network. Feed it the already computed probability map,
            # collapsing the two singleton axes of its input (1 x 1 x H x W) back to H x W.
            identity = cv2.dnn.Net()
            identity.addLayerToPrev("map", "Flatten", cv2.CV_32F, {"axis": 0, "end_axis": 2})
            detector = _detector(identity)
            detector.setInputParams(1.0, size)
            request = model.create_infer_request()
            width, height = size
            in_buf = out_buf = scores_buf = None
            nhwc_in = packed_out = False
            if hasattr(request, "get_input_tensor") and hasattr(request, "get_output_tensor"):
                in_tensor = request.get_input_tensor()
                out_tensor = request.get_output_tensor()
                in_buf = in_tensor.data
                out_buf = out_tensor.data
                nhwc_in = tuple(in_tensor.shape) == (1, height, width, 3)
                packed_out = tuple(out_tensor.shape) == (1, height // 2, width // 2, 4)
                if packed_out:
                    scores_buf = np.empty((height, width), dtype=np.float32)
            cache_map[size] = (request, detector, sem, in_buf, out_buf, nhwc_in, packed_out, scores_buf)
        entry = cache_map[size]
        _local.cpu = entry
        if entry is None:
            return None
        request, detector, sem, in_buf, out_buf, nhwc_in, packed_out, scores_buf = entry
        if nhwc_in and in_buf is not None:
            if frame.dtype == np.uint8:
                cv2.LUT(frame, _INPUT_LUT, in_buf[0])
            else:
                np.subtract(frame, _MEAN_BGR, out=in_buf[0], dtype=np.float32)
                in_buf[0] *= np.float32(1.0 / 255.0)
            if sem is not None:
                with sem:
                    request.infer()
            else:
                request.infer()
            if packed_out:
                view = out_buf[0]
                if float(view.max()) <= 0.3:
                    return []
                scores_buf[0::2, 0::2] = view[:, :, 0]
                scores_buf[0::2, 1::2] = view[:, :, 1]
                scores_buf[1::2, 0::2] = view[:, :, 2]
                scores_buf[1::2, 1::2] = view[:, :, 3]
                scores = scores_buf
            else:
                scores = out_buf
                if float(scores.max()) <= 0.3:
                    return []
        else:
            blob = cv2.dnn.blobFromImage(frame, 1 / 255.0, size, _MEAN_BGR)
            if sem is not None:
                with sem:
                    scores = request.infer(blob, share_inputs=True, share_outputs=True)[0]
            else:
                scores = request.infer(blob, share_inputs=True, share_outputs=True)[0]
        return detector.detect(scores)[0]
    except Exception as exc:
        _local.cpu = None
        cache_map[size] = None
        logger.warning("text_inference_failed error=%s", type(exc).__name__)
        return None


def detect_text(strip: np.ndarray) -> List[Rect]:
    """Level lines of text in a BGR picture, as fractions of it."""
    height, width = strip.shape[:2]
    size = (width, height)
    quads = _cpu_text(strip, size) if size in _CPU_SHAPES and fleece_job() else None
    if quads is None:
        quads, _scores = _text_model(width, height).detect(strip)
    found: List[Rect] = []
    for quad in quads:
        points = np.asarray(quad, dtype=np.float64).reshape(4, 2)
        edges = np.roll(points, -1, axis=0) - points
        run, rise = max(edges, key=lambda edge: float(np.hypot(*edge)))
        if abs(rise) > MAX_TILT * abs(run):
            continue
        x0, y0 = points.min(axis=0)
        x1, y1 = points.max(axis=0)
        found.append((max(0.0, x0 / width), max(0.0, y0 / height), min(1.0, x1 / width), min(1.0, y1 / height)))
    return found


_found_lock = threading.Lock()
_found: "OrderedDict[tuple, Tuple[Rect, ...]]" = OrderedDict()


def detect_text_in_frame(frame: np.ndarray) -> List[Rect]:
    """``detect_text`` on a whole BGR frame of any size. Remembered by its pixels: the framing asks about the same frames again and again."""
    height, width = frame.shape[:2]
    key = (fleece_job(), height, width, hashlib.blake2b(np.ascontiguousarray(frame), digest_size=16).digest())
    with _found_lock:
        if key in _found:
            _found.move_to_end(key)
            return list(_found[key])
    tall = max(32, int(round(height * TRACK_WIDTH / width / 32)) * 32)
    found = detect_text(cv2.resize(frame, (TRACK_WIDTH, tall), interpolation=cv2.INTER_AREA))
    with _found_lock:
        _found[key] = tuple(found)
        while len(_found) > FRAMES_REMEMBERED:
            _found.popitem(last=False)
    return found


def join_pieces(rects: Sequence[Rect], aspect: float) -> List[Rect]:
    """Pieces of one line (the detector splits at wide spaces and colour changes) as one box.

    ``aspect`` is the frame's width over its height."""
    lines: List[Rect] = []
    for rect in sorted(rects):
        for index, line in enumerate(lines):
            tall = max(rect[3] - rect[1], line[3] - line[1])
            level = min(rect[3], line[3]) - max(rect[1], line[1]) > 0.5 * min(rect[3] - rect[1], line[3] - line[1])
            if level and rect[0] - line[2] <= 1.5 * tall / aspect:
                lines[index] = (line[0], min(line[1], rect[1]), max(line[2], rect[2]), max(line[3], rect[3]))
                break
        else:
            lines.append(rect)
    return lines


def caption_rects(rects: Sequence[Rect], band: Tuple[float, float], columns: Tuple[float, float], usual: float) -> List[Rect]:
    """The lines among ``rects`` that are the band's captions: in its rows and columns, of the usual height,
    plus lines stacked directly on those (a caption that runs to more lines than were read)."""
    sized = [r for r in rects if usual / LINE_HEIGHT_SPREAD <= r[3] - r[1] <= usual * LINE_HEIGHT_SPREAD]
    kept = [
        r for r in sized
        if band[0] - 0.01 <= (r[1] + r[3]) / 2 <= band[1] + 0.01
        and min(r[2], columns[1]) - max(r[0], columns[0]) > 0.5 * (r[2] - r[0])
    ]
    waiting = [r for r in sized if r not in kept]
    grew = bool(kept)
    while grew:
        grew = False
        for rect in list(waiting):
            for line in kept:
                gap = max(rect[1] - line[3], line[1] - rect[3])
                beside = min(rect[2], line[2]) - max(rect[0], line[0])
                if gap <= 0.6 * usual and beside > 0.5 * min(rect[2] - rect[0], line[2] - line[0]):
                    kept.append(rect)
                    waiting.remove(rect)
                    grew = True
                    break
    return kept


def boxes_from_samples(samples: Sequence[Tuple[float, Sequence[Rect]]], duration: float, aspect: float) -> List[PaintBox]:
    """Join the same line seen in neighbouring samples into one steady box, with room around it."""
    runs: List[Dict[str, Any]] = []
    for moment, rects in samples:
        for rect in rects:
            tall, wide = rect[3] - rect[1], rect[2] - rect[0]
            for run in reversed(runs):
                last = run["rect"]
                if (moment - run["end"] <= RUN_GAP_SECONDS
                        and abs((rect[1] + rect[3]) - (last[1] + last[3])) <= tall
                        and abs(rect[0] - last[0]) + abs(rect[2] - last[2]) <= RUN_SAME_EXTENT * max(wide, last[2] - last[0])):
                    run["end"] = moment
                    run["rect"] = (min(last[0], rect[0]), min(last[1], rect[1]), max(last[2], rect[2]), max(last[3], rect[3]))
                    run["heights"].append(tall)
                    break
            else:
                runs.append({"start": moment, "end": moment, "rect": rect, "heights": [tall]})
    boxes = []
    for run in runs:
        x0, y0, x1, y1 = run["rect"]
        tall = float(np.median(run["heights"]))
        boxes.append(PaintBox(
            max(0.0, run["start"] - EDGE_SECONDS), min(duration, run["end"] + EDGE_SECONDS),
            max(0.0, x0 - PAD_X * tall / aspect), max(0.0, y0 - PAD_Y * tall),
            min(1.0, x1 + PAD_X * tall / aspect), min(1.0, y1 + PAD_Y * tall), tall,
        ))
    return boxes


def _stream_caption_strips(
    command: List[str],
    strip_h: int,
    detect: Callable[[np.ndarray], Sequence[Rect]],
    dedup_thumb: Callable[[np.ndarray], Optional[np.ndarray]],
    same_picture: Callable[[Optional[np.ndarray], Optional[np.ndarray]], bool],
    *,
    timeout: float = 300.0,
) -> Tuple[List[int], Dict[int, List[Rect]]]:
    """Stream raw BGR strips from ffmpeg into bounded reusable buffers and ``ContextPool``.

    ``timeout`` counts time waiting for FFmpeg. The detector can take longer to process
    a strip. Its read-only buffer is reused once ``detect`` returns, so callers that
    need to retain pixels must copy them. Only indices and detections grow with the clip.
    """
    size = TRACK_WIDTH * strip_h * 3
    workers = min(4, max(1, (os.cpu_count() or 2) // 2))
    free_bufs: "queue.Queue[Tuple[memoryview, np.ndarray]]" = queue.Queue()
    for _ in range(workers + 1):
        raw = bytearray(size)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(strip_h, TRACK_WIDTH, 3)
        arr.flags.writeable = False
        free_bufs.put((memoryview(raw), arr))

    proc: Optional[subprocess.Popen] = None
    err_thread: Optional[threading.Thread] = None
    stderr_tail = bytearray()
    first_of: List[int] = []
    futures: List[Tuple[int, Any]] = []
    failed = threading.Event()
    previous: Optional[np.ndarray] = None
    remaining = float(timeout)

    def _drain_stderr(stream: Any) -> None:
        try:
            while chunk := stream.read(8192):
                stderr_tail.extend(chunk)
                if len(stderr_tail) > 4096:
                    del stderr_tail[:-4096]
        finally:
            stream.close()

    def _run_detect(slot: Tuple[memoryview, np.ndarray]) -> List[Rect]:
        try:
            return list(detect(slot[1]))
        except BaseException:
            failed.set()
            raise
        finally:
            free_bufs.put(slot)

    def _raise_timeout() -> None:
        assert proc is not None and err_thread is not None
        proc.kill()
        proc.wait()
        err_thread.join(timeout=5.0)
        raise subprocess.TimeoutExpired(command, timeout, stderr=bytes(stderr_tail)) from None

    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        assert proc.stdout is not None and proc.stderr is not None
        thread = threading.Thread(target=_drain_stderr, args=(proc.stderr,), daemon=True)
        thread.start()
        err_thread = thread

        with ContextPool(max_workers=workers) as pool:
            slot = free_bufs.get()
            aborted = True
            try:
                with selectors.PollSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while not failed.is_set():
                        view, arr = slot
                        got = 0
                        while got < size:
                            wait_t0 = time.monotonic()
                            ready = selector.select(remaining) if remaining > 0 else []
                            remaining -= time.monotonic() - wait_t0
                            if not ready:
                                _raise_timeout()
                            n = proc.stdout.readinto(view[got:])
                            if not n:
                                break
                            got += n
                        if got < size:
                            break
                        thumb = dedup_thumb(arr)
                        if same_picture(thumb, previous):
                            first_of.append(first_of[-1])
                        else:
                            index = len(first_of)
                            first_of.append(index)
                            previous = thumb
                            futures.append((index, pool.submit(_run_detect, slot)))
                            slot = free_bufs.get()
                aborted = False
            finally:
                free_bufs.put(slot)
                proc.stdout.close()
                if aborted or failed.is_set():
                    for _, fut in futures:
                        fut.cancel()
                    if proc.poll() is None:
                        proc.kill()
            if failed.is_set():
                for _, fut in futures:
                    if not fut.cancelled():
                        fut.result()
            try:
                rc = proc.wait(timeout=max(0.0, remaining))
            except subprocess.TimeoutExpired:
                _raise_timeout()
            err_thread.join(timeout=5.0)
            if rc != 0 or not first_of:
                reason = bytes(stderr_tail).decode("utf-8", "replace").strip()[-300:]
                raise RuntimeError(f"the caption rows could not be decoded: {reason or 'no frames'}")
            found = {index: fut.result() for index, fut in futures}
    finally:
        if proc is not None:
            if proc.stdout is not None and not proc.stdout.closed:
                proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            if err_thread is not None:
                err_thread.join(timeout=5.0)
            elif proc.stderr is not None and not proc.stderr.closed:
                proc.stderr.close()

    return first_of, found


def track_caption_boxes(
    video_path: Path, band: Tuple[float, float], columns: Tuple[float, float], width: int, height: int,
    duration: float, detect: Callable[[np.ndarray], Sequence[Rect]] = detect_text, *,
    clip_start: float = 0.0, clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None, output_offsets: Optional[List[float]] = None,
) -> List[PaintBox]:
    """Timed boxes around the caption lines ``band`` holds, over the whole clip. [] when none are found.

    Raises RuntimeError when the picture could not be read: that is not the same as a clip without captions."""
    from .ffmpeg import build_analysis_range_args
    from .frame_pack import fast_decode_input_args
    from .screen_text import dedup_thumb, same_picture

    top = int(max(0.0, band[0] - TRACK_REACH) * height)
    bottom = int(min(1.0, band[1] + TRACK_REACH) * height)
    strip_h = max(32, int(round((bottom - top) * TRACK_WIDTH / width / 32)) * 32)
    if bottom - top < 8 or width < 32:
        return []
    vf = (f"fps={TRACK_FPS},crop={width}:{bottom - top}:0:{top},"
          f"scale={TRACK_WIDTH}:{strip_h}:flags=area,format=bgr24")
    if keep_ranges and len(keep_ranges) >= 2:
        in_args, flt_args = build_analysis_range_args(video_path, keep_ranges, vf, output_offsets)
    else:
        seek = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{clip_duration:.3f}"] if clip_duration is not None else []
        in_args, flt_args = [*seek, "-i", str(video_path)], ["-vf", vf]
    # Analyze held pictures once and reuse the same frame buffers across the clip.
    first_of, found = _stream_caption_strips(
        ["ffmpeg", "-v", "error", "-nostdin", *fast_decode_input_args(), *in_args, "-an", "-sn", *flt_args,
         "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
        strip_h, detect, dedup_thumb, same_picture,
    )
    aspect = width / height
    span = (bottom - top) / height
    lines = {
        index: [
            r for r in join_pieces(
                [(x0, top / height + y0 * span, x1, top / height + y1 * span) for x0, y0, x1, y1 in rects], aspect)
            if r[3] - r[1] >= MIN_LINE_HEIGHT
        ]
        for index, rects in found.items()
    }
    inside = [
        r[3] - r[1] for index in first_of for r in lines[index]
        if band[0] <= (r[1] + r[3]) / 2 <= band[1] and columns[0] <= (r[0] + r[2]) / 2 <= columns[1]
    ]
    if not inside:
        return []
    usual = float(np.median(inside))
    return boxes_from_samples(
        [((index + 0.5) / TRACK_FPS, caption_rects(lines[first], band, columns, usual))
         for index, first in enumerate(first_of)],
        duration, aspect,
    )


def plate_of(frame: np.ndarray, rect: Rect) -> Optional[Rect]:
    """The flat bar the words in ``rect`` stand on, whole: a result, a ticker, a name plate. None for words over the picture."""
    tall, wide = frame.shape[:2]
    x0, y0, x1, y1 = int(rect[0] * wide), int(rect[1] * tall), int(np.ceil(rect[2] * wide)), int(np.ceil(rect[3] * tall))
    high, beside = y1 - y0, max(3, wide // 100)
    ends = [(max(0, x0 - beside), x0), (x1, min(wide, x1 + beside))]
    middle = frame[y0 + high // 4:max(y0 + high // 4 + 2, y1 - high // 4)].astype(np.float32)
    if high < 4 or any(b - a < 2 for a, b in ends):
        return None
    sides = [middle[:, a:b].reshape(-1, 3) for a, b in ends]
    colour = np.median(np.vstack(sides), axis=0)
    if any(np.abs(np.median(side, axis=0) - colour).max() > PLATE_SAME or np.percentile(np.abs(side - colour).max(axis=1), 80) > PLATE_FLAT for side in sides):
        return None
    column = np.abs(np.median(middle, axis=0) - colour).max(axis=1) <= PLATE_SAME
    left, right = x0, x1
    while left > 0 and column[left - 1]:
        left -= 1
    while right < wide and column[right]:
        right += 1
    if (x0 - left) + (right - x1) < PLATE_WIDER * wide:
        return None
    # A plate is a strip: the picture begins again close above it and below it, or the frame ends there.
    beside_words = np.r_[left:x0, x1:right]
    row = np.abs(np.median(frame[:, beside_words].astype(np.float32), axis=1) - colour).max(axis=1) <= PLATE_SAME
    top, bottom = (y0 + y1) // 2, (y0 + y1) // 2
    while top > 0 and row[top - 1]:
        top -= 1
    while bottom < tall and row[bottom]:
        bottom += 1
    if bottom - top > PLATE_TALLEST * high or top == 0:
        return None
    room = PLATE_ROOM * wide
    return (max(0.0, (left - room) / wide), max(0.0, min(y0, top - room) / tall),
            min(1.0, (right + room) / wide), min(1.0, max(y1, bottom + room) / tall))


def with_plates(boxes: Sequence[PaintBox], frame_at: Callable[[float], Optional[np.ndarray]]) -> List[PaintBox]:
    """``boxes``, those around words on a flat bar as wide as the bar: without its words, its ends would stay."""
    out = []
    for box in boxes:
        frame = frame_at((box.start + box.end) / 2)
        plate = plate_of(frame, box.rect) if frame is not None else None
        out.append(replace(box, x0=min(box.x0, plate[0]), y0=min(box.y0, plate[1]), x1=max(box.x1, plate[2]), y1=max(box.y1, plate[3]), whole=True) if plate else box)
    return out


def card_of(frame: np.ndarray, rect: Rect) -> Optional[np.ndarray]:
    """The colour of the flat card right behind the words in ``rect``, other than the picture around it. None for words on the picture itself."""
    tall, wide = frame.shape[:2]
    x0, x1 = int(rect[0] * wide), int(np.ceil(rect[2] * wide))
    y0, y1 = int(rect[1] * tall), int(np.ceil(rect[3] * tall))
    high = y1 - y0
    if high < 4 or x1 - x0 < 4:
        return None
    inside = frame[y0 + high // 4:max(y0 + high // 4 + 2, y1 - high // 4), x0:x1].reshape(-1, 3).astype(np.float32)
    colour = np.median(inside, axis=0)
    if float((np.abs(inside - colour).max(axis=1) <= PLATE_SAME).mean()) < CARD_FLAT:
        return None
    # Another line of the same caption may stand above it or below it, and the card ends on the other side.
    around = [frame[a:b, x0:x1].reshape(-1, 3) for a, b in ((max(0, y0 - high // 2 - 2), y0 - 2), (y1 + 2, min(tall, y1 + high // 2 + 2))) if b - a >= 2]
    return colour if any(np.abs(np.median(side, axis=0) - colour).max() >= CARD_APART for side in around) else None


def on_the_same_card(boxes: Sequence[PaintBox], shown: Sequence[float], frame_at: Callable[[float], Optional[np.ndarray]]) -> List[PaintBox]:
    """``boxes`` without those on another ground, where the captions that were read (at ``shown``) stand on cards of one colour: in the
    rows of the subtitles, the next shot has the figures of a table."""
    # One picture at a time: of a 4K video each takes 25 MB, and a clip has hundreds of boxes.
    read: List[List[Optional[np.ndarray]]] = []
    for moment in list(shown)[:CARD_LOOKS]:
        there = [box for box in boxes if box.start <= moment <= box.end]
        frame = frame_at(moment) if there else None
        if frame is not None:
            read.append([card_of(frame, box.rect) for box in there])

    def with_it(one: np.ndarray) -> int:
        return sum(any(other is not None and np.abs(one - other).max() <= CARD_LIKE for other in looks) for looks in read)

    common = max((colour for looks in read for colour in looks if colour is not None), key=with_it, default=None)
    if common is None or with_it(common) < max(2, CARD_SHARE * len(read)):
        return list(boxes)

    def ground(box: PaintBox) -> bool:
        frame = frame_at((box.start + box.end) / 2)
        if frame is None:
            return True
        tall, wide = frame.shape[:2]
        inside = frame[int(box.y0 * tall):max(int(box.y0 * tall) + 1, int(np.ceil(box.y1 * tall))), int(box.x0 * wide):max(int(box.x0 * wide) + 1, int(np.ceil(box.x1 * wide)))]
        return bool((np.abs(inside.reshape(-1, 3).astype(np.float32) - common).max(axis=1) <= CARD_LIKE).mean() >= CARD_LEAST)
    return [box for box in boxes if ground(box)]


def clip_boxes(boxes: Sequence[PaintBox], intervals: Sequence[Tuple[float, float]]) -> List[PaintBox]:
    """``boxes`` for the stretches in ``intervals`` only."""
    spans: List[List[float]] = []
    for start, end in sorted(intervals):
        if spans and start - spans[-1][1] <= 0.02:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return [
        replace(box, start=max(box.start, a), end=min(box.end, b))
        for box in boxes for a, b in spans if min(box.end, b) - max(box.start, a) > 0.02
    ]


def paint_filter(boxes: Sequence[PaintBox], width: int, height: int, tag: str = "") -> Optional[str]:
    """ffmpeg filter (one input, one output) that paints ``boxes`` out; None without boxes."""
    if not boxes:
        return None
    line = float(np.median([box.line for box in boxes])) * height
    sigma = max(2.0, FILL_SIGMA * line)
    reach = FILL_REACH * sigma
    # The rows (and columns) the fill is made from: the boxes and the picture next to them.
    left = int(max(0, min(box.x0 for box in boxes) * width - reach)) // 2 * 2
    right = int(min(width, max(box.x1 for box in boxes) * width + reach)) // 2 * 2
    top = int(max(0, min(box.y0 for box in boxes) * height - reach)) // 2 * 2
    bottom = int(min(height, max(box.y1 for box in boxes) * height + reach)) // 2 * 2
    area_w, area_h = right - left, bottom - top
    if area_w < 16 or area_h < 16:
        return None
    scale = min(1.0, FILL_WIDTH / width)
    low_w, low_h = max(8, int(area_w * scale) // 2 * 2), max(8, int(area_h * scale) // 2 * 2)
    fx, fy = low_w / area_w, low_h / area_h
    drawn = []
    for box in boxes:
        x0, y0 = int((box.x0 * width - left) * fx), int((box.y0 * height - top) * fy)
        x1, y1 = int(np.ceil((box.x1 * width - left) * fx)), int(np.ceil((box.y1 * height - top) * fy))
        drawn.append(
            f"drawbox=x={x0}:y={y0}:w={max(1, x1 - x0)}:h={max(1, y1 - y0)}:color=white:t=fill"
            f":enable='between(t,{box.start:.3f},{box.end:.3f})'"
        )
    n = f"cp{tag}"
    # drawbox writes video white (235); the masks need the full range.
    mask = f"scale={low_w}:{low_h}:flags=area,format=gray,lut=y=0,{','.join(drawn)},lut=y='gt(val,100)*255'"
    return (
        f"split[{n}base][{n}src];[{n}src]crop={area_w}:{area_h}:{left}:{top},split[{n}pic][{n}time];"
        f"[{n}time]{mask},split[{n}hole][{n}shape];"
        f"[{n}hole]negate[{n}keep];"
        f"[{n}pic]scale={low_w}:{low_h}:flags=area,format=yuva444p[{n}low];"
        f"[{n}low][{n}keep]alphamerge,format=yuva444p16le,premultiply=inplace=1,"
        f"gblur=sigma={sigma * fy:.2f}:steps=2,unpremultiply=inplace=1,"
        f"scale={area_w}:{area_h}:flags=bicubic,format=yuv420p[{n}fill];"
        f"[{n}shape]gblur=sigma={max(0.5, EDGE_SIGMA * line * fy):.2f},scale={area_w}:{area_h}:flags=bilinear,format=gray[{n}edge];"
        f"[{n}fill][{n}edge]alphamerge[{n}patch];[{n}base][{n}patch]overlay={left}:{top}"
    )
