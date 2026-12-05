"""在18张独立测试集上评估指定集成目录（默认vit_ensemble_v2），TTA与线上一致"""
import json
import sys
from pathlib import Path

import torch
import torch.nn.functional as F
from PIL import Image
from torchvision import transforms, models

CKPT = Path(__file__).resolve().parent / "checkpoints"
TEST_DIR = Path(r"C:\Users\31924\DoubaoWork\chats\2026-11-29\new-chat\独立测试纹样数据集")
MEAN = [0.485, 0.456, 0.406]
STD = [0.229, 0.224, 0.225]


def main():
    ens_name = sys.argv[1] if len(sys.argv) > 1 else "vit_ensemble_v2"
    ens_dir = CKPT / ens_name
    arch = "resnet18" if ens_name.startswith("resnet") else "vit_b16"
    label_data = json.loads((ens_dir / "label_map.json").read_text(encoding="utf-8"))
    idx2label = {int(k): v for k, v in label_data["idx2label"].items()}
    num_classes = len(idx2label)

    model_paths = sorted(ens_dir.glob("fold_*.pth"))
    print(f"评估 {ens_name}，{len(model_paths)} 个fold，arch={arch}")
    device = torch.device("cpu")

    models_list = []
    for mp in model_paths:
        if arch == "resnet18":
            m = models.resnet18(weights=None)
            m.fc = torch.nn.Linear(m.fc.in_features, num_classes)
        else:
            m = models.vision_transformer.vit_b_16(weights=None)
            m.heads.head = torch.nn.Linear(m.heads.head.in_features, num_classes)
        sd = torch.load(mp, map_location=device, weights_only=False)
        m.load_state_dict(sd["model_state"] if isinstance(sd, dict) and "model_state" in sd else sd)
        m.eval()
        models_list.append(m)

    norm = transforms.Normalize(MEAN, STD)
    ttas = [
        transforms.Compose([transforms.Resize(256), transforms.CenterCrop(224), transforms.ToTensor(), norm]),
        transforms.Compose([transforms.Resize(256), transforms.CenterCrop(224), transforms.RandomHorizontalFlip(p=1.0), transforms.ToTensor(), norm]),
        transforms.Compose([transforms.Resize(240), transforms.CenterCrop(224), transforms.ToTensor(), norm]),
        transforms.Compose([transforms.Resize(272), transforms.CenterCrop(224), transforms.ToTensor(), norm]),
    ]

    correct = 0
    total = 0
    for class_dir in sorted(TEST_DIR.iterdir()):
        if not class_dir.is_dir():
            continue
        true_label = class_dir.name.replace("-", "/")
        for img_path in class_dir.glob("*.*"):
            if img_path.suffix.lower() not in [".jpg", ".jpeg", ".png"]:
                continue
            img = Image.open(img_path).convert("RGB")
            probs = None
            with torch.no_grad():
                for m in models_list:
                    for tf in ttas:
                        x = tf(img).unsqueeze(0)
                        p = F.softmax(m(x), dim=1)
                        probs = p if probs is None else probs + p
            probs = probs / (len(models_list) * len(ttas))
            top = probs.argmax(1).item()
            pred = idx2label[top]
            ok = pred == true_label
            correct += int(ok)
            total += 1
            print(f"  {img_path.name}: 真实={true_label} 预测={pred} {'✓' if ok else '✗'} 置信度={probs.max().item():.3f}")
    print(f"\n{ens_name} 独立测试 Top-1 = {correct}/{total} = {correct/total*100:.2f}%")


if __name__ == "__main__":
    main()
