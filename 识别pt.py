import torch
import os

def analyze_model(model_path):
    print("=" * 60)
    print("模型信息")
    print("=" * 60)
    print(f"文件路径: {model_path}")
    print(f"文件大小: {os.path.getsize(model_path) / (1024 * 1024):.2f} MB")

    try:
        checkpoint = torch.load(model_path, map_location="cpu", weights_only=False)

        print(f"checkpoint 类型: {type(checkpoint).__name__}")

        if isinstance(checkpoint, dict):
            print("checkpoint 是 dict")
            print(f"顶层 keys: {list(checkpoint.keys())}")
            epoch = checkpoint.get('epoch', 'N/A')
            best_fitness = checkpoint.get('best_fitness', 'N/A')
            date = checkpoint.get('date', 'N/A')
            args = checkpoint.get('train_args', checkpoint.get('args', {}))
            model_obj = checkpoint.get('model', None)
        else:
            print("checkpoint 直接是 model 对象")
            model_obj = checkpoint
            epoch = getattr(checkpoint, 'epoch', 'N/A')
            best_fitness = getattr(checkpoint, 'best_fitness', 'N/A')
            date = getattr(checkpoint, 'date', 'N/A')
            args = getattr(checkpoint, 'train_args', getattr(checkpoint, 'args', {}))

        print(f"epoch: {epoch}")
        print(f"best_fitness: {best_fitness}")
        print(f"训练日期: {date}")

        if model_obj is not None:
            model_type = type(model_obj).__name__
            print(f"\n模型类型: {model_type}")

            names = None
            if hasattr(model_obj, 'names'):
                names = model_obj.names
            elif hasattr(checkpoint, 'names'):
                names = checkpoint.names

            if names is not None:
                print(f"\n类别数量: {len(names)}")
                print("类别映射:")
                if isinstance(names, dict):
                    for k, v in names.items():
                        print(f"  {k}: {v}")
                elif isinstance(names, list):
                    for i, v in enumerate(names):
                        print(f"  {i}: {v}")
            else:
                print("\n未找到类别名称")

        if args and isinstance(args, dict):
            print(f"\n训练参数:")
            for k, v in args.items():
                print(f"  {k}: {v}")

    except Exception as e:
        print(f"\n加载模型失败: {type(e).__name__}: {e}")

    print("=" * 60)

base_dir = os.path.dirname(os.path.abspath(__file__))
model_files = [
    os.path.join(base_dir, "models", "best.pt"),
    os.path.join(base_dir, "models", "best(1).pt"),
]

for i, model_path in enumerate(model_files, 1):
    print(f"\n{'='*80}")
    print(f"  正在分析模型 {i}/{len(model_files)}")
    print(f"{'='*80}")
    if os.path.exists(model_path):
        analyze_model(model_path)
    else:
        print(f"错误: 文件不存在 - {model_path}")
