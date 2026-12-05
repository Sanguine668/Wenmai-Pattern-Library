"""ResNet18 五折分层交叉验证集成训练（477张人工纠偏数据集）
与ViT同口径：两阶段训练（先训分类头，再解冻layer4微调）、标签平滑、TTA兼容。
"""
import json
import random
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from PIL import Image
from sklearn.model_selection import StratifiedKFold
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms, models
from torchvision.models import ResNet18_Weights

DATASET_DIR = Path(r"C:\Users\31924\DoubaoWork\chats\2026-11-29\new-chat\扩充纹样训练集v2")
CHECKPOINT_DIR = Path(__file__).resolve().parent / "checkpoints"
ENSEMBLE_DIR = CHECKPOINT_DIR / "resnet_ensemble"
ENSEMBLE_DIR.mkdir(parents=True, exist_ok=True)

SEED = 42
BATCH_SIZE = 16
IMAGE_SIZE = 224
FOLDS = 5
EPOCHS_HEAD = 10
EPOCHS_FINETUNE = 15
random.seed(SEED)
np.random.seed(SEED)
torch.manual_seed(SEED)

NORMALIZE_MEAN = [0.485, 0.456, 0.406]
NORMALIZE_STD = [0.229, 0.224, 0.225]


class FolderPatternDataset(Dataset):
    def __init__(self, samples, label2idx, transform=None):
        self.samples = samples
        self.label2idx = label2idx
        self.transform = transform

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        img_path, label = self.samples[idx]
        with Image.open(img_path) as img:
            img = img.convert("RGB")
            if self.transform:
                img = self.transform(img)
        return img, self.label2idx[label]


def load_samples_from_folder():
    samples, labels = [], []
    for class_dir in sorted(DATASET_DIR.iterdir()):
        if not class_dir.is_dir():
            continue
        label = class_dir.name.replace("-", "/")
        for img_path in class_dir.glob("*.*"):
            if img_path.suffix.lower() in [".jpg", ".jpeg", ".png"]:
                samples.append((img_path, label))
                labels.append(label)

    unique_labels = sorted(set(labels))
    label2idx = {l: i for i, l in enumerate(unique_labels)}
    idx2label = {i: l for l, i in label2idx.items()}
    with open(ENSEMBLE_DIR / "label_map.json", "w", encoding="utf-8") as f:
        json.dump({"label2idx": label2idx, "idx2label": idx2label}, f, ensure_ascii=False, indent=2)
    print(f"加载完成，总样本{len(samples)}张，类别数{len(unique_labels)}")
    for l in unique_labels:
        print(f"  {l}: {labels.count(l)}张")
    return samples, labels, label2idx


def get_transforms():
    train_tf = transforms.Compose([
        transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
        transforms.RandomHorizontalFlip(0.5),
        transforms.RandomRotation(10),
        transforms.ColorJitter(0.15, 0.15, 0.1),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
    ])
    val_tf = transforms.Compose([
        transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
    ])
    return train_tf, val_tf


def build_resnet(num_classes):
    model = models.resnet18(weights=ResNet18_Weights.IMAGENET1K_V1)
    in_f = model.fc.in_features
    model.fc = nn.Linear(in_f, num_classes)
    for p in model.parameters():
        p.requires_grad = False
    for p in model.fc.parameters():
        p.requires_grad = True
    return model


def train_one_fold(fold, train_samples, val_samples, label2idx, train_tf, val_tf, device):
    train_ds = FolderPatternDataset(train_samples, label2idx, train_tf)
    val_ds = FolderPatternDataset(val_samples, label2idx, val_tf)
    train_loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=BATCH_SIZE)

    model = build_resnet(len(label2idx)).to(device)
    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    save_path = ENSEMBLE_DIR / f"fold_{fold}.pth"
    best_acc = 0.0

    # 阶段一：仅训分类头
    optimizer = optim.AdamW(model.fc.parameters(), lr=1e-3, weight_decay=0.05)
    for epoch in range(EPOCHS_HEAD):
        model.train()
        for x, y in train_loader:
            x, y = x.to(device), y.to(device)
            optimizer.zero_grad()
            loss = criterion(model(x), y)
            loss.backward()
            optimizer.step()
        model.eval()
        correct, total = 0, 0
        with torch.no_grad():
            for x, y in val_loader:
                x, y = x.to(device), y.to(device)
                correct += (model(x).argmax(1) == y).sum().item()
                total += y.size(0)
        acc = correct / total
        if acc > best_acc:
            best_acc = acc
            torch.save(model.state_dict(), save_path)

    # 阶段二：解冻layer4微调
    for p in model.layer4.parameters():
        p.requires_grad = True
    optimizer = optim.AdamW([
        {"params": model.layer4.parameters(), "lr": 1e-4},
        {"params": model.fc.parameters(), "lr": 3e-4},
    ], weight_decay=0.05)
    for epoch in range(EPOCHS_FINETUNE):
        model.train()
        for x, y in train_loader:
            x, y = x.to(device), y.to(device)
            optimizer.zero_grad()
            loss = criterion(model(x), y)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
        model.eval()
        correct, total = 0, 0
        with torch.no_grad():
            for x, y in val_loader:
                x, y = x.to(device), y.to(device)
                correct += (model(x).argmax(1) == y).sum().item()
                total += y.size(0)
        acc = correct / total
        if acc > best_acc:
            best_acc = acc
            torch.save(model.state_dict(), save_path)

    print(f"Fold {fold+1}/{FOLDS} 完成，最佳验证准确率 {best_acc:.4f}", flush=True)
    return best_acc


def main():
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"运行设备：{device}，ResNet18 {FOLDS}折分层交叉验证，分辨率{IMAGE_SIZE}", flush=True)
    samples, labels, label2idx = load_samples_from_folder()
    train_tf, val_tf = get_transforms()

    skf = StratifiedKFold(n_splits=FOLDS, shuffle=True, random_state=SEED)
    label_array = np.array([label2idx[l] for l in labels])
    import os
    start_fold = int(os.environ.get("START_FOLD", "0"))
    end_fold = int(os.environ.get("END_FOLD", str(FOLDS)))
    fold_accs = []
    for fold, (train_idx, val_idx) in enumerate(skf.split(np.zeros(len(samples)), label_array)):
        if fold < start_fold or fold >= end_fold:
            continue
        train_subset = [samples[i] for i in train_idx]
        val_subset = [samples[i] for i in val_idx]
        acc = train_one_fold(fold, train_subset, val_subset, label2idx, train_tf, val_tf, device)
        fold_accs.append(acc)
        print(f"[checkpoint] fold {fold} 已保存", flush=True)

    print("\n" + "=" * 60)
    print(f"全部{FOLDS}折训练完成，平均验证准确率：{np.mean(fold_accs):.4f}")
    print(f"模型保存路径：{ENSEMBLE_DIR}")
    print("=" * 60)


if __name__ == "__main__":
    main()
