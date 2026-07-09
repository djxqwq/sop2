"""通用 ROI 标注工具：在视频帧上框选区域，结果输出到控制台。

用法：
    python tools/calibrate_roi.py          # 从默认配置读视频源
    python tools/calibrate_roi.py <video_path>  # 指定视频文件

操作：
    D / →  — 前进1帧
    A / ←  — 后退1帧
    S      — 前进10帧
    W      — 后退10帧
    数字键 + Enter — 跳到指定帧
    左键拖拽 — 框选区域，松开后输入名称
    R      — 删除最后一个框
    Q / ESC — 退出，输出所有坐标
"""

import cv2
import yaml
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from core.config import get_default_config_path


class ROICalibrator:
    COLORS = [
        (0, 255, 0), (255, 0, 0), (0, 0, 255), (255, 255, 0),
        (255, 0, 255), (0, 255, 255), (128, 255, 0), (0, 128, 255),
        (255, 128, 0), (128, 0, 255),
    ]

    def __init__(self, cap):
        self.cap = cap
        self.total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.fps = cap.get(cv2.CAP_PROP_FPS)
        self.cur = 0
        self.frame = None
        self.regions = []  # [(name, [x1, y1, x2, y2], frame_number)]
        self.drawing = False
        self.start = None
        self.name_input = None  # None = not typing, "" = currently typing
        self.name_buf = ""

    def _load_frame(self, fn):
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, fn)
        ret, self.frame = self.cap.read()
        return ret

    def _draw(self):
        d = self.frame.copy()
        for i, (name, coords, fn) in enumerate(self.regions):
            x1, y1, x2, y2 = coords
            color = self.COLORS[i % len(self.COLORS)]
            cv2.rectangle(d, (x1, y1), (x2, y2), color, 2)
            label = f"{name} (#{fn})"
            cv2.putText(d, label, (x1, y1 - 5),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)

        info = f"Frame: {self.cur}/{self.total}  |  {self.cur/self.fps:.1f}s  |  已标注: {len(self.regions)}"
        cv2.putText(d, info, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 1)
        cv2.putText(d, "D前进 A后退 WS快进 数字跳转 拖拽框选 R删除 Q退出",
                    (10, d.shape[0] - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)

        # 名称输入时覆盖底部提示
        if self.name_input:
            cv2.putText(d, "输入名称，Enter确认", (10, d.shape[0] - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)

        cv2.imshow("ROI Calibrator", d)

    def mouse_callback(self, event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            if self.name_input:
                return
            self.drawing = True
            self.start = (x, y)
        elif event == cv2.EVENT_MOUSEMOVE:
            if self.drawing:
                d = self.frame.copy()
                self._draw()
                cv2.rectangle(d, self.start, (x, y), (0, 255, 0), 2)
                cv2.imshow("ROI Calibrator", d)
        elif event == cv2.EVENT_LBUTTONUP:
            if self.drawing:
                self.drawing = False
                x1, y1 = self.start
                x2, y2 = x, y
                if abs(x2 - x1) < 10 or abs(y2 - y1) < 10:
                    return
                # 进入名称输入模式
                self.name_input = [
                    min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)
                ]
                self.name_buf = ""
                self._draw_name_input()

    def _draw_name_input(self):
        d = self.frame.copy()
        self._draw()
        if self.name_input:
            x1, y1, x2, y2 = self.name_input
            cv2.rectangle(d, (x1, y1), (x2, y2), (0, 255, 0), 2)
        cv2.putText(d, f"输入名称: {self.name_buf}_", (10, d.shape[0] - 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1)
        cv2.putText(d, "Enter确认 ESC取消", (10, d.shape[0] - 15),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)
        cv2.imshow("ROI Calibrator", d)

    def run(self):
        self._load_frame(self.cur)
        cv2.namedWindow("ROI Calibrator")
        cv2.setMouseCallback("ROI Calibrator", self.mouse_callback)
        self._draw()

        print(f"总帧数: {self.total}, FPS: {self.fps}")
        print("拖拽鼠标框选区域，松开后输入名称。")

        jump_buf = ""
        while True:
            key = cv2.waitKey(1) & 0xFF

            # 名称输入模式
            if self.name_input is not None:
                if key in (27,):  # ESC 取消
                    self.name_input = None
                    self.name_buf = ""
                    self._draw()
                elif key in (13, 10):  # Enter 确认
                    if self.name_buf.strip():
                        self.regions.append((self.name_buf.strip(), self.name_input, self.cur))
                        print(f"  已标注: {self.name_buf.strip()} = {self.name_input} (帧 {self.cur})")
                    self.name_input = None
                    self.name_buf = ""
                    self._draw()
                elif key == 8:  # backspace
                    self.name_buf = self.name_buf[:-1]
                    self._draw_name_input()
                elif ord("a") <= key <= ord("z") or ord("0") <= key <= ord("9") or key == ord("_"):
                    self.name_buf += chr(key)
                    self._draw_name_input()
                elif ord("A") <= key <= ord("Z"):
                    self.name_buf += chr(key).lower()
                    self._draw_name_input()
                continue

            if key in (27, ord("q")):
                break
            elif key == ord("d") or key == 81:
                self.cur = min(self.cur + 1, self.total - 1)
                jump_buf = ""
                self._load_frame(self.cur)
                self._draw()
            elif key == ord("a") or key == 83:
                self.cur = max(self.cur - 1, 0)
                jump_buf = ""
                self._load_frame(self.cur)
                self._draw()
            elif key == ord("s"):
                self.cur = min(self.cur + 10, self.total - 1)
                jump_buf = ""
                self._load_frame(self.cur)
                self._draw()
            elif key == ord("w"):
                self.cur = max(self.cur - 10, 0)
                jump_buf = ""
                self._load_frame(self.cur)
                self._draw()
            elif key == ord("r") and self.regions:
                removed = self.regions.pop()
                print(f"  已删除: {removed[0]}")
                self._draw()
            elif key == 8:
                jump_buf = jump_buf[:-1]
                self._draw()
            elif ord("0") <= key <= ord("9"):
                jump_buf += str(key - ord("0"))
                self._draw()
            elif key in (13, 10) and jump_buf:
                target = min(int(jump_buf), self.total - 1)
                self.cur = target
                jump_buf = ""
                self._load_frame(self.cur)
                self._draw()

        self.print_results()
        cv2.destroyAllWindows()

    def print_results(self):
        if not self.regions:
            print("\n未标注任何区域。")
            return

        print("\n" + "=" * 60)
        print("标注结果（手动添加到配置文件）：")
        print("=" * 60)
        for name, coords, fn in self.regions:
            print(f"  {name}: {coords}")
        print("=" * 60)
        print("\n配置文件示例：")
        print("lid:")
        print("  lid_close_roi: [x1, y1, x2, y2]")
        print("  lid_open_roi: [x1, y1, x2, y2]")
        for name, coords, fn in self.regions:
            if "close" in name:
                print(f"  {name}: {coords}")
            elif "open" in name:
                print(f"  {name}: {coords}")


def main():
    config_path = sys.argv[1] if len(sys.argv) > 1 else str(get_default_config_path())
    video_source = sys.argv[2] if len(sys.argv) > 2 else None

    if video_source:
        src = video_source
    else:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        src = cfg.get("input", {}).get("source")

    if not src:
        print("错误：未指定视频源")
        sys.exit(1)

    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        print(f"错误：无法打开视频源: {src}")
        sys.exit(1)

    cal = ROICalibrator(cap)
    cal.run()
    cap.release()


if __name__ == "__main__":
    main()
