"""
集成模型全量数据集评估脚本
"""
from pathlib import Path
from PIL import Image
from ml.inference import predict

DATASET_DIR = Path(__file__).resolve().parent.parent.parent.parent / "真实文物纹样数据集"

def main():
    total = 0
    correct = 0
    low_conf = 0
    per_class = {}

    for class_dir in sorted(DATASET_DIR.iterdir()):
        if not class_dir.is_dir():
            continue
        # 兼容Windows目录名：将-替换为标签中的/
        label = class_dir.name.replace("-", "/")
        class_total = 0
        class_correct = 0

        for img_path in class_dir.glob("*.*"):
            if img_path.suffix.lower() not in [".jpg", ".jpeg", ".png", ".webp"]:
                continue
            img = Image.open(img_path)
            results = predict(img, top_k=1, use_tta=True)
            pred = results[0]["label"]
            conf = results[0]["confidence"]

            total += 1
            class_total += 1
            if pred == label:
                correct += 1
                class_correct += 1
            if conf < 0.3:
                low_conf += 1

        per_class[label] = (class_correct, class_total)

    print("="*50)
    print(f"5折ViT集成模型全量评估结果：")
    print(f"总样本数：{total}")
    print(f"Top1准确率：{correct/total:.2%}")
    print(f"低置信度（<30%）样本数：{low_conf}")
    print("-"*50)
    print("各类别准确率：")
    for label, (c, t) in per_class.items():
        print(f"  {label}: {c}/{t} = {c/t:.2%}")
    print("="*50)

if __name__ == "__main__":
    main()
