"""纹样图像识别机器学习模块"""
from .inference import predict, model_available, current_model_name

__all__ = ["predict", "model_available", "current_model_name"]
