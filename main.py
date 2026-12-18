# -*- coding: utf-8 -*-
"""视频工作台 v2.6 — 统一启动入口。

双击 start.bat / start.vbs 或命令行: python main.py
"""
import os
import sys
import webbrowser
import threading
import time
import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if __name__ == "__main__" and os.path.isfile(os.path.join(BASE_DIR, ".drama-dev")):
    raise SystemExit("独立开发目录禁止启动或重启正式桌面服务，请使用开发预览。")
sys.path.insert(0, BASE_DIR)

# 确保 backend 包可导入
backend_dir = os.path.join(BASE_DIR, "backend")
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

# 统一版本号来源（backend/version.py）—— 直接按模块导入，避免触发 backend 包内 app/db 的初始化
try:
    import version as _version
except ImportError:
    _version = None
APP_TITLE = _version.APP_TITLE if _version else "视频工作台"

# 配置文件：与 backend/app.py 保持一致，统一以 config.yaml 为唯一配置源
CONFIG_YAML = os.path.join(backend_dir, "config.yaml")
DB_PATH = os.path.join(BASE_DIR, "data", "workbench.db")


def load_server_config():
    """从 config.yaml 读取 web 段（host/port/debug）。config.yaml 缺省时回退默认值。"""
    try:
        with open(CONFIG_YAML, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        web = cfg.get("web", {}) or {}
    except Exception:
        web = {}
    return {
        "host": web.get("host", "127.0.0.1"),
        "port": int(web.get("port", 8089)),
        "debug": bool(web.get("debug", False)),
    }


def open_browser_later(url, delay=2.5):
    """延迟打开浏览器。"""
    def _open():
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass
    threading.Thread(target=_open, daemon=True).start()


def check_dependencies():
    """检查关键依赖是否安装。"""
    missing = []
    for pkg_name, import_name in [
        ("flask", "flask"),
        ("numpy", "numpy"),
        ("opencv-python", "cv2"),
    ]:
        try:
            __import__(import_name)
        except ImportError:
            missing.append(pkg_name)

    if missing:
        print(f"\n⚠ 缺少依赖: {', '.join(missing)}")
        print(f"  请运行: pip install {' '.join(missing)}")
        print()
    return missing


def main():
    # 检查依赖
    missing = check_dependencies()

    # 导入应用（仅 app，不再经 config.py 的 JSON 配置）
    from backend.app import create_app

    srv = load_server_config()
    host, port, debug = srv["host"], srv["port"], srv["debug"]

    app = create_app()
    url = f"http://{host}:{port}/"

    # 延迟打开浏览器
    open_browser_later(url)

    print()
    print("=" * 60)
    print("  " + APP_TITLE)
    print("  📦 统一集成: 项目管理 + NAS同步 + 分集 + 质检")
    print("=" * 60)
    print(f"  🌐 访问地址: {url}")
    print(f"  📁 工作目录: {BASE_DIR}")
    print(f"  💾 数据库:   {DB_PATH}")
    print(f"  📝 配置文件: {CONFIG_YAML}")
    if missing:
        print(f"  ⚠  缺少依赖: {', '.join(missing)}")
    print("=" * 60)
    print("  按 Ctrl+C 退出")
    print()

    try:
        try:
            import waitress
            waitress.serve(app, host=host, port=port, threads=8)
        except ImportError:
            app.run(host=host, port=port, debug=debug, use_reloader=False)
    except KeyboardInterrupt:
        print("\n👋 已停止")


if __name__ == "__main__":
    main()
