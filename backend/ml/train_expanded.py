"""
扩充数据集（164张真实文物）5折分层交叉验证ViT训练脚本
直接从文件夹读取样本，不依赖SQLite数据库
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
from torchvision.models import ViT_B_16_Weights

# 路径配置
DATASET_DIR = Path(r"C:\Users\31924\DoubaoWork\chats\2026-11-29\new-chat\纠偏纹样训练集")
CHECKPOINT_DIR = Path(__file__).resolve().parent / "checkpoints"
ENSEMBLE_DIR = CHECKPOINT_DIR / "ensemble"
ENSEMBLE_DIR.mkdir(parents=True, exist_ok=True)

SEED = 42
BATCH_SIZE = 8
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
    samples = []
    labels = []
    for class_dir in sorted(DATASET_DIR.iterdir()):
        if not class_dir.is_dir():
            continue
        # 目录名-替换为/，保持标签命名统一
        label = class_dir.name.replace("-", "/")
        for img_path in class_dir.glob("*.*"):
            if img_path.suffix.lower() in [".jpg", ".jpeg", ".png"]:
                samples.append((img_path, label))
                labels.append(label)

    unique_labels = sorted(set(labels))
    label2idx = {l: i for i, l in enumerate(unique_labels)}
    idx2label = {i: l for l, i in label2idx.items()}

    # 保存标签映射
    with open(ENSEMBLE_DIR / "label_map.json", "w", encoding="utf-8") as f:
        json.dump({"label2idx": label2idx, "idx2label": idx2label}, f, ensure_ascii=False, indent=2)
    with open(CHECKPOINT_DIR / "vit_label_map.json", "w", encoding="utf-8") as f:
        json.dump({"label2idx": label2idx, "idx2label": idx2label}, f, ensure_ascii=False, indent=2)

    print(f"加载完成，总样本{len(samples)}张，类别数{len(unique_labels)}")
    for l in unique_labels:
        cnt = labels.count(l)
        print(f"  {l}: {cnt}张")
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


def build_vit_model(num_classes):
    weights = ViT_B_16_Weights.IMAGENET1K_V1
    model = models.vision_transformer.vit_b_16(weights=weights)
    in_f = model.heads.head.in_features
    model.heads.head = nn.Linear(in_f, num_classes)
    # 先冻结全部骨干，仅训练分类头
    for p in model.parameters():
        p.requires_grad = False
    for p in model.heads.head.parameters():
        p.requires_grad = True
    return model


def train_one_fold(fold, train_samples, val_samples, label2idx, train_tf, val_tf, device):
    train_ds = FolderPatternDataset(train_samples, label2idx, train_tf)
    val_ds = FolderPatternDataset(val_samples, label2idx, val_tf)
    train_loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=BATCH_SIZE)

    model = build_vit_model(len(label2idx)).to(device)
    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    save_path = ENSEMBLE_DIR / f"fold_{fold}.pth"
    best_acc = 0.0

    # 第一阶段：仅训练分类头
    optimizer = optim.AdamW(model.heads.head.parameters(), lr=5e-4, weight_decay=0.05)
    for epoch in range(EPOCHS_HEAD):
        model.train()
        for x, y in train_loader:
            x, y = x.to(device), y.to(device)
            optimizer.zero_grad()
            loss = criterion(model(x), y)
            loss.backward()
            optimizer.step()

        # 验证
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

    # 第二阶段：解冻最后3层编码器微调
    for p in model.encoder.layers[-3:].parameters():
        p.requires_grad = True
    optimizer = optim.AdamW([
        {"params": model.encoder.layers[-3:].parameters(), "lr": 1e-4},
        {"params": model.heads.head.parameters(), "lr": 2e-4},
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

    print(f"Fold {fold+1}/{FOLDS} 完成，最佳验证准确率 {best_acc:.4f}")
    return best_acc


def main():
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"运行设备：{device}，{FOLDS}折分层交叉验证，输入分辨率{IMAGE_SIZE}")
    samples, labels, label2idx = load_samples_from_folder()
    train_tf, val_tf = get_transforms()

    skf = StratifiedKFold(n_splits=FOLDS, shuffle=True, random_state=SEED)
    label_array = np.array([label2idx[l] for l in labels])
    fold_accs = []

    for fold, (train_idx, val_idx) in enumerate(skf.split(np.zeros(len(samples)), label_array)):
        train_subset = [samples[i] for i in train_idx]
        val_subset = [samples[i] for i in val_idx]
        acc = train_one_fold(fold, train_subset, val_subset, label2idx, train_tf, val_tf, device)
        fold_accs.append(acc)

    print("\n" + "="*60)
    print(f"全部{FOLDS}折训练完成，平均验证准确率：{np.mean(fold_accs):.4f}")
    print(f"模型保存路径：{ENSEMBLE_DIR}")
    print("="*60)


if __name__ == "__main__":
    main()
