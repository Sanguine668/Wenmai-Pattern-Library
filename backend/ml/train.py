"""
纹样分类模型训练脚本：ResNet18 迁移学习
适配小样本纹样数据集（9类，55张图），CPU可运行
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
from torchvision.models import ResNet18_Weights
# 兼容不同版本枚举名
if not hasattr(ResNet18_Weights, "IMAGENET_V1"):
    ResNet18_Weights.IMAGENET_V1 = ResNet18_Weights.IMAGENET1K_V1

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

# ImageNet 预训练归一化参数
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

    # 保存标签映射
    with open(CHECKPOINT_DIR / "label_map.json", "w", encoding="utf-8") as f:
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


def build_model(num_classes):
    """加载预训练ResNet18，替换分类头"""
    model = models.resnet18(weights=ResNet18_Weights.IMAGENET_V1)
    # 冻结骨干网络参数，仅训练分类头
    for param in model.parameters():
        param.requires_grad = False
    in_features = model.fc.in_features
    model.fc = nn.Linear(in_features, num_classes)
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

    model = build_model(num_classes=len(label2idx)).to(device)
    criterion = nn.CrossEntropyLoss()
    optimizer = optim.Adam(model.fc.parameters(), lr=LR)
    scheduler = optim.lr_scheduler.StepLR(optimizer, step_size=10, gamma=0.5)

    best_acc = 0.0
    best_path = CHECKPOINT_DIR / "resnet18_pattern.pth"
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
                "model_state": model.state_dict(),
                "label2idx": label2idx,
                "best_acc": best_acc,
                "image_size": IMAGE_SIZE,
            }, best_path)
            print(f"  -> 保存最佳模型，当前最佳验证准确率 {best_acc:.4f}")

    # 微调最后一层卷积
    print("\n开始解冻最后一层卷积网络进行微调...")
    for param in model.layer4.parameters():
        param.requires_grad = True
    optimizer = optim.Adam([
        {"params": model.layer4.parameters(), "lr": LR * 0.1},
        {"params": model.fc.parameters(), "lr": LR * 0.1},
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
                "model_state": model.state_dict(),
                "label2idx": label2idx,
                "best_acc": best_acc,
                "image_size": IMAGE_SIZE,
            }, best_path)
            print(f"  -> 更新最佳模型，当前最佳验证准确率 {best_acc:.4f}")

    print(f"\n训练完成，最佳验证准确率：{best_acc:.2%}，模型保存至 {best_path}")


if __name__ == "__main__":
    main()
