"""
论文标准 Vision Transformer (ViT-B/16) 纹样分类训练脚本
完全对应《面向图像分类的 Vision Transformer 研究综述》核心架构：
1. Patch切分：将224x224图像切分为16x16图像块，共196个patch
2. 线性嵌入 + 可学习位置编码 + 分类token
3. 12层Transformer编码器：多头自注意力(MSA) + 层归一化 + 残差连接 + MLP前馈网络
4. 基于ImageNet预训练权重迁移学习，适配9类纹样小样本分类
"""
import json
import random
import sqlite3
from pathlib import Path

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

# 训练超参数
SEED = 42
BATCH_SIZE = 8
EPOCHS = 30
LR = 1e-3
VAL_RATIO = 0.2
IMAGE_SIZE = 224
random.seed(SEED)
torch.manual_seed(SEED)

# ViT 预训练归一化参数（与ImageNet预训练一致）
NORMALIZE_MEAN = [0.485, 0.456, 0.406]
NORMALIZE_STD = [0.229, 0.224, 0.225]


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
    """从数据库加载标注，分层拆分训练/验证集"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id, motif_type FROM patterns WHERE has_image = 1")
    all_samples = cursor.fetchall()
    conn.close()

    # 按类别分组
    label_groups = {}
    for img_id, label in all_samples:
        if not (IMG_DIR / f"{img_id}.jpg").exists():
            continue
        label_groups.setdefault(label, []).append((img_id, label))

    labels = sorted(label_groups.keys())
    label2idx = {label: idx for idx, label in enumerate(labels)}
    idx2label = {idx: label for label, idx in label2idx.items()}

    train_samples = []
    val_samples = []
    for label, samples in label_groups.items():
        random.shuffle(samples)
        val_count = max(1, int(len(samples) * VAL_RATIO))
        val_samples.extend(samples[:val_count])
        train_samples.extend(samples[val_count:])

    print(f"总样本数：{len(all_samples)}，训练集：{len(train_samples)}，验证集：{len(val_samples)}")
    print(f"分类类别（{len(labels)}类）：{labels}")
    print("="*60)
    print("ViT-B/16 论文核心结构参数：")
    print(f"  Patch大小：16x16，输入图像尺寸：{IMAGE_SIZE}x{IMAGE_SIZE}")
    print(f"  Patch序列长度：{(IMAGE_SIZE//16)**2} + 1个分类Token")
    print(f"  Transformer编码器层数：12，注意力头数：12，嵌入维度：768")
    print("="*60)

    # 保存标签映射
    with open(CHECKPOINT_DIR / "vit_label_map.json", "w", encoding="utf-8") as f:
        json.dump({"label2idx": label2idx, "idx2label": idx2label}, f, ensure_ascii=False, indent=2)

    return train_samples, val_samples, label2idx


def get_transforms():
    train_transform = transforms.Compose([
        transforms.Resize(256),
        transforms.RandomResizedCrop(IMAGE_SIZE, scale=(0.8, 1.0)),
        transforms.RandomHorizontalFlip(p=0.5),
        transforms.RandomRotation(15),
        transforms.ColorJitter(brightness=0.2, contrast=0.2, saturation=0.1),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
    ])
    val_transform = transforms.Compose([
        transforms.Resize(256),
        transforms.CenterCrop(IMAGE_SIZE),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
    ])
    return train_transform, val_transform


def build_vit_model(num_classes):
    """
    构建论文标准ViT-B/16模型，加载ImageNet预训练权重
    冻结骨干Transformer，仅训练最终分类头
    """
    # 兼容不同torchvision版本权重枚举
    if hasattr(ViT_B_16_Weights, "IMAGENET1K_V1"):
        weights = ViT_B_16_Weights.IMAGENET1K_V1
    else:
        weights = ViT_B_16_Weights.IMAGENET_V1
    model = models.vision_transformer.vit_b_16(weights=weights)

    # 冻结整个ViT骨干（patch嵌入、Transformer编码器所有层）
    for param in model.parameters():
        param.requires_grad = False

    # 替换最终分类头，对应论文MLP Head
    in_features = model.heads.head.in_features
    model.heads.head = nn.Linear(in_features, num_classes)
    return model


def train_one_epoch(model, loader, criterion, optimizer, device):
    model.train()
    total_loss = 0.0
    correct = 0
    total = 0
    for imgs, labels in loader:
        imgs, labels = imgs.to(device), labels.to(device)
        optimizer.zero_grad()
        outputs = model(imgs)
        loss = criterion(outputs, labels)
        loss.backward()
        optimizer.step()

        total_loss += loss.item() * imgs.size(0)
        _, preds = torch.max(outputs, 1)
        correct += (preds == labels).sum().item()
        total += labels.size(0)
    return total_loss / total, correct / total


@torch.no_grad()
def evaluate(model, loader, criterion, device):
    model.eval()
    total_loss = 0.0
    correct = 0
    total = 0
    for imgs, labels in loader:
        imgs, labels = imgs.to(device), labels.to(device)
        outputs = model(imgs)
        loss = criterion(outputs, labels)

        total_loss += loss.item() * imgs.size(0)
        _, preds = torch.max(outputs, 1)
        correct += (preds == labels).sum().item()
        total += labels.size(0)
    return total_loss / total, correct / total


def main():
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"使用设备：{device}")

    train_samples, val_samples, label2idx = load_data()
    train_tf, val_tf = get_transforms()

    train_ds = PatternDataset(train_samples, label2idx, train_tf)
    val_ds = PatternDataset(val_samples, label2idx, val_tf)
    train_loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True, num_workers=0)
    val_loader = DataLoader(val_ds, batch_size=BATCH_SIZE, shuffle=False, num_workers=0)

    model = build_vit_model(num_classes=len(label2idx)).to(device)
    criterion = nn.CrossEntropyLoss()
    # 仅优化分类头参数
    optimizer = optim.Adam(model.heads.head.parameters(), lr=LR)
    scheduler = optim.lr_scheduler.StepLR(optimizer, step_size=10, gamma=0.5)

    best_acc = 0.0
    best_path = CHECKPOINT_DIR / "vit_b16_pattern.pth"
    for epoch in range(EPOCHS):
        train_loss, train_acc = train_one_epoch(model, train_loader, criterion, optimizer, device)
        val_loss, val_acc = evaluate(model, val_loader, criterion, device)
        scheduler.step()

        print(f"Epoch {epoch+1:02d}/{EPOCHS:02d} | "
              f"训练损失 {train_loss:.4f} 准确率 {train_acc:.4f} | "
              f"验证损失 {val_loss:.4f} 准确率 {val_acc:.4f}")

        if val_acc > best_acc:
            best_acc = val_acc
            torch.save({
                "model_type": "vit_b16",
                "model_state": model.state_dict(),
                "label2idx": label2idx,
                "best_acc": best_acc,
                "image_size": IMAGE_SIZE,
                "patch_size": 16,
                "num_heads": 12,
                "num_layers": 12,
            }, best_path)
            print(f"  -> 保存最佳ViT模型，当前最佳验证准确率 {best_acc:.4f}")

    # 微调最后2层Transformer编码器，对应论文下游任务微调方案
    print("\n开始解冻最后2层Transformer编码器进行微调...")
    for param in model.encoder.layers[-2:].parameters():
        param.requires_grad = True
    optimizer = optim.Adam([
        {"params": model.encoder.layers[-2:].parameters(), "lr": LR * 0.1},
        {"params": model.heads.head.parameters(), "lr": LR * 0.1},
    ])
    for epoch in range(10):
        train_loss, train_acc = train_one_epoch(model, train_loader, criterion, optimizer, device)
        val_loss, val_acc = evaluate(model, val_loader, criterion, device)
        print(f"微调 Epoch {epoch+1:02d}/10 | "
              f"训练损失 {train_loss:.4f} 准确率 {train_acc:.4f} | "
              f"验证损失 {val_loss:.4f} 准确率 {val_acc:.4f}")
        if val_acc > best_acc:
            best_acc = val_acc
            torch.save({
                "model_type": "vit_b16",
                "model_state": model.state_dict(),
                "label2idx": label2idx,
                "best_acc": best_acc,
                "image_size": IMAGE_SIZE,
                "patch_size": 16,
                "num_heads": 12,
                "num_layers": 12,
            }, best_path)
            print(f"  -> 更新最佳ViT模型，当前最佳验证准确率 {best_acc:.4f}")

    print(f"\nViT模型训练完成，最佳验证准确率：{best_acc:.2%}，模型保存至 {best_path}")


if __name__ == "__main__":
    main()
