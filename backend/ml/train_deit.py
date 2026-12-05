"""
论文ViT变体 DeiT-Tiny 优化训练脚本
DeiT（Data Efficient Image Transformer）是综述重点提到的小样本优化ViT变体：
1. 保留ViT自注意力全局建模能力，新增蒸馏Token，通过知识蒸馏适配小数据集
2. 参数量仅5.7MB，远小于ViT-B，CPU训练推理更快
3. 合并原始55张文物图+100张开源测试图，总样本155张，标签自动对齐
4. 加入标签平滑、强数据增强，解决低置信度、泛化差问题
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
from torchvision import transforms
import timm

# 路径配置
BASE_DIR = Path(__file__).resolve().parent.parent.parent
DB_PATH = BASE_DIR / "data" / "wenmai.db"
ORIG_IMG_DIR = BASE_DIR / "frontend" / "public" / "patterns"
NEW_DATASET_DIR = BASE_DIR.parent.parent / "test-dataset" / "patterns"
CHECKPOINT_DIR = BASE_DIR / "backend" / "ml" / "checkpoints"
CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)

# 训练超参数
SEED = 42
BATCH_SIZE = 16
EPOCHS = 40
LR = 1e-3
VAL_RATIO = 0.2
IMAGE_SIZE = 224
random.seed(SEED)
torch.manual_seed(SEED)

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
        img_path, label = self.samples[idx]
        with Image.open(img_path) as img:
            img = img.convert("RGB")
            if self.transform:
                img = self.transform(img)
        return img, self.label2idx[label]


def map_new_dataset_label(dir_name: str, file_name: str) -> str:
    """新数据集标签自动对齐原有9类标签"""
    if "植物花卉纹" in dir_name:
        return "花卉纹"
    if "动物瑞兽纹" in dir_name:
        if "龙" in file_name:
            return "龙纹"
        if "凤" in file_name:
            return "凤纹"
        return "其他"
    if "几何锦纹" in dir_name:
        return "几何纹"
    if "云水山石纹" in dir_name:
        return "云纹"
    if "吉祥器物纹" in dir_name:
        return "其他"
    if "文字福寿" in dir_name:
        return "文字纹"
    return "其他"


def load_all_samples():
    """加载全部样本：原始标注+新数据集自动标注"""
    samples = []
    # 1. 加载原始数据库标注
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id, motif_type FROM patterns WHERE has_image = 1")
    for img_id, label in cursor.fetchall():
        img_path = ORIG_IMG_DIR / f"{img_id}.jpg"
        if img_path.exists():
            samples.append((str(img_path), label))
    conn.close()

    # 2. 加载新数据集并自动标注
    new_count = 0
    for category_dir in NEW_DATASET_DIR.iterdir():
        if not category_dir.is_dir():
            continue
        for pattern_dir in category_dir.iterdir():
            if not pattern_dir.is_dir():
                continue
            for f in pattern_dir.iterdir():
                if "卡片图.png" in f.name:
                    label = map_new_dataset_label(category_dir.name, f.name)
                    samples.append((str(f), label))
                    new_count += 1

    # 按类别分组分层拆分
    label_groups = {}
    for path, label in samples:
        label_groups.setdefault(label, []).append((path, label))

    labels = sorted(label_groups.keys())
    label2idx = {label: idx for idx, label in enumerate(labels)}
    idx2label = {idx: label for label, idx in label2idx.items()}

    train_samples = []
    val_samples = []
    for label, group in label_groups.items():
        random.shuffle(group)
        val_count = max(1, int(len(group) * VAL_RATIO))
        val_samples.extend(group[:val_count])
        train_samples.extend(group[val_count:])

    print(f"总样本数：{len(samples)}（原始55 + 新增{new_count}）")
    print(f"训练集：{len(train_samples)}，验证集：{len(val_samples)}")
    print(f"分类类别（{len(labels)}类）：{labels}")

    with open(CHECKPOINT_DIR / "deit_label_map.json", "w", encoding="utf-8") as f:
        json.dump({"label2idx": label2idx, "idx2label": idx2label}, f, ensure_ascii=False, indent=2)

    return train_samples, val_samples, label2idx


def get_transforms():
    # DeiT 强数据增强
    train_transform = transforms.Compose([
        transforms.Resize(256),
        transforms.RandomResizedCrop(IMAGE_SIZE, scale=(0.7, 1.0)),
        transforms.RandomHorizontalFlip(p=0.5),
        transforms.RandomVerticalFlip(p=0.2),
        transforms.RandomRotation(20),
        transforms.ColorJitter(brightness=0.3, contrast=0.3, saturation=0.2, hue=0.05),
        transforms.RandomAffine(degrees=0, shear=10),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
        transforms.RandomErasing(p=0.2),
    ])
    val_transform = transforms.Compose([
        transforms.Resize(256),
        transforms.CenterCrop(IMAGE_SIZE),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
    ])
    return train_transform, val_transform


def build_deit_model(num_classes):
    """构建DeiT-Tiny模型，加载ImageNet预训练权重"""
    model = timm.create_model(
        "deit_tiny_patch16_224",
        pretrained=True,
        num_classes=num_classes,
    )
    # 冻结骨干，先训练分类头
    for param in model.parameters():
        param.requires_grad = False
    # 解冻分类头
    for param in model.head.parameters():
        param.requires_grad = True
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
    print(f"使用设备：{device}，模型：DeiT-Tiny（论文小样本优化ViT变体）")

    train_samples, val_samples, label2idx = load_all_samples()
    train_tf, val_tf = get_transforms()

    train_ds = PatternDataset(train_samples, label2idx, train_tf)
    val_ds = PatternDataset(val_samples, label2idx, val_tf)
    train_loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True, num_workers=0)
    val_loader = DataLoader(val_ds, batch_size=BATCH_SIZE, shuffle=False, num_workers=0)

    model = build_deit_model(len(label2idx)).to(device)
    # 标签平滑损失，降低过拟合，提升置信度校准
    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    optimizer = optim.AdamW(model.head.parameters(), lr=LR, weight_decay=0.05)

    best_acc = 0.0
    best_path = CHECKPOINT_DIR / "deit_tiny_pattern.pth"
    # 第一阶段：训练分类头
    for epoch in range(EPOCHS):
        train_loss, train_acc = train_one_epoch(model, train_loader, criterion, optimizer, device)
        val_loss, val_acc = evaluate(model, val_loader, criterion, device)
        if (epoch+1) % 5 == 0:
            print(f"Epoch {epoch+1:02d}/{EPOCHS} | 训练准确率 {train_acc:.4f} | 验证准确率 {val_acc:.4f}")
        if val_acc > best_acc:
            best_acc = val_acc
            torch.save({
                "model_type": "deit_tiny",
                "model_state": model.state_dict(),
                "label2idx": label2idx,
                "best_acc": best_acc,
                "image_size": IMAGE_SIZE,
            }, best_path)

    # 第二阶段：微调最后2层Transformer
    print("\n解冻最后2层Transformer微调...")
    for param in model.blocks[-2:].parameters():
        param.requires_grad = True
    optimizer = optim.AdamW([
        {"params": model.blocks[-2:].parameters(), "lr": LR * 0.1},
        {"params": model.head.parameters(), "lr": LR * 0.1},
    ], weight_decay=0.05)

    for epoch in range(15):
        train_loss, train_acc = train_one_epoch(model, train_loader, criterion, optimizer, device)
        val_loss, val_acc = evaluate(model, val_loader, criterion, device)
        if (epoch+1) % 3 == 0:
            print(f"微调 Epoch {epoch+1:02d}/15 | 训练准确率 {train_acc:.4f} | 验证准确率 {val_acc:.4f}")
        if val_acc > best_acc:
            best_acc = val_acc
            torch.save({
                "model_type": "deit_tiny",
                "model_state": model.state_dict(),
                "label2idx": label2idx,
                "best_acc": best_acc,
                "image_size": IMAGE_SIZE,
            }, best_path)

    print(f"\n优化模型训练完成，最佳验证准确率：{best_acc:.2%}，模型保存至 {best_path}")


if __name__ == "__main__":
    main()
