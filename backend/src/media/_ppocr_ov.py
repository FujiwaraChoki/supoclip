"""Algebraically equivalent FP32 graph rewrites for the bundled PP-OCRv3 ONNX model on OpenVINO CPU.

PP-OCRv3's RSE-FPN neck expands low-channel backbone maps (16/24 channels) to 96 channels with a
1x1 convolution, rescales channels via squeeze-and-excitation, nearest-upsamples coarser pyramid
levels, and applies 96->24 3x3 convolutions (``p2o.Conv.65``, ``p2o.Conv.68``, ``p2o.Conv.71``)
followed by a 24->1 stride-2 2x2 ``ConvTranspose`` (``p2o.ConvTranspose.2``).

Because those expansions, channel scales, and nearest-floor upsamples are linear before each 3x3
convolution, we can algebraically fold the 1x1 weights and SE scales into the 3x3 kernels and
evaluate convolutions over 2x/4x/8x nearest-floor upsampling directly at the coarser resolution
followed by ``DepthToSpace``. Folding weights and reordering partial sums can introduce small
FP32 rounding differences relative to the unmodified graph. The final 24->1 stride-2 2x2
``ConvTranspose`` is rewritten as a 24->4 1x1 convolution with NHWC output, and the input tensor
is exposed as NHWC float32 so the caller avoids both NCHW transposes.

Gated on the exact SHA-256 of the shipped ONNX file and the pinned OpenVINO release so a model or
runtime upgrade automatically falls back to the unmodified OpenVINO graph.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict

import numpy as np

# Matches backend/src/media/models/README.md and pyproject.toml's fleece extra.
MODEL_SHA256 = "03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587"
OPENVINO_VERSION = "2026.5.1"


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _nearest_subkernels(weight: np.ndarray, scale: int) -> Dict[tuple[int, int], tuple[np.ndarray, list[int], list[int]]]:
    """Low-resolution sub-kernels for a pad-1 3x3 conv over ``scale``x nearest-floor upsampling."""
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
    return {
        (ry, cx): (
            np.ascontiguousarray(np.stack([np.stack(cf(rp), axis=-1) for rp in rparts], axis=-2).astype(np.float32)),
            [pb_y, pb_x],
            [pe_y, pe_x],
        )
        for ry, rparts, pb_y, pe_y in rows
        for cx, cf, pb_x, pe_x in cols
    }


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


def _conv3x3_of_nearest(ops: Any, x_out: Any, weight: np.ndarray, scale: int, sw_in: Any = None) -> Any:
    """Compute ``Conv3x3(NearestFloor(x, scale), weight, pad=1)`` at low resolution + ``DepthToSpace``."""
    computed = {
        key: ops.convolution(
            x_out,
            _contract_kernel(ops, kern, sw_in) if sw_in is not None else ops.constant(kern),
            [1, 1], pb, pe, [1, 1],
        )
        for key, (kern, pb, pe) in _nearest_subkernels(weight, scale).items()
    }
    blocks = [
        computed[(0 if dy == 0 else (2 if dy == scale - 1 else 1), 0 if dx == 0 else (2 if dx == scale - 1 else 1))]
        for dy in range(scale) for dx in range(scale)
    ]
    return ops.depth_to_space(ops.concat(blocks, 1), "blocks_first", scale)


def _replace_outputs(old_op: Any, new_op: Any) -> None:
    for target in list(old_op.output(0).get_target_inputs()):
        target.replace_source_output(new_op.output(0))


def rewrite_ppocrv3(ov: Any, net: Any, model_path: Path, width: int, height: int) -> tuple[Any, bool]:
    """Rewrite the pinned PP-OCRv3 OpenVINO IR for faster FP32 CPU execution.

    Returns ``(model, True)`` when the digest, runtime version, and 32-pixel alignment match;
    otherwise returns ``(net, False)`` unchanged.
    """
    if width % 32 or height % 32:
        return net, False
    if getattr(ov, "__version__", "").split("-", 1)[0] != OPENVINO_VERSION:
        return net, False
    if _file_sha256(model_path) != MODEL_SHA256:
        return net, False

    ops = ov.opset13
    by_name = {op.get_friendly_name(): op for op in net.get_ops()}
    axes_hw = ops.constant(np.array([2, 3], dtype=np.int64))
    shape_96_1 = ops.constant(np.array([96, 1], dtype=np.int64))
    one = ops.constant(np.float32(1.0))

    # FPN level 2 (1/8 res): fold 24->96 expansion + SE scale into Conv65 and level 1.
    conv53, gap4, hsig2, resize1, conv65 = (
        by_name[n] for n in ("p2o.Conv.53", "p2o.GlobalAveragePool.4", "p2o.HardSigmoid.2", "p2o.Resize.1", "p2o.Conv.65")
    )
    x24 = conv53.input_value(0)
    w53 = conv53.input_value(1).get_node().get_data()
    w65 = conv65.input_value(1).get_node().get_data()
    p2 = resize1.input_value(0)
    _replace_outputs(
        gap4,
        ops.convolution(ops.reduce_mean(x24, axes_hw, keep_dims=True), ops.constant(np.ascontiguousarray(w53)),
                        [1, 1], [0, 0], [0, 0], [1, 1]),
    )
    sw53 = ops.multiply(
        ops.add(ops.reshape(hsig2.output(0), shape_96_1, False), one),
        ops.constant(np.ascontiguousarray(w53[:, :, 0, 0])),
    )
    _replace_outputs(
        conv65,
        ops.add(
            ops.convolution(x24, _contract_kernel(ops, w65, sw53), [1, 1], [1, 1], [1, 1], [1, 1]),
            _conv3x3_of_nearest(ops, p2, w65, 2),
        ),
    )

    # FPN level 1 (1/4 res): fold 16->96 expansion + SE scale into Conv68 and keep X24/P2 coarse.
    conv56, gap6, hsig3, conv68 = (
        by_name[n] for n in ("p2o.Conv.56", "p2o.GlobalAveragePool.6", "p2o.HardSigmoid.3", "p2o.Conv.68")
    )
    x16 = conv56.input_value(0)
    w56 = conv56.input_value(1).get_node().get_data()
    w68 = conv68.input_value(1).get_node().get_data()
    _replace_outputs(
        gap6,
        ops.convolution(ops.reduce_mean(x16, axes_hw, keep_dims=True), ops.constant(np.ascontiguousarray(w56)),
                        [1, 1], [0, 0], [0, 0], [1, 1]),
    )
    sw56 = ops.multiply(
        ops.add(ops.reshape(hsig3.output(0), shape_96_1, False), one),
        ops.constant(np.ascontiguousarray(w56[:, :, 0, 0])),
    )
    _replace_outputs(
        conv68,
        ops.add(
            ops.add(
                ops.convolution(x16, _contract_kernel(ops, w68, sw56), [1, 1], [1, 1], [1, 1], [1, 1]),
                _conv3x3_of_nearest(ops, x24, w68, 2, sw_in=sw53),
            ),
            _conv3x3_of_nearest(ops, p2, w68, 4),
        ),
    )

    # DB head: split Conv71 across the four pyramid branches before nearest upsampling.
    concat0, conv71 = by_name["p2o.Concat.0"], by_name["p2o.Conv.71"]
    w71 = conv71.input_value(1).get_node().get_data()
    r3, r4, r5 = (concat0.input_value(i).get_node() for i in range(3))
    _replace_outputs(
        conv71,
        ops.add(
            ops.add(
                ops.convolution(concat0.input_value(3), ops.constant(np.ascontiguousarray(w71[:, 72:96])),
                                [1, 1], [1, 1], [1, 1], [1, 1]),
                _conv3x3_of_nearest(ops, r5.input_value(0), w71[:, 48:72], 2),
            ),
            ops.add(
                _conv3x3_of_nearest(ops, r4.input_value(0), w71[:, 24:48], 4),
                _conv3x3_of_nearest(ops, r3.input_value(0), w71[:, 0:24], 8),
            ),
        ),
    )

    # Final 2x upsample: 24->1 stride-2 2x2 ConvTranspose == 24->4 1x1 conv + NHWC unpack.
    ct2, add76 = by_name["p2o.ConvTranspose.2"], by_name["p2o.Add.76"]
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
