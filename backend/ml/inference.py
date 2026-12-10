"""
纹样分类模型推理模块：默认使用ViT-B/16五折集成（全局自注意力建模）
保留ResNet18集成作为回退；内置TTA测试时增强，多模型+多视角概率融合。
"""
import json
import threading
from pathlib import Path

import torch
import torch.nn.functional as F
from PIL import Image
from torchvision import transforms, models

CHECKPOINT_DIR = Path(__file__).resolve().parent / "checkpoints"
VIT_V2_DIR = CHECKPOINT_DIR / "vit_ensemble_v2"
VIT_V2_PARTIAL_DIR = CHECKPOINT_DIR / "vit_ensemble_v2_partial"
RESNET_ALL_DIR = CHECKPOINT_DIR / "resnet_all"
RESNET_ENSEMBLE_DIR = CHECKPOINT_DIR / "resnet_ensemble"
VIT_ENSEMBLE_DIR = CHECKPOINT_DIR / "ensemble"
VIT_MODEL_PATH = CHECKPOINT_DIR / "vit_b16_pattern.pth"
VIT_LABEL_PATH = CHECKPOINT_DIR / "vit_label_map.json"

NORMALIZE_MEAN = [0.485, 0.456, 0.406]
NORMALIZE_STD = [0.229, 0.224, 0.225]

_models = None
_idx2label = None
_base_transform = None
_tta_transforms = None
_model_name = None
_lock = threading.Lock()
_device = torch.device("cuda" if torch.cuda.is_available() else "cpu")


def _build_model(arch, num_classes):
    if arch == "resnet18":
        model = models.resnet18(weights=None)
        model.fc = torch.nn.Linear(model.fc.in_features, num_classes)
    else:
        model = models.vision_transformer.vit_b_16(weights=None)
        model.heads.head = torch.nn.Linear(model.heads.head.in_features, num_classes)
    return model


def _load_models():
    global _models, _idx2label, _base_transform, _tta_transforms, _model_name
    if _models is not None:
        return

    with _lock:
        if _models is not None:
            return

        # 优先级：1194张ViT五折 > 1194张ViT部分折(已验证) > 旧ViT五折 > ResNet18 > ViT单模型
        # 优先使用全资源库训练的 ResNet18；再回退到 54 图 ViT 五折
        if RESNET_ALL_DIR.exists() and (RESNET_ALL_DIR / "fold_0.pth").exists() \
                and (RESNET_ALL_DIR / "label_map.json").exists():
            arch = "resnet18"
            model_paths = [RESNET_ALL_DIR / "fold_0.pth"]
            label_path = RESNET_ALL_DIR / "label_map.json"
        elif VIT_V2_DIR.exists() and len(list(VIT_V2_DIR.glob("fold_*.pth"))) == 5 \
                and (VIT_V2_DIR / "label_map.json").exists():
            arch = "vit_b16"
            model_paths = sorted(VIT_V2_DIR.glob("fold_*.pth"))[:1]
            label_path = VIT_V2_DIR / "label_map.json"
        elif VIT_V2_PARTIAL_DIR.exists() and len(list(VIT_V2_PARTIAL_DIR.glob("fold_*.pth"))) >= 1 \
                and (VIT_V2_PARTIAL_DIR / "label_map.json").exists():
            arch = "vit_b16"
            model_paths = sorted(VIT_V2_PARTIAL_DIR.glob("fold_*.pth"))
            label_path = VIT_V2_PARTIAL_DIR / "label_map.json"
        elif VIT_ENSEMBLE_DIR.exists() and len(list(VIT_ENSEMBLE_DIR.glob("fold_*.pth"))) == 5 \
                and (VIT_ENSEMBLE_DIR / "label_map.json").exists():
            arch = "vit_b16"
            model_paths = sorted(VIT_ENSEMBLE_DIR.glob("fold_*.pth"))
            label_path = VIT_ENSEMBLE_DIR / "label_map.json"
        elif RESNET_ENSEMBLE_DIR.exists() and len(list(RESNET_ENSEMBLE_DIR.glob("fold_*.pth"))) >= 1 \
                and (RESNET_ENSEMBLE_DIR / "label_map.json").exists():
            arch = "resnet18"
            model_paths = sorted(RESNET_ENSEMBLE_DIR.glob("fold_*.pth"))
            label_path = RESNET_ENSEMBLE_DIR / "label_map.json"
        elif VIT_MODEL_PATH.exists() and VIT_LABEL_PATH.exists():
            arch = "vit_b16"
            model_paths = [VIT_MODEL_PATH]
            label_path = VIT_LABEL_PATH
        else:
            raise FileNotFoundError("分类模型文件不存在，请先运行训练脚本")

        with open(label_path, "r", encoding="utf-8") as f:
            label_data = json.load(f)
        _idx2label = {int(k): v for k, v in label_data["idx2label"].items()}
        num_classes = len(_idx2label)

        loaded_models = []
        for mp in model_paths:
            model = _build_model(arch, num_classes)
            checkpoint = torch.load(mp, map_location=_device, weights_only=False)
            state_dict = checkpoint["model_state"] if isinstance(checkpoint, dict) and "model_state" in checkpoint else checkpoint
            model.load_state_dict(state_dict)
            model.to(_device)
            model.eval()
            loaded_models.append(model)

        _models = loaded_models
        _model_name = f"{arch}_ensemble_x{len(loaded_models)}"

        normalize = transforms.Normalize(NORMALIZE_MEAN, NORMALIZE_STD)
        _tta_transforms = [
            transforms.Compose([transforms.Resize(256), transforms.CenterCrop(224), transforms.ToTensor(), normalize]),
            transforms.Compose([transforms.Resize(256), transforms.CenterCrop(224), transforms.RandomHorizontalFlip(p=1.0), transforms.ToTensor(), normalize]),
            transforms.Compose([transforms.Resize(240), transforms.CenterCrop(224), transforms.ToTensor(), normalize]),
            transforms.Compose([transforms.Resize(272), transforms.CenterCrop(224), transforms.ToTensor(), normalize]),
        ]
        _base_transform = _tta_transforms[0]


@torch.no_grad()
def predict(image: Image.Image, top_k: int = 3, use_tta: bool = True) -> list[dict]:
    _load_models()
    img = image.convert("RGB")
    total_probs = None

    if use_tta:
        for model in _models:
            for tf in _tta_transforms:
                x = tf(img).unsqueeze(0).to(_device)
                p = F.softmax(model(x), dim=1)
                total_probs = p if total_probs is None else total_probs + p
        avg_probs = total_probs / (len(_models) * len(_tta_transforms))
    else:
        for model in _models:
            x = _base_transform(img).unsqueeze(0).to(_device)
            p = F.softmax(model(x), dim=1)
            total_probs = p if total_probs is None else total_probs + p
        avg_probs = total_probs / len(_models)

    probabilities = avg_probs.squeeze(0)
    top_probs, top_indices = torch.topk(probabilities, k=min(top_k, len(_idx2label)))
    results = []
    for prob, idx in zip(top_probs.tolist(), top_indices.tolist()):
        results.append({
            "label": _idx2label[idx],
            "confidence": round(float(prob), 4),
        })
    return results


def model_available() -> bool:
    resnet_all_ok = RESNET_ALL_DIR.exists() and (RESNET_ALL_DIR / "fold_0.pth").exists() \
        and (RESNET_ALL_DIR / "label_map.json").exists()
    vit_v2_ok = VIT_V2_DIR.exists() and len(list(VIT_V2_DIR.glob("fold_*.pth"))) == 5 \
        and (VIT_V2_DIR / "label_map.json").exists()
    vit_ensemble_ok = VIT_ENSEMBLE_DIR.exists() and len(list(VIT_ENSEMBLE_DIR.glob("fold_*.pth"))) == 5
    resnet_ok = RESNET_ENSEMBLE_DIR.exists() and len(list(RESNET_ENSEMBLE_DIR.glob("fold_*.pth"))) >= 1
    vit_single_ok = VIT_MODEL_PATH.exists() and VIT_LABEL_PATH.exists()
    return resnet_all_ok or vit_v2_ok or vit_ensemble_ok or resnet_ok or vit_single_ok


def release_models() -> None:
    """释放识别模型，避免与 SD-Turbo / 壁纸渲染同时占用内存。"""
    global _models, _idx2label, _base_transform, _tta_transforms, _model_name
    _models = None
    _idx2label = None
    _base_transform = None
    _tta_transforms = None
    _model_name = None
    try:
        import gc

        gc.collect()
    except Exception:
        pass


def current_model_name() -> str:
    _load_models()
    return _model_name
