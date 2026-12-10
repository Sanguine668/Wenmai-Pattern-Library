"""用资源库全部有图档案训练 ResNet18 纹样分类器。

旧模型只在 54 张网页图上训练，覆盖不足。本脚本从 SQLite 读取所有有图档案，
按 motif_type 做分层切分，输出 backend/ml/checkpoints/resnet_all/。
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import numpy as np  # noqa: E402
import torch  # noqa: E402
import torch.nn as nn  # noqa: E402
import torch.optim as optim  # noqa: E402
from PIL import Image  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402
from torch.utils.data import DataLoader, Dataset  # noqa: E402
from torchvision import models, transforms  # noqa: E402
from torchvision.models import ResNet18_Weights  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.models import Pattern, PatternImage  # noqa: E402
from sqlalchemy import select  # noqa: E402

OUTPUT = ROOT / "backend" / "ml" / "checkpoints" / "resnet_all"
IMAGE_SIZE = 160
BATCH = 32
SEED = 42
random.seed(SEED)
np.random.seed(SEED)
torch.manual_seed(SEED)
MEAN = [0.485, 0.456, 0.406]
STD = [0.229, 0.224, 0.225]


class PatternDataset(Dataset):
    def __init__(self, samples, label2idx, transform):
        self.samples = samples
        self.label2idx = label2idx
        self.transform = transform

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, index):
        path, label = self.samples[index]
        with Image.open(path) as image:
            image = image.convert("RGB")
        return self.transform(image), self.label2idx[label]


def load_samples():
    with SessionLocal() as db:
        rows = db.execute(
            select(Pattern.motif_type, PatternImage.relative_path)
            .join(PatternImage, PatternImage.pattern_id == Pattern.id)
            .where(Pattern.has_image.is_(True))
        ).all()
    samples = []
    skipped = 0
    for motif, relative in rows:
        if not relative:
            skipped += 1
            continue
        path = (ROOT / relative).resolve()
        if not path.is_file():
            skipped += 1
            continue
        samples.append((path, motif))
    labels = [label for _, label in samples]
    classes = sorted(set(labels))
    label2idx = {label: index for index, label in enumerate(classes)}
    print(f"samples={len(samples)} classes={len(classes)} skipped={skipped}", flush=True)
    print({label: labels.count(label) for label in classes}, flush=True)
    return samples, labels, label2idx


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    samples, labels, label2idx = load_samples()
    train_samples, val_samples = train_test_split(
        samples, test_size=0.2, random_state=SEED, stratify=labels
    )
    train_tf = transforms.Compose([
        transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
        transforms.RandomHorizontalFlip(0.5),
        transforms.RandomRotation(8),
        transforms.ColorJitter(0.12, 0.12, 0.08),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    val_tf = transforms.Compose([
        transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    train_loader = DataLoader(
        PatternDataset(train_samples, label2idx, train_tf),
        batch_size=BATCH, shuffle=True, num_workers=0
    )
    val_loader = DataLoader(
        PatternDataset(val_samples, label2idx, val_tf),
        batch_size=BATCH, num_workers=0
    )
    model = models.resnet18(weights=ResNet18_Weights.IMAGENET1K_V1)
    model.fc = nn.Linear(model.fc.in_features, len(label2idx))
    for parameter in model.parameters():
        parameter.requires_grad = False
    for parameter in model.fc.parameters():
        parameter.requires_grad = True
    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    optimizer = optim.AdamW(model.fc.parameters(), lr=1e-3, weight_decay=0.05)

    def evaluate():
        model.eval()
        correct = total = 0
        with torch.no_grad():
            for x, y in val_loader:
                correct += (model(x).argmax(1) == y).sum().item()
                total += y.size(0)
        return correct / max(1, total)

    best = 0.0
    for epoch in range(3):
        model.train()
        for x, y in train_loader:
            optimizer.zero_grad()
            loss = criterion(model(x), y)
            loss.backward()
            optimizer.step()
        accuracy = evaluate()
        print(f"head epoch {epoch + 1}: val={accuracy:.4f}", flush=True)
        if accuracy > best:
            best = accuracy
            torch.save(model.state_dict(), OUTPUT / "fold_0.pth")

    for parameter in model.layer4.parameters():
        parameter.requires_grad = True
    optimizer = optim.AdamW([
        {"params": model.layer4.parameters(), "lr": 8e-5},
        {"params": model.fc.parameters(), "lr": 2e-4},
    ], weight_decay=0.05)
    for epoch in range(2):
        model.train()
        for x, y in train_loader:
            optimizer.zero_grad()
            loss = criterion(model(x), y)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
        accuracy = evaluate()
        print(f"finetune epoch {epoch + 1}: val={accuracy:.4f}", flush=True)
        if accuracy > best:
            best = accuracy
            torch.save(model.state_dict(), OUTPUT / "fold_0.pth")

    idx2label = {index: label for label, index in label2idx.items()}
    (OUTPUT / "label_map.json").write_text(
        json.dumps({"label2idx": label2idx, "idx2label": idx2label}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"best={best:.4f} saved={OUTPUT}", flush=True)


if __name__ == "__main__":
    main()
