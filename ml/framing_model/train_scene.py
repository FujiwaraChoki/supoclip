"""Train SupoClip's compact spatial-aware scene & framing model (framing_scene_v1.onnx).

Backbone: EfficientNet-B0 (ImageNet pretrained) with geometry-preserving spatial heads:
  - Global pooled head -> scene_logits (6) + framing_logits (3)
  - Horizontal 1D spatial attention head -> focus_x (1, equivariant to left/right position)
  - Vertical 1D spatial head -> safe_hook_y (1), safe_caption_y (1), y_obstruction (16)

Exports a single-output [1, 28] ONNX graph (opset 12) verified directly in cv2.dnn.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import time
from typing import Any, Dict, List

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
from torchvision.models import EfficientNet_B0_Weights, efficientnet_b0
from sklearn.metrics import classification_report, f1_score

from schema import (
    FRAMING_CLASSES,
    FRAMING_TO_ID,
    IMAGENET_MEAN,
    IMAGENET_STD,
    OBSTRUCTION_BINS,
    SCENE_CLASSES,
    SCENE_INPUT_HEIGHT,
    SCENE_INPUT_WIDTH,
    SCENE_OUTPUT_DIM,
    SCENE_TO_ID,
)


class FramingSceneDataset(Dataset):
    def __init__(self, jsonl_path: Path, augment: bool = False):
        self.rows: List[Dict[str, Any]] = []
        with jsonl_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    self.rows.append(json.loads(line))
        self.augment = augment
        self.mean = np.array(IMAGENET_MEAN, dtype=np.float32).reshape(1, 1, 3)
        self.std = np.array(IMAGENET_STD, dtype=np.float32).reshape(1, 1, 3)

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> Dict[str, torch.Tensor]:
        r = self.rows[idx]
        img = cv2.imread(r["image_path"])
        if img is None:
            img = np.zeros((SCENE_INPUT_HEIGHT, SCENE_INPUT_WIDTH, 3), dtype=np.uint8)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        img = cv2.resize(img, (SCENE_INPUT_WIDTH, SCENE_INPUT_HEIGHT), interpolation=cv2.INTER_AREA)

        focus_x = float(r["focus_x"])
        safe_hook_y = float(r["safe_hook_y"])
        safe_caption_y = float(r["safe_caption_y"])
        y_obs = np.array(r["y_obstruction"], dtype=np.float32)

        if self.augment:
            # Horizontal flip (mirrors focus_x cleanly, preserves vertical y_obs!)
            if np.random.rand() < 0.5:
                img = np.ascontiguousarray(img[:, ::-1, :])
                focus_x = 1.0 - focus_x
            # Mild brightness / contrast / saturation jitter
            if np.random.rand() < 0.7:
                alpha = np.random.uniform(0.85, 1.15)
                beta = np.random.uniform(-16.0, 16.0)
                img = np.clip(img.astype(np.float32) * alpha + beta, 0, 255).astype(np.uint8)
            # Mild JPEG-like blur/compression robustness
            if np.random.rand() < 0.15:
                img = cv2.GaussianBlur(img, (3, 3), 0)

        arr = (img.astype(np.float32) / 255.0 - self.mean) / self.std
        tensor = torch.from_numpy(arr.transpose(2, 0, 1))
        return {
            "image": tensor,
            "scene": torch.tensor(SCENE_TO_ID[r["scene"]], dtype=torch.long),
            "framing": torch.tensor(FRAMING_TO_ID[r["framing"]], dtype=torch.long),
            "focus_x": torch.tensor(focus_x, dtype=torch.float32),
            "safe_hook_y": torch.tensor(safe_hook_y, dtype=torch.float32),
            "safe_caption_y": torch.tensor(safe_caption_y, dtype=torch.float32),
            "y_obstruction": torch.from_numpy(y_obs),
        }


class SpatialFramingSceneNet(nn.Module):
    """EfficientNet-B0 with geometry-preserving horizontal & vertical heads."""

    def __init__(self, pretrained: bool = True):
        super().__init__()
        weights = EfficientNet_B0_Weights.DEFAULT if pretrained else None
        backbone = efficientnet_b0(weights=weights)
        self.features = backbone.features  # For 192x320 input -> (B, 1280, 6, 10)
        feat_ch = 1280

        # Global scene + framing head
        self.global_head = nn.Sequential(
            nn.Dropout(0.25),
            nn.Linear(feat_ch, 256),
            nn.SiLU(inplace=True),
            nn.Dropout(0.15),
            nn.Linear(256, len(SCENE_CLASSES) + len(FRAMING_CLASSES)),
        )

        # Horizontal 1D spatial branch -> focus_x logit via fixed 10-column projection
        self.horiz_conv = nn.Sequential(
            nn.Conv1d(feat_ch, 128, kernel_size=1),
            nn.SiLU(inplace=True),
        )
        self.horiz_fc = nn.Linear(128 * 10, 1)

        # Vertical 1D spatial branch -> safe_hook_y, safe_caption_y, y_obstruction[16]
        self.vert_conv = nn.Sequential(
            nn.Conv1d(feat_ch, 128, kernel_size=1),
            nn.SiLU(inplace=True),
        )
        self.vert_fc = nn.Linear(128 * 6, 2 + OBSTRUCTION_BINS)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        fmap = self.features(x)  # (B, 1280, 6, 10)
        # Global average pool via mean (ONNX opset 12 clean ReduceMean)
        g = fmap.mean(dim=(2, 3))
        cls_out = self.global_head(g)  # (B, 9)

        # Horizontal profile: pool over height -> (B, 1280, 10)
        h_feat = self.horiz_conv(fmap.mean(dim=2))  # (B, 128, 10)
        focus_x_logit = self.horiz_fc(h_feat.reshape(x.shape[0], -1))  # (B, 1)

        # Vertical profile: pool over width -> (B, 1280, 6)
        v_feat = self.vert_conv(fmap.mean(dim=3))  # (B, 128, 6)
        v_out = self.vert_fc(v_feat.reshape(x.shape[0], -1))  # (B, 18)

        # Flat [B, 28]: scene(6), framing(3), focus_x(1), safe_hook_y(1), safe_caption_y(1), y_obs(16)
        return torch.cat([cls_out, focus_x_logit, v_out], dim=1)


def _compute_class_weights(dataset: FramingSceneDataset, key: str, mapping: Dict[str, int], device: torch.device) -> torch.Tensor:
    counts = Counter(mapping[r[key]] for r in dataset.rows)
    total = sum(counts.values())
    n_cls = len(mapping)
    weights = []
    for i in range(n_cls):
        c = max(1, counts.get(i, 0))
        # Dampened inverse frequency (sqrt) avoids exploding gradients on rare classes
        w = (total / (n_cls * c)) ** 0.5
        weights.append(min(3.5, max(0.5, w)))
    return torch.tensor(weights, dtype=torch.float32, device=device)


@torch.inference_mode()
def evaluate(model: nn.Module, loader: DataLoader, device: torch.device) -> Dict[str, Any]:
    model.eval()
    scene_true, scene_pred = [], []
    frame_true, frame_pred = [], []
    fx_errs, hy_errs, cy_errs, obs_errs = [], [], [], []

    for batch in loader:
        imgs = batch["image"].to(device, non_blocking=True)
        out = model(imgs)
        s_logits = out[:, 0:6]
        f_logits = out[:, 6:9]
        fx = torch.sigmoid(out[:, 9])
        hy = torch.sigmoid(out[:, 10])
        cy = torch.sigmoid(out[:, 11])
        obs = torch.sigmoid(out[:, 12:28])

        scene_true.extend(batch["scene"].numpy().tolist())
        scene_pred.extend(s_logits.argmax(dim=1).cpu().numpy().tolist())
        frame_true.extend(batch["framing"].numpy().tolist())
        frame_pred.extend(f_logits.argmax(dim=1).cpu().numpy().tolist())

        fx_errs.extend((fx.cpu() - batch["focus_x"]).abs().numpy().tolist())
        hy_errs.extend((hy.cpu() - batch["safe_hook_y"]).abs().numpy().tolist())
        cy_errs.extend((cy.cpu() - batch["safe_caption_y"]).abs().numpy().tolist())
        obs_errs.extend((obs.cpu() - batch["y_obstruction"]).abs().mean(dim=1).numpy().tolist())

    scene_acc = float(np.mean(np.array(scene_true) == np.array(scene_pred)))
    scene_f1 = float(f1_score(scene_true, scene_pred, average="macro", zero_division=0))
    frame_acc = float(np.mean(np.array(frame_true) == np.array(frame_pred)))
    frame_f1 = float(f1_score(frame_true, frame_pred, average="macro", zero_division=0))
    # Fit-vs-fill binary accuracy (fit == class 2)
    fit_true = np.array(frame_true) == 2
    fit_pred = np.array(frame_pred) == 2
    fit_f1 = float(f1_score(fit_true, fit_pred, zero_division=0))

    return {
        "scene_acc": round(scene_acc, 4),
        "scene_macro_f1": round(scene_f1, 4),
        "framing_acc": round(frame_acc, 4),
        "framing_macro_f1": round(frame_f1, 4),
        "fit_vs_fill_f1": round(fit_f1, 4),
        "focus_x_mae": round(float(np.mean(fx_errs)), 4),
        "safe_hook_y_mae": round(float(np.mean(hy_errs)), 4),
        "safe_caption_y_mae": round(float(np.mean(cy_errs)), 4),
        "y_obstruction_mae": round(float(np.mean(obs_errs)), 4),
        "scene_report": classification_report(
            scene_true, scene_pred, labels=list(range(len(SCENE_CLASSES))), target_names=list(SCENE_CLASSES), digits=3, zero_division=0
        ),
        "framing_report": classification_report(
            frame_true, frame_pred, labels=list(range(len(FRAMING_CLASSES))), target_names=list(FRAMING_CLASSES), digits=3, zero_division=0
        ),
    }


def export_and_verify_onnx(model: nn.Module, out_path: Path) -> None:
    model_cpu = model.to("cpu").eval()
    dummy = torch.randn(1, 3, SCENE_INPUT_HEIGHT, SCENE_INPUT_WIDTH)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        model_cpu,
        dummy,
        str(out_path),
        export_params=True,
        opset_version=12,
        do_constant_folding=True,
        input_names=["image"],
        output_names=["output"],
        dynamo=False,
    )
    # Verify exact numerical parity with OpenCV cv2.dnn.readNetFromONNX
    with torch.inference_mode():
        pt_out = model_cpu(dummy).numpy()
    net = cv2.dnn.readNetFromONNX(str(out_path))
    net.setInput(dummy.numpy())
    cv_out = net.forward()
    max_diff = float(np.max(np.abs(pt_out - cv_out)))
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"ONNX verified in cv2.dnn: shape={cv_out.shape}, max_abs_diff={max_diff:.6f}, size={size_mb:.2f} MB", flush=True)
    assert cv_out.shape == (1, SCENE_OUTPUT_DIM), f"Unexpected ONNX output shape: {cv_out.shape}"
    assert max_diff < 1e-3, f"ONNX parity mismatch: {max_diff}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--export-onnx", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=22)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=5e-4)
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    train_ds = FramingSceneDataset(args.data_dir / "train.jsonl", augment=True)
    val_ds = FramingSceneDataset(args.data_dir / "val.jsonl", augment=False)
    test_ds = FramingSceneDataset(args.data_dir / "test.jsonl", augment=False)

    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, num_workers=4, pin_memory=True)
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, num_workers=4, pin_memory=True)
    test_loader = DataLoader(test_ds, batch_size=args.batch_size, shuffle=False, num_workers=4, pin_memory=True)

    model = SpatialFramingSceneNet(pretrained=True).to(device)
    scene_w = _compute_class_weights(train_ds, "scene", SCENE_TO_ID, device)
    frame_w = _compute_class_weights(train_ds, "framing", FRAMING_TO_ID, device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-2)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs, eta_min=1e-5)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    best_score = -1.0
    best_ckpt = args.out_dir / "best_scene.pt"
    t0 = time.time()

    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        for batch in train_loader:
            imgs = batch["image"].to(device, non_blocking=True)
            s_tgt = batch["scene"].to(device, non_blocking=True)
            f_tgt = batch["framing"].to(device, non_blocking=True)
            fx_tgt = batch["focus_x"].to(device, non_blocking=True)
            hy_tgt = batch["safe_hook_y"].to(device, non_blocking=True)
            cy_tgt = batch["safe_caption_y"].to(device, non_blocking=True)
            obs_tgt = batch["y_obstruction"].to(device, non_blocking=True)

            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", dtype=torch.bfloat16, enabled=device.type == "cuda"):
                out = model(imgs)
                l_scene = F.cross_entropy(out[:, 0:6], s_tgt, weight=scene_w, label_smoothing=0.05)
                l_frame = F.cross_entropy(out[:, 6:9], f_tgt, weight=frame_w, label_smoothing=0.03)
                l_fx = F.smooth_l1_loss(torch.sigmoid(out[:, 9]), fx_tgt, beta=0.05)
                l_hy = F.smooth_l1_loss(torch.sigmoid(out[:, 10]), hy_tgt, beta=0.03)
                l_cy = F.smooth_l1_loss(torch.sigmoid(out[:, 11]), cy_tgt, beta=0.03)
                l_obs = F.binary_cross_entropy_with_logits(out[:, 12:28], obs_tgt)
                loss = l_scene + 1.1 * l_frame + 4.0 * l_fx + 3.0 * (l_hy + l_cy) + 1.5 * l_obs

            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            optimizer.step()
            total_loss += float(loss.item())

        scheduler.step()
        val_m = evaluate(model, val_loader, device)
        # Composite selection score: macro-F1s minus spatial MAEs
        score = (
            0.40 * val_m["scene_macro_f1"]
            + 0.40 * val_m["framing_macro_f1"]
            + 0.20 * val_m["fit_vs_fill_f1"]
            - 0.50 * val_m["focus_x_mae"]
            - 0.25 * val_m["y_obstruction_mae"]
        )
        marker = ""
        if score > best_score:
            best_score = score
            torch.save(model.state_dict(), best_ckpt)
            marker = " *BEST*"
        print(
            f"Epoch {epoch:02d}/{args.epochs} | loss={total_loss/max(1,len(train_loader)):.3f} | "
            f"val scene_f1={val_m['scene_macro_f1']:.3f} frame_f1={val_m['framing_macro_f1']:.3f} "
            f"fit_f1={val_m['fit_vs_fill_f1']:.3f} fx_mae={val_m['focus_x_mae']:.3f} "
            f"obs_mae={val_m['y_obstruction_mae']:.3f}{marker}",
            flush=True,
        )

    print(f"\nTraining done in {time.time()-t0:.1f}s. Evaluating best checkpoint on held-out TEST set...", flush=True)
    model.load_state_dict(torch.load(best_ckpt, map_location=device, weights_only=True))
    test_m = evaluate(model, test_loader, device)
    print("TEST metrics:", json.dumps({k: v for k, v in test_m.items() if not k.endswith("_report")}, indent=2), flush=True)
    print("\nScene classification report (TEST):\n" + test_m["scene_report"], flush=True)
    print("Framing classification report (TEST):\n" + test_m["framing_report"], flush=True)

    (args.out_dir / "test_metrics.json").write_text(json.dumps(test_m, indent=2), encoding="utf-8")
    export_and_verify_onnx(model, args.export_onnx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
