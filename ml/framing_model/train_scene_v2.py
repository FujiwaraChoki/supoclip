"""Train upgraded v2 spatial scene & framing model (EfficientNet-B2, 320x192).

Same geometry-preserving horizontal & vertical spatial heads and exact [1, 28]
ONNX contract as v1, using EfficientNet-B2 for higher accuracy on HUDs, quiz
cards, charts, and multi-person scenes trained on Qwen4-35B-A3B teacher labels.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader
from torchvision.models import EfficientNet_B2_Weights, efficientnet_b2

from schema import (
    FRAMING_CLASSES,
    FRAMING_TO_ID,
    OBSTRUCTION_BINS,
    SCENE_CLASSES,
    SCENE_TO_ID,
)
from train_scene import (
    FramingSceneDataset,
    _compute_class_weights,
    evaluate,
    export_and_verify_onnx,
)


class SpatialFramingSceneNetV2(nn.Module):
    """EfficientNet-B2 backbone (1408 ch, 6x10 feature map) with 1D spatial heads."""

    def __init__(self, pretrained: bool = True):
        super().__init__()
        weights = EfficientNet_B2_Weights.DEFAULT if pretrained else None
        backbone = efficientnet_b2(weights=weights)
        self.features = backbone.features  # For 192x320 input -> (B, 1408, 6, 10)
        feat_ch = 1408

        self.global_head = nn.Sequential(
            nn.Dropout(0.30),
            nn.Linear(feat_ch, 256),
            nn.SiLU(inplace=True),
            nn.Dropout(0.15),
            nn.Linear(256, len(SCENE_CLASSES) + len(FRAMING_CLASSES)),
        )
        self.horiz_conv = nn.Sequential(nn.Conv1d(feat_ch, 128, kernel_size=1), nn.SiLU(inplace=True))
        self.horiz_fc = nn.Linear(128 * 10, 1)

        self.vert_conv = nn.Sequential(nn.Conv1d(feat_ch, 128, kernel_size=1), nn.SiLU(inplace=True))
        self.vert_fc = nn.Linear(128 * 6, 2 + OBSTRUCTION_BINS)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        fmap = self.features(x)
        g = fmap.mean(dim=(2, 3))
        cls_out = self.global_head(g)
        h_feat = self.horiz_conv(fmap.mean(dim=2))
        focus_x_logit = self.horiz_fc(h_feat.reshape(x.shape[0], -1))
        v_feat = self.vert_conv(fmap.mean(dim=3))
        v_out = self.vert_fc(v_feat.reshape(x.shape[0], -1))
        return torch.cat([cls_out, focus_x_logit, v_out], dim=1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--export-onnx", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=26)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=4e-4)
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    train_ds = FramingSceneDataset(args.data_dir / "train.jsonl", augment=True)
    val_ds = FramingSceneDataset(args.data_dir / "val.jsonl", augment=False)
    test_ds = FramingSceneDataset(args.data_dir / "test.jsonl", augment=False)

    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, num_workers=4, pin_memory=True)
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, num_workers=4, pin_memory=True)
    test_loader = DataLoader(test_ds, batch_size=args.batch_size, shuffle=False, num_workers=4, pin_memory=True)

    model = SpatialFramingSceneNetV2(pretrained=True).to(device)
    scene_w = _compute_class_weights(train_ds, "scene", SCENE_TO_ID, device)
    frame_w = _compute_class_weights(train_ds, "framing", FRAMING_TO_ID, device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=2e-2)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs, eta_min=1e-5)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    best_score = -1.0
    best_ckpt = args.out_dir / "best_scene_v2.pt"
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
                loss = l_scene + 1.15 * l_frame + 4.0 * l_fx + 3.0 * (l_hy + l_cy) + 1.5 * l_obs

            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            optimizer.step()
            total_loss += float(loss.item())

        scheduler.step()
        val_m = evaluate(model, val_loader, device)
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

    print(f"\nScene v2 done in {time.time()-t0:.1f}s. Evaluating best checkpoint on held-out TEST set...", flush=True)
    model.load_state_dict(torch.load(best_ckpt, map_location=device, weights_only=True))
    test_m = evaluate(model, test_loader, device)
    print("TEST metrics (v2):", json.dumps({k: v for k, v in test_m.items() if not k.endswith("_report")}, indent=2), flush=True)
    print("\nScene report (TEST v2):\n" + test_m["scene_report"], flush=True)
    print("Framing report (TEST v2):\n" + test_m["framing_report"], flush=True)
    (args.out_dir / "test_metrics.json").write_text(json.dumps(test_m, indent=2), encoding="utf-8")
    export_and_verify_onnx(model, args.export_onnx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
