"""桌面通知绘制与提示音合成，无窗口、网络或配置写入。"""
from math import cos, exp, pi, sin
import struct


# 每个音符依次为频率、起音延迟、时长（毫秒）、相对力度。尾音重叠而非依次硬切。
TONES = {
    "mist_qa": [(659, 0, 260, .62), (988, 106, 395, .74)],
    "mist_deliver": [(494, 0, 315, .56), (740, 90, 345, .62), (880, 201, 410, .65)],
    "mist_delivery": [(440, 0, 550, .48), (554, 75, 510, .42), (659, 161, 478, .52), (880, 256, 544, .68)],
    "mist_sync": [(587, 0, 146, .69), (784, 87, 190, .65)],
    "mist_done": [(523, 0, 342, .56), (659, 126, 422, .72)],
    "mist_error": [(554, 0, 217, .72), (415, 169, 232, .74), (330, 344, 364, .77)],
}


def synthesize(pattern, volume, rate=22050):
    notes = TONES[pattern]
    signal = [0.0] * (int(max(start + length for _, start, length, _ in notes) * rate / 1000) + 1)
    for freq, start, length, velocity in notes:
        i0, count = int(start * rate / 1000), int(length * rate / 1000)
        for i in range(count):
            t = i / rate
            x = t * 2 * pi * freq
            # 短暂木质起音，持续的基音和极轻的泛音。
            edge = .5 - .5 * cos(pi * min(1., t / .009, (count - i - 1) / (.055 * rate)))
            env = edge * exp(-4.15 * i / count)
            sound = sin(x) + .19 * exp(-17 * t) * sin(2.007 * x) + .082 * sin(.5 * x)
            signal[i0 + i] += velocity * env * sound
    scale = 13400 * min(1., max(0., volume)) / max(.1, max(map(abs, signal)))
    return struct.pack("<%dh" % len(signal), *(round(x * scale) for x in signal))


def render_notice(st, event, title, message, time_text, project, actions, regular, bold):
    """绘制三种通知布局，共享文字宽度、错误提示、操作热区和进度条留白。"""
    from PIL import Image, ImageDraw, ImageFont
    s = 3
    w, h = st["w"], st["h"]
    height = h + (50 if actions else 0)
    style = st["layout"]
    dark = style == "midnight"
    accent = st["accent"]
    if event == "error":
        accent = "#ff9999" if dark else "#bc3948"
    fg, sub = st["fg"], st["sub"]
    ink = "#10223a" if dark else "#ffffff"
    frame = Image.new("RGBA", (s*w, s*height))
    draw = ImageDraw.Draw(frame)
    def box(x, y, right, bottom, radius, color, border=None):
        draw.rounded_rectangle(tuple(round(n*s) for n in (x,y,right,bottom)),
                               radius*s, fill=color, outline=border, width=s)
    def rule(points, color, width=1):
        draw.line([(s*x, s*y) for x,y in points], fill=color, width=round(s*width), joint="curve")
    def text(x, y, value, size, color, limit, heavy=False, anchor="lm"):
        try:
            font = ImageFont.truetype(bold if heavy else regular, round(s*size))
        except OSError:
            font = ImageFont.load_default()
        value = " ".join(str(value or "").split())[:240]
        if font.getlength(value) > limit*s:
            low, high = 0, len(value)
            while high-low>1:
                mid = (low+high)//2
                if font.getlength(value[:mid]+"…") <= limit*s:
                    low = mid
                else:
                    high = mid
            value = value[:low]+"…"
        draw.text((s*x, s*y), value, font=font, anchor=anchor, fill=color)
    box(0,0,w-.5,height-.5,st["radius"],st["bg"],st["border"])
    if dark:
        # 深蓝底、圆形状态章和独立时间栏。
        box(16,23,58,65,21,st["tag"])
        if event == "error":
            rule([(37,34),(37,47)],accent,3)
            box(35.5,51,38.5,54,1.5,accent)
        else:
            rule([(28,44),(35,51),(47,37)],accent,2.8)
        x, ty, body = 72, 31, 59
        text(w-46,ty,time_text,10,sub,44,anchor="rm")
    elif style == "jade":
        # 标题色条与下方项目名留在同一条阅读线上。
        box(16,18,20,h-27,2,accent)
        x, ty, body = 32, 27, 56
        text(w-46,ty,time_text,11,sub,44,anchor="rm")
    else:
        # 暖纸风格把项目放在标题上方，适合项目并行时识别来源。
        x, ty, body = 20, 50, 76
        text(x,21,project or "视频工作台",11,accent,w-117,True)
        text(w-46,21,time_text,10,sub,45,anchor="rm")
    rule([(w-27,17),(w-18,26)],sub,1.5)
    rule([(w-18,17),(w-27,26)],sub,1.5)
    text(x,ty,title,16,accent if event=="error" else fg,w-x-(20 if style=="sand" else 92),True)
    detail = message or project
    if style == "sand" and project and detail.startswith(project):
        detail = detail[len(project):].lstrip(" ·，,|:：-") or "查看项目详情"
    if project and project not in detail and style!="sand":
        detail = project + (" · " + detail if detail else "")
    text(x,body,detail,12.5,sub,w-x-16)
    rects = []
    count = len(actions)
    for index,(label,kind) in enumerate(actions):
        gap=8
        width=(w-32-gap*(count-1))//count
        left=16+index*(width+gap)
        top=h+6
        box(left,top,left+width,top+32,9,st["tag"] if index else accent)
        text(left+width/2,top+16,label,12,fg if index else ink,width-14,True,"mm")
        rects.append((left,top,left+width,top+32,kind))
    return frame.resize((w,height),Image.Resampling.LANCZOS),rects


def bubble_positions(screen_width, screen_height, sizes):
    """先放最近的消息，按实际高度向上堆叠。超出屏幕的旧气泡不占用新气泡的位置。"""
    bottom = screen_height - 72
    result = []
    for width, height in reversed(sizes):
        bottom -= height
        result.append((screen_width - 22 - width, bottom) if bottom >= 6 else None)
        bottom -= 12
    return result[::-1]
