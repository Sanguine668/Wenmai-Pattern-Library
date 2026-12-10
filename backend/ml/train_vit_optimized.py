"""
优化版ViT-B/16训练脚本：基于本地已缓存预训练权重
扩充100张新样本，加入标签平滑、强正则化，解决低置信度泛化问题，无需联网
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
ORIG_IMG_DIR = BASE_DIR / "frontend" / "public" / "patterns"
NEW_DATASET_DIR = BASE_DIR.parent.parent / "test-dataset" / "patterns"
CHECKPOINT_DIR = BASE_DIR / "backend" / "ml" / "checkpoints"
CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)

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


def map_new_label(dir_name, file_name):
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


def load_samples():
    samples = []
    # 原始样本
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT id, motif_type FROM patterns WHERE has_image=1")
    for img_id, label in cur.fetchall():
        p = ORIG_IMG_DIR / f"{img_id}.jpg"
        if p.exists():
            samples.append((str(p), label))
    conn.close()

    # 新样本
    new_cnt = 0
    for cat_dir in NEW_DATASET_DIR.iterdir():
        if not cat_dir.is_dir():
            continue
        for pat_dir in cat_dir.iterdir():
            if not pat_dir.is_dir():
                continue
            for f in pat_dir.iterdir():
                if "卡片图.png" in f.name:
                    label = map_new_label(cat_dir.name, f.name)
                    samples.append((str(f), label))
                    new_cnt += 1

    groups = {}
    for p, l in samples:
        groups.setdefault(l, []).append((p, l))
    labels = sorted(groups.keys())
    label2idx = {l:i for i,l in enumerate(labels)}
    idx2label = {i:l for l,i in label2idx.items()}

    train, val = [], []
    for l, g in groups.items():
        random.shuffle(g)
        vc = max(1, int(len(g)*VAL_RATIO))
        val.extend(g[:vc])
        train.extend(g[vc:])

    print(f"总样本：{len(samples)}（原始55+新增{new_cnt}），训练：{len(train)}，验证：{len(val)}")
    print(f"类别：{labels}")
    with open(CHECKPOINT_DIR/"vit_label_map.json", "w", encoding="utf-8") as f:
        json.dump({"label2idx":label2idx, "idx2label":idx2label}, f, ensure_ascii=False, indent=2)
    return train, val, label2idx


def get_transforms():
    train_tf = transforms.Compose([
        transforms.Resize(256),
        transforms.RandomResizedCrop(IMAGE_SIZE, scale=(0.7,1.0)),
        transforms.RandomHorizontalFlip(0.5),
        transforms.RandomVerticalFlip(0.2),
        transforms.RandomRotation(20),
        transforms.ColorJitter(0.3,0.3,0.2,0.05),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
        transforms.RandomErasing(0.2),
    ])
    val_tf = transforms.Compose([
        transforms.Resize(256),
        transforms.CenterCrop(IMAGE_SIZE),
        transforms.ToTensor(),
        transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD),
    ])
    return train_tf, val_tf


def build_model(num_classes):
    # 本地已缓存权重，无需联网
    weights = ViT_B_16_Weights.IMAGENET1K_V1
    model = models.vision_transformer.vit_b_16(weights=weights)
    for p in model.parameters():
        p.requires_grad = False
    in_f = model.heads.head.in_features
    model.heads.head = nn.Linear(in_f, num_classes)
    return model


def train_epoch(model, loader, crit, opt, device):
    model.train()
    loss_sum, correct, total = 0,0,0
    for x,y in loader:
        x,y = x.to(device), y.to(device)
        opt.zero_grad()
        out = model(x)
        loss = crit(out,y)
        loss.backward()
        opt.step()
        loss_sum += loss.item()*x.size(0)
        correct += (out.argmax(1)==y).sum().item()
        total += y.size(0)
    return loss_sum/total, correct/total


@torch.no_grad()
def eval_model(model, loader, crit, device):
    model.eval()
    loss_sum, correct, total =0,0,0
    for x,y in loader:
        x,y = x.to(device), y.to(device)
        out = model(x)
        loss = crit(out,y)
        loss_sum += loss.item()*x.size(0)
        correct += (out.argmax(1)==y).sum().item()
        total += y.size(0)
    return loss_sum/total, correct/total


def main():
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"设备：{device}，优化版ViT-B/16")
    train, val, label2idx = load_samples()
    train_tf, val_tf = get_transforms()
    train_ds = PatternDataset(train, label2idx, train_tf)
    val_ds = PatternDataset(val, label2idx, val_tf)
    train_loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=BATCH_SIZE)

    model = build_model(len(label2idx)).to(device)
    # 标签平滑，校准置信度
    crit = nn.CrossEntropyLoss(label_smoothing=0.1)
    opt = optim.AdamW(model.heads.head.parameters(), lr=LR, weight_decay=0.05)

    best_acc = 0
    best_path = CHECKPOINT_DIR/"vit_b16_pattern.pth"
    for epoch in range(EPOCHS):
        tl, ta = train_epoch(model, train_loader, crit, opt, device)
        vl, va = eval_model(model, val_loader, crit, device)
        if (epoch+1)%5==0:
            print(f"Epoch {epoch+1} | 训练准确率 {ta:.4f} | 验证准确率 {va:.4f}")
        if va > best_acc:
            best_acc = va
            torch.save({
                "model_type":"vit_b16",
                "model_state":model.state_dict(),
                "label2idx":label2idx,
                "best_acc":best_acc,
                "image_size":IMAGE_SIZE,
            }, best_path)

    # 微调最后2层
    print("\n微调最后2层Transformer...")
    for p in model.encoder.layers[-2:].parameters():
        p.requires_grad = True
    opt = optim.AdamW([
        {"params":model.encoder.layers[-2:].parameters(), "lr":LR*0.1},
        {"params":model.heads.head.parameters(), "lr":LR*0.1},
    ], weight_decay=0.05)
    for epoch in range(15):
        tl, ta = train_epoch(model, train_loader, crit, opt, device)
        vl, va = eval_model(model, val_loader, crit, device)
        if (epoch+1)%3==0:
            print(f"微调 {epoch+1} | 训练准确率 {ta:.4f} | 验证准确率 {va:.4f}")
        if va > best_acc:
            best_acc = va
            torch.save({
                "model_type":"vit_b16",
                "model_state":model.state_dict(),
                "label2idx":label2idx,
                "best_acc":best_acc,
                "image_size":IMAGE_SIZE,
            }, best_path)

    print(f"\n优化训练完成，最佳验证准确率：{best_acc:.2%}，模型已保存")


if __name__ == "__main__":
    main()
