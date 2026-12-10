"""
ViT算法优化训练脚本（真实文物小样本专项）
基于论文标准ViT-B/16架构，加入小样本优化策略：
1. MixUp数据混合 + 强数据增强，降低过拟合
2. Warmup + 余弦退火学习率，替代固定步长调度
3. 三阶段逐层解冻微调，避免小样本下梯度破坏预训练权重
4. 标签平滑+权重衰减+梯度裁剪，校准置信度
"""
import json
import random
import sqlite3
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from PIL import Image
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms, models
from torchvision.models import ViT_B_16_Weights

# 路径配置
BASE_DIR = Path(__file__).resolve().parent.parent.parent
DB_PATH = BASE_DIR / "data" / "wenmai.db"
IMG_DIR = BASE_DIR / "frontend" / "public" / "patterns"
CHECKPOINT_DIR = BASE_DIR / "backend" / "ml" / "checkpoints"
CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)

SEED = 42
BATCH_SIZE = 8
VAL_RATIO = 0.2
IMAGE_SIZE = 224
WARMUP_EPOCHS = 3
STAGE1_EPOCHS = 20  # 仅训练分类头
STAGE2_EPOCHS = 15  # 微调最后2层
STAGE3_EPOCHS = 10  # 微调最后4层
random.seed(SEED)
np.random.seed(SEED)
torch.manual_seed(SEED)

NORMALIZE_MEAN = [0.485, 0.456, 0.406]
NORMALIZE_STD = [0.229, 0.224, 0.225]


def mixup_data(x, y, alpha=0.2):
    """MixUp数据混合，小样本防过拟合经典方案"""
    if alpha > 0:
        lam = np.random.beta(alpha, alpha)
    else:
        lam = 1
    batch_size = x.size(0)
    index = torch.randperm(batch_size).to(x.device)
    mixed_x = lam * x + (1 - lam) * x[index]
    y_a, y_b = y, y[index]
    return mixed_x, y_a, y_b, lam


def mixup_criterion(criterion, pred, y_a, y_b, lam):
    return lam * criterion(pred, y_a) + (1 - lam) * criterion(pred, y_b)


class PatternDataset(Dataset):
    def __init__(self, samples, label2idx, transform=None):
        self.samples = samples
        self.label2idx = label2idx
        self.transform = transform

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        img_id, label = self.samples[idx]
        img_path = IMG_DIR / f"{img_id}.jpg"
        with Image.open(img_path) as img:
            img = img.convert("RGB")
            if self.transform:
                img = self.transform(img)
        return img, self.label2idx[label]


def load_data():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT id, motif_type FROM patterns WHERE has_image=1")
    all_samples = cur.fetchall()
    conn.close()

    groups = {}
    for img_id, label in all_samples:
        if not (IMG_DIR / f"{img_id}.jpg").exists():
            continue
        groups.setdefault(label, []).append((img_id, label))

    labels = sorted(groups.keys())
    label2idx = {l: i for i, l in enumerate(labels)}
    idx2label = {i: l for l, i in label2idx.items()}

    train, val = [], []
    for label, g in groups.items():
        random.shuffle(g)
        vc = max(1, int(len(g) * VAL_RATIO))
        val.extend(g[:vc])
        train.extend(g[vc:])

    print(f"总样本：{len(all_samples)}，训练集：{len(train)}，验证集：{len(val)}，类别数：{len(labels)}")
    with open(CHECKPOINT_DIR / "vit_label_map.json", "w", encoding="utf-8") as f:
        json.dump({"label2idx": label2idx, "idx2label": idx2label}, f, ensure_ascii=False, indent=2)
    return train, val, label2idx


def get_transforms():
    train_tf = transforms.Compose([
        transforms.Resize(256),
        transforms.RandomResizedCrop(IMAGE_SIZE, scale=(0.7, 1.0)),
        transforms.RandomHorizontalFlip(0.5),
        transforms.RandomRotation(15),
        transforms.ColorJitter(0.2, 0.2, 0.15, 0.05),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
        transforms.RandomErasing(0.15),
    ])
    val_tf = transforms.Compose([
        transforms.Resize(256),
        transforms.CenterCrop(IMAGE_SIZE),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
    ])
    return train_tf, val_tf


def build_model(num_classes):
    weights = ViT_B_16_Weights.IMAGENET1K_V1
    model = models.vision_transformer.vit_b_16(weights=weights)
    # 先全冻结
    for p in model.parameters():
        p.requires_grad = False
    in_f = model.heads.head.in_features
    model.heads.head = nn.Linear(in_f, num_classes)
    return model


def run_stage(model, train_loader, val_loader, epochs, lr, device, stage_name, use_mixup=True):
    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    optimizer = optim.AdamW([p for p in model.parameters() if p.requires_grad],
                            lr=lr, weight_decay=0.05)
    total_steps = epochs * len(train_loader)
    scheduler = optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=total_steps)

    best_acc = 0.0
    for epoch in range(epochs):
        model.train()
        loss_sum, correct, total = 0, 0, 0
        for x, y in train_loader:
            x, y = x.to(device), y.to(device)
            if use_mixup and epoch > WARMUP_EPOCHS:
                x, y_a, y_b, lam = mixup_data(x, y)
                outputs = model(x)
                loss = mixup_criterion(criterion, outputs, y_a, y_b, lam)
            else:
                outputs = model(x)
                loss = criterion(outputs, y)

            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()

            loss_sum += loss.item() * x.size(0)
            correct += (outputs.argmax(1) == y).sum().item()
            total += y.size(0)

        # 验证
        model.eval()
        val_correct, val_total = 0, 0
        with torch.no_grad():
            for x, y in val_loader:
                x, y = x.to(device), y.to(device)
                val_correct += (model(x).argmax(1) == y).sum().item()
                val_total += y.size(0)
        val_acc = val_correct / val_total

        if (epoch+1) % 5 == 0 or epoch == 0:
            print(f"{stage_name} Epoch {epoch+1:02d} | 训练准确率 {correct/total:.4f} | 验证准确率 {val_acc:.4f}")
        if val_acc > best_acc:
            best_acc = val_acc
    return best_acc


def main():
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"设备：{device}，ViT-B/16 优化训练")
    train_samples, val_samples, label2idx = load_data()
    train_tf, val_tf = get_transforms()
    train_ds = PatternDataset(train_samples, label2idx, train_tf)
    val_ds = PatternDataset(val_samples, label2idx, val_tf)
    train_loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=BATCH_SIZE)

    model = build_model(len(label2idx)).to(device)
    global_best_acc = 0
    best_path = CHECKPOINT_DIR / "vit_b16_pattern.pth"

    # 阶段1：仅训练分类头
    print("\n=== 阶段1：训练分类头 ===")
    for p in model.heads.head.parameters():
        p.requires_grad = True
    acc1 = run_stage(model, train_loader, val_loader, STAGE1_EPOCHS, 1e-3, device, "阶段1")
    print(f"阶段1最佳验证准确率：{acc1:.4f}")
    global_best_acc = acc1
    torch.save({
        "model_type": "vit_b16",
        "model_state": model.state_dict(),
        "label2idx": label2idx,
        "best_acc": global_best_acc,
        "image_size": IMAGE_SIZE,
    }, best_path)

    # 阶段2：解冻最后2层
    print("\n=== 阶段2：微调最后2层Transformer ===")
    for p in model.encoder.layers[-2:].parameters():
        p.requires_grad = True
    acc2 = run_stage(model, train_loader, val_loader, STAGE2_EPOCHS, 2e-4, device, "阶段2")
    print(f"阶段2最佳验证准确率：{acc2:.4f}")
    if acc2 > global_best_acc:
        global_best_acc = acc2
        torch.save({
            "model_type": "vit_b16",
            "model_state": model.state_dict(),
            "label2idx": label2idx,
            "best_acc": global_best_acc,
            "image_size": IMAGE_SIZE,
        }, best_path)

    # 阶段3：解冻最后4层
    print("\n=== 阶段3：微调最后4层Transformer ===")
    for p in model.encoder.layers[-4:].parameters():
        p.requires_grad = True
    acc3 = run_stage(model, train_loader, val_loader, STAGE3_EPOCHS, 1e-4, device, "阶段3")
    print(f"阶段3最佳验证准确率：{acc3:.4f}")
    if acc3 > global_best_acc:
        global_best_acc = acc3
        torch.save({
            "model_type": "vit_b16",
            "model_state": model.state_dict(),
            "label2idx": label2idx,
            "best_acc": global_best_acc,
            "image_size": IMAGE_SIZE,
        }, best_path)

    print(f"\n优化训练完成，全局最佳验证准确率：{global_best_acc:.2%}，模型已保存")


if __name__ == "__main__":
    main()
