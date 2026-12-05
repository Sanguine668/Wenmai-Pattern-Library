"""
独立测试集泛化能力评估
"""
from pathlib import Path
from PIL import Image
from ml.inference import predict

TEST_DIR = Path(r"C:\Users\31924\DoubaoWork\chats\2026-11-29\new-chat\独立测试纹样数据集")

def main():
    total = 0
    correct = 0
    low_conf = 0
    details = []

    for class_dir in sorted(TEST_DIR.iterdir()):
        if not class_dir.is_dir():
            continue
        true_label = class_dir.name.replace("-", "/")
        for img_path in class_dir.glob("*.*"):
            img = Image.open(img_path)
            res = predict(img, top_k=1, use_tta=True)[0]
            pred_label = res["label"]
            conf = res["confidence"]
            is_correct = pred_label == true_label
            total += 1
            if is_correct:
                correct += 1
            if conf < 0.3:
                low_conf += 1
            details.append((img_path.name, true_label, pred_label, conf, is_correct))

    print("="*70)
    print("独立测试集（18张全新真实馆藏，未参与训练）评估结果")
    print(f"Top1准确率：{correct}/{total} = {correct/total:.2%}")
    print(f"低置信度（<30%）样本数：{low_conf}")
    print("-"*70)
    print(f"{'文件名':<20}{'真实标签':<12}{'预测标签':<12}{'置信度':<8}{'结果'}")
    for name, true, pred, conf, ok in details:
        status = "正确" if ok else "错误"
        print(f"{name:<20}{true:<12}{pred:<12}{conf:<8.2%}{status}")
    print("="*70)

if __name__ == "__main__":
    main()
